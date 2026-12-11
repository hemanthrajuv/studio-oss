# SPDX-License-Identifier: AGPL-3.0-or-later
"""Critiques of script versions: the `writing.critique` job, recording a critique, and its routes.

A critique is requested for one script version (any time; no gate). The job renders the ported
critique brief with the structured part, asks the model for data in `critique_schema.schema(rubric)`,
and then, in one transaction: takes the project's next round, scores the data against the rubric,
renders `body_md` with the prototype's headings, anchors every note's quote to its lines, records the
critique with its lineage, and proposes its facts. A second critique of the same version is a new row.
"""
from __future__ import annotations

import types
import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import ModelCall
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.schemas import JobOut
from studio.writing import anchor, docs, facts, packs, prompts, service, snapshots
from studio.writing.critique_models import Critique, CritiqueNote
from studio.writing.critique_schema import render_markdown, schema, score
from studio.writing.models import StoryFact, WorkItem, WorkVersion

FEATURE = "writing.critique"
KIND = "writing.critique"

router = APIRouter(tags=["writing"])


# ----------------------------------------------------------------------------- recording

def premise_text(db: DB, project_id: uuid.UUID) -> tuple[str | None, uuid.UUID | None]:
    """The approved premise's text and version id, if there is one."""
    it = db.scalar(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.kind == "premise"))
    if it is None or it.approved_version_id is None:
        return None, None
    v = db.get(WorkVersion, it.approved_version_id)
    return (v.body, v.id) if v else (None, None)


def record(db: DB, version: WorkVersion, data: dict, *, by: uuid.UUID | None,
           lineage: dict | None = None, rubric: packs.Rubric | None = None) -> Critique:
    """Store a critique of `version` from the model's structured data (in the caller's transaction)."""
    rubric = rubric or packs.rubric()
    rnd = docs.next_round(db, version.project_id)
    rows, total, passed = score(data, rubric)
    stored = {k: v for k, v in data.items() if k not in ("rubric_scores", "notes", "facts")}
    stored["rubric_scores"] = rows
    stored["pass_mark"] = rubric.pass_mark
    c = Critique(company_id=version.company_id, project_id=version.project_id, version_id=version.id,
                 round=rnd, body_md=render_markdown(data, version.n, rubric, rows, total, passed),
                 data=stored, rubric_id=rubric.id, rubric_version=rubric.version,
                 score=Decimal(str(total)), passed=passed, lineage=lineage or {}, created_by=by)
    db.add(c)
    db.flush()
    ids = {cr.id for cr in rubric.criteria}
    for i, n in enumerate(data.get("notes") or []):
        a = anchor.locate(version.body, n.get("quote"))
        crit = n.get("criterion")
        db.add(CritiqueNote(company_id=c.company_id, critique_id=c.id, position=i,
                            kind=n.get("kind") if n.get("kind") in ("false", "fix", "gap", "audit") else "fix",
                            quote=(n.get("quote") or "").strip(), line_from=a.line_from, line_to=a.line_to,
                            located=a.located, issue=(n.get("issue") or "").strip(),
                            fix=(n.get("fix") or "").strip(), criterion_id=crit if crit in ids else None))
    proposed = prompts.proposed_facts(data.get("facts") or [])
    if proposed:
        facts.propose(db, c.company_id, c.project_id, proposed, origin_type="critique", origin_id=c.id, by=by)
    db.flush()
    return c


def latest_for(db: DB, version_id: uuid.UUID) -> Critique | None:
    return db.scalar(select(Critique).where(Critique.version_id == version_id)
                     .order_by(Critique.created_at.desc()).limit(1))


def notes_of(db: DB, critique_id: uuid.UUID) -> list[CritiqueNote]:
    return list(db.scalars(select(CritiqueNote).where(CritiqueNote.critique_id == critique_id)
                           .order_by(CritiqueNote.position)))


# ----------------------------------------------------------------------------- job

def build_prompt(db: DB, project, version: WorkVersion) -> tuple[prompts.Prompt, dict]:
    """The rendered critique prompt and the inputs it used (for lineage)."""
    f = service.film(db, project)
    ptext, pid = premise_text(db, version.project_id)
    p = prompts.critique(f, ptext, version.body, version.n, structured=True)
    used = {"script_version_id": str(version.id), "premise_version_id": str(pid) if pid else None,
            "fact_ids": [str(x.id) for x in facts.kept(db, version.project_id)]}
    return p, used


@handler(KIND, pool="llm", max_attempts=2)
def critique_job(ctx: JobContext) -> dict:
    from studio.db.models import Project
    from studio.writing.quote import writing_model
    version_id = uuid.UUID(ctx.input["version_id"])
    model = ctx.input.get("model") or writing_model()
    rubric = packs.rubric()
    with tenant_session(ctx.company_id) as db:
        version = docs.version(db, version_id, ctx.project_id)
        project = db.get(Project, version.project_id)
        p, used = build_prompt(db, project, version)
        snap = snapshots.store(db, ctx.company_id, p.system, p.task)
    ctx.progress(f"Critiquing draft {version.n}")
    result = ctx.llm(FEATURE, p.system, p.task, model, schema=schema(rubric))
    ctx.check()
    with tenant_session(ctx.company_id) as db:
        call = db.scalar(select(ModelCall).where(ModelCall.job_id == ctx.id, ModelCall.feature == FEATURE)
                         .order_by(ModelCall.created_at.desc()).limit(1))
        lineage = {"prompt_snapshot_id": str(snap), "briefs": p.briefs, "rubric": rubric.ref,
                   "model": result.model or model, "model_call_id": str(call.id) if call else None,
                   "job_id": str(ctx.id), "inputs": used,
                   "cost_usd": float(result.cost_usd) if result.cost_usd is not None else None}
        version = docs.version(db, version_id, ctx.project_id)
        c = record(db, version, result.data, by=ctx.job.created_by, lineage=lineage, rubric=rubric)
        _activity(db, ctx.job.created_by, c)
        return {"critique_id": str(c.id), "round": c.round, "score": float(c.score), "passed": c.passed}


def _activity(db: DB, user_id, c: Critique) -> None:
    try:
        from studio.projects import activity
    except ImportError:
        return
    actor = types.SimpleNamespace(user_id=user_id, via="app")
    activity.record(db, actor, c.project_id, "created", service.CRITIQUE, c.id,
                    f"Critique of draft {docs.version(db, c.version_id).n}, round {c.round:02d}")


# ----------------------------------------------------------------------------- routes

Edit = Annotated[Auth, Depends(require("content.edit"))]
View = Annotated[Auth, Depends(require("projects.view"))]


class CritiqueRun(BaseModel):
    max_cost_usd: float | None = Field(None, ge=0, description="The most this run may cost. Needed when the "
                                       "estimate is above zero (422 with the estimate otherwise).")


class CritiqueNoteOut(BaseModel):
    id: uuid.UUID
    kind: str
    quote: str
    line_from: int | None
    line_to: int | None
    located: bool
    issue: str
    fix: str
    criterion_id: str | None


class CritiqueOut(BaseModel):
    id: uuid.UUID
    version_id: uuid.UUID
    version_n: int
    round: int
    body_md: str
    data: dict[str, Any]
    rubric_id: str
    rubric_version: int
    score: float
    passed: bool
    pass_mark: float
    lineage: dict[str, Any]
    created_by: uuid.UUID | None
    created_at: Any
    notes: list[CritiqueNoteOut]


class CritiqueSummary(BaseModel):
    id: uuid.UUID
    version_id: uuid.UUID
    round: int
    score: float
    passed: bool
    created_at: Any


def _version(db: DB, auth: Auth, project, vid: uuid.UUID) -> WorkVersion:
    return service.load_version(db, auth, project, vid)


def _kept_open(db: DB, project_id: uuid.UUID, c: Critique) -> dict[str, uuid.UUID]:
    """Gap question (normalised) → id of the kept open-on-purpose fact with that text."""
    qs = [(g.get("question") or "").strip().lower() for g in c.data.get("gaps") or []]
    if not qs:
        return {}
    rows = db.scalars(select(StoryFact).where(StoryFact.project_id == project_id, StoryFact.kind == "open",
                                              StoryFact.status == "kept")).all()
    return {f.text.strip().lower(): f.id for f in rows if f.text.strip().lower() in qs}


def critique_out(db: DB, c: Critique) -> CritiqueOut:
    data = dict(c.data)
    kept = _kept_open(db, c.project_id, c)
    data["gaps"] = [{**g, "kept_fact_id": str(kept[k]) if (k := (g.get("question") or "").strip().lower()) in kept
                     else None} for g in data.get("gaps") or []]
    v = db.get(WorkVersion, c.version_id)
    return CritiqueOut(id=c.id, version_id=c.version_id, version_n=v.n if v else 0, round=c.round, body_md=c.body_md,
                       data=data, rubric_id=c.rubric_id, rubric_version=c.rubric_version, score=float(c.score),
                       passed=c.passed, pass_mark=float(data.get("pass_mark") or packs.rubric().pass_mark),
                       lineage=c.lineage, created_by=c.created_by, created_at=c.created_at,
                       notes=[CritiqueNoteOut.model_validate(n, from_attributes=True) for n in notes_of(db, c.id)])


def _critique(db: DB, auth: Auth, project, cid: uuid.UUID) -> Critique:
    c = db.get(Critique, cid)
    if c is None or c.project_id != project.id:
        raise not_found("Critique not found.")
    from studio.people import shares
    if not (shares.can_see(db, auth, project.id, service.CRITIQUE, c.id)
            or shares.can_see(db, auth, project.id, service.SCRIPT_VERSION, c.version_id)):
        raise not_found("Critique not found.")  # visible when it, or the draft it is about, is shared
    return c


@router.post("/projects/{project_id}/versions/{version_id}/critique", status_code=status.HTTP_202_ACCEPTED,
             response_model=JobOut,
             responses={409: {"description": "Estimate above max_cost_usd"},
                        422: {"description": "max_cost_usd needed (the estimate is in the body)"}})
@activity.not_logged("queues a job; the job records what it wrote when it finishes")
def post_critique(project_id: uuid.UUID, version_id: uuid.UUID, body: CritiqueRun, auth: Edit,
                  db: DBDep):
    """Critique a script version. Allowed at any stage; takes the next round when it lands."""
    from studio.writing import quote
    project = load_project(db, auth, project_id)
    v = _version(db, auth, project, version_id)
    it = db.get(WorkItem, v.item_id)
    if it.kind != "script":
        raise ApiError(status.HTTP_409_CONFLICT, "not_a_script", "Only script versions are critiqued.")
    p, _ = build_prompt(db, project, v)
    model = quote.writing_model()
    quote.check(FEATURE, model, p.input_chars, body.max_cost_usd)
    return queue.enqueue(db, project.company_id, KIND, {"version_id": str(v.id), "item_id": str(it.id),
                                                       "model": model,
                                                       "max_cost_usd": body.max_cost_usd},
                        project_id=project.id, created_by=auth.user.id)


@router.get("/projects/{project_id}/versions/{version_id}/critiques", response_model=list[CritiqueSummary])
def list_critiques(project_id: uuid.UUID, version_id: uuid.UUID, auth: View, db: DBDep) -> list[CritiqueSummary]:
    """Every critique of a version, newest first (earlier ones stay on record)."""
    project = load_project(db, auth, project_id)
    v = _version(db, auth, project, version_id)
    rows = db.scalars(select(Critique).where(Critique.version_id == v.id).order_by(Critique.created_at.desc()))
    return [CritiqueSummary(id=c.id, version_id=c.version_id, round=c.round, score=float(c.score), passed=c.passed,
                            created_at=c.created_at) for c in rows]


@router.get("/projects/{project_id}/critiques/{critique_id}", response_model=CritiqueOut)
def get_critique(project_id: uuid.UUID, critique_id: uuid.UUID, auth: View, db: DBDep) -> CritiqueOut:
    project = load_project(db, auth, project_id)
    return critique_out(db, _critique(db, auth, project, critique_id))


class KeptOpen(BaseModel):
    fact_id: uuid.UUID
    text: str
    kind: str
    status: str


@router.post("/projects/{project_id}/critiques/{critique_id}/gaps/{index}/keep-open", response_model=KeptOpen,
             responses={404: {"description": "No such critique or gap"}})
@activity.logged
def keep_open(project_id: uuid.UUID, critique_id: uuid.UUID, index: int, auth: Edit, db: DBDep) -> KeptOpen:
    """Keep a gap's question open on purpose: a kept `open` story fact, which every later draft and
    critique leaves open."""
    project = load_project(db, auth, project_id)
    c = _critique(db, auth, project, critique_id)
    gaps = c.data.get("gaps") or []
    if not 0 <= index < len(gaps):
        raise not_found("Gap not found.")
    g = gaps[index]
    question = (g.get("question") or "").strip()
    fact, created = facts.add(db, project.company_id, project.id, question, "open", where=g.get("where") or "",
                              status="kept", origin_type="critique", origin_id=c.id, by=auth.user.id)
    if not created:
        facts.update(db, fact, {"kind": "open", "status": "kept"}, auth.user.id)
    try:
        from studio.projects import activity
        activity.record(db, auth, project.id, "kept open", service.STORY_FACT, fact.id, question)
    except ImportError:
        pass
    return KeptOpen(fact_id=fact.id, text=fact.text, kind=fact.kind, status=fact.status)


# ----------------------------------------------------------------------------- hooks into ds1's writing reads

def _version_critiques(db: DB, version_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    out: dict[uuid.UUID, list[dict]] = {}
    if not version_ids:
        return out
    for c in db.scalars(select(Critique).where(Critique.version_id.in_(version_ids))
                        .order_by(Critique.created_at.desc())):
        out.setdefault(c.version_id, []).append(
            {"id": str(c.id), "round": c.round, "score": float(c.score), "passed": c.passed,
             "created_at": c.created_at.isoformat()})
    return out


def _critique_rounds(db: DB, project_id: uuid.UUID) -> list[dict]:
    rows = db.execute(select(Critique.round, Critique.id, Critique.version_id, WorkVersion.n)
                      .join(WorkVersion, WorkVersion.id == Critique.version_id)
                      .where(Critique.project_id == project_id)).all()
    return [{"round": r.round, "kind": "critique", "version_id": str(r.version_id), "n": r.n,
             "critique_id": str(r.id)} for r in rows]


@service.estimator("critique")
def _estimate(db: DB, project, version_id: uuid.UUID | None) -> tuple[str, int]:
    if version_id is None:
        raise service.invalid("Name the script version to critique.")
    v = docs.version(db, version_id, project.id)
    p, _ = build_prompt(db, project, v)
    return FEATURE, p.input_chars


service.VERSION_CRITIQUES.append(_version_critiques)
service.EXTRA_ROUNDS.append(_critique_rounds)
