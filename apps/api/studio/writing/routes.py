# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writing routes: start and brief, the writing overview, estimates, versions (list, read, hand edit,
approve, notes), the premise run, ideas and facts. Script drafting, import and critique live in the
script module and reuse `load_version`, `film` and `quote.check` from here."""
from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as DB

from studio.db.models import Job, Project
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.jobs import queue
from studio.people import shares
from studio.people.permissions import allows
from studio.projects import activity, gates
from studio.projects.errors import ApiError
from studio.projects.perms import GATES_APPROVE
from studio.projects.stages import live_stages
from studio.schemas import JobOut
from studio.writing import docs, facts, ideas, jobs, quote, registrations  # noqa: F401  (registrations)
from studio.writing.models import StoryFact, WorkItem, WorkVersion, WritingSettings
from studio.writing.service import (ESTIMATORS, IDEA, STORY_FACT, VERSION_ITEM_TYPE, estimator, film,  # noqa: F401
                                    invalid, item_out, load_item, load_version, loglines_prompt, notes_out,
                                    people, premise_prompt, require_started, version_out, version_row,
                                    visible_versions, writing_out)

router = APIRouter(tags=["writing"])

View = Annotated[Auth, Depends(require("projects.view"))]
Edit = Annotated[Auth, Depends(require("content.edit"))]
Approve = Annotated[Auth, Depends(require("content.approve"))]
Comment = Annotated[Auth, Depends(require("comments.create"))]
KINDS = ("premise", "script")


def _kind(kind: str) -> str:
    if kind not in KINDS:
        raise not_found("No such item.")
    return kind


def _enqueue(db: DB, auth: Auth, project: Project, kind: str, data: dict) -> Job:
    return queue.enqueue(db, project.company_id, kind, data, project_id=project.id, created_by=auth.user.id)


# ---------------------------------------------------------------- start, brief, overview

class StartIn(BaseModel):
    entry: Literal["idea", "script"]
    text: str = Field(max_length=500_000)
    brief: str = Field(default="", max_length=20_000)


class BriefIn(BaseModel):
    brief: str = Field(max_length=20_000)


@router.post("/projects/{project_id}/writing/start", openapi_extra={"x-agent-tool": {"name": "start_writing", "kind": "write", "summary": "Start writing project {project_id} from the idea"}}, status_code=status.HTTP_201_CREATED)
@activity.logged
def start(project_id: uuid.UUID, body: StartIn, auth: Edit, db: DBDep) -> dict:
    """Start the project's writing once, from an idea or a pasted script (script v1, pasted, by you)."""
    project = load_project(db, auth, project_id)
    text = body.text.strip()
    if not text:
        raise invalid("Write the idea or paste the script first.")
    if db.get(WritingSettings, project.id, with_for_update=True) is not None:
        raise ApiError(status.HTTP_409_CONFLICT, "already_started", "This project's writing has already started.")
    db.add(WritingSettings(project_id=project.id, company_id=project.company_id, entry=body.entry,
                           idea_text=text if body.entry == "idea" else None, brief=body.brief.strip(),
                           started_by=auth.user.id))
    db.flush()
    items = docs.ensure_writing_items(db, project.company_id, project.id)
    if body.entry == "script":
        v = docs.add_version(db, items["script"], text, role="pasted", by_user_id=auth.user.id)
        activity.record(db, auth, project.id, "created", "script_version", v.id,
                        f"{auth.user.name} started the writing from a pasted script (script v1)", {"n": v.n})
    else:
        activity.record(db, auth, project.id, "started", "project", project.id,
                        f"{auth.user.name} started the writing from an idea")
    return writing_out(db, auth, project)


@router.patch("/projects/{project_id}/writing/brief")
@activity.logged
def set_brief(project_id: uuid.UUID, body: BriefIn, auth: Edit, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    s = require_started(db, project.id)
    new = body.brief.strip()
    if new != s.brief:
        old, s.brief = s.brief, new
        db.flush()
        activity.record(db, auth, project.id, "edited", "project", project.id,
                        f"{auth.user.name} changed the standing brief", {"old": old, "new": new})
    return writing_out(db, auth, project)


@router.get("/projects/{project_id}/writing", openapi_extra={"x-agent-tool": {"name": "get_writing", "kind": "read", "summary": "See the writing desk: premise, script and their versions"}})
def get_writing(project_id: uuid.UUID, auth: View, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    return writing_out(db, auth, project)


# ---------------------------------------------------------------- estimates

@estimator("premise")
def _premise_estimate(db: DB, project: Project, version_id: uuid.UUID | None) -> tuple[str, int]:
    v = docs.version(db, version_id, project.id) if version_id else None
    p, _ = premise_prompt(db, project, v)
    return jobs.PREMISE, p.input_chars


@estimator("loglines")
def _loglines_estimate(db: DB, project: Project, version_id: uuid.UUID | None) -> tuple[str, int]:
    return jobs.LOGLINES, loglines_prompt(db, project, 5).input_chars


@router.get("/projects/{project_id}/writing/estimate")
def estimate(project_id: uuid.UUID, auth: Edit, db: DBDep, action: str = Query(),
             version_id: uuid.UUID | None = None) -> dict:
    """What a run is expected to cost: {cost_usd, included, model, input_chars}."""
    project = load_project(db, auth, project_id)
    fn = ESTIMATORS.get(action)
    if fn is None:
        raise invalid(f"Unknown action {action!r} (one of {', '.join(sorted(ESTIMATORS))}).")
    try:
        feature, chars = fn(db, project, version_id)
    except docs.NotFound:
        raise not_found("Version not found.") from None
    from studio.llm.estimate import estimate as llm_estimate
    return llm_estimate(feature, quote.writing_model(), chars).as_dict()


# ---------------------------------------------------------------- versions

class HandEditIn(BaseModel):
    body: str = Field(max_length=500_000)
    name: str | None = Field(default=None, max_length=200)
    notes_done: list[uuid.UUID] = Field(default_factory=list)


@router.get("/projects/{project_id}/items/{kind}/versions", openapi_extra={"x-agent-tool": {"name": "list_versions", "kind": "read", "summary": "List the {kind} versions"}})
def list_versions(project_id: uuid.UUID, kind: str, auth: View, db: DBDep) -> list[dict]:
    project = load_project(db, auth, project_id)
    it = load_item(db, project, _kind(kind))
    vs = visible_versions(db, auth, project, kind, docs.versions(db, it.id))
    names = people(db, (v.by_user_id for v in vs))
    from studio.writing.service import critiques_of
    crit = critiques_of(db, [v.id for v in vs])
    return [version_row(v, it.approved_version_id, names, crit.get(v.id, [])) for v in vs]


@router.get("/projects/{project_id}/versions/{vid}", openapi_extra={"x-agent-tool": {"name": "get_version", "kind": "read", "summary": "Read version {vid}"}})
def get_version(project_id: uuid.UUID, vid: uuid.UUID, auth: View, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    return version_out(db, load_version(db, auth, project, vid))


@router.post("/projects/{project_id}/items/{kind}/versions", status_code=status.HTTP_201_CREATED)
@activity.logged
def hand_edit(project_id: uuid.UUID, kind: str, body: HandEditIn, auth: Edit, db: DBDep) -> dict:
    """Save a person's text as a new version (never overwrites one). Allowed before Gate A."""
    project = load_project(db, auth, project_id)
    require_started(db, project.id)
    it = load_item(db, project, _kind(kind))
    try:
        v = docs.add_version(db, it, body.body, role="hand", by_user_id=auth.user.id, name=body.name,
                             notes_done=body.notes_done)
    except docs.Invalid as e:
        raise invalid(str(e)) from None
    activity.record(db, auth, project.id, "created", VERSION_ITEM_TYPE[kind], v.id,
                    f"{auth.user.name} wrote {it.title.lower()} v{v.n}", {"n": v.n, "role": "hand"})
    return version_out(db, v)


def _stage_for(db: DB, project: Project, kind: str):
    return next((s for s in live_stages(db, project.id) if s.kind == kind and s.gate), None)


@router.post("/projects/{project_id}/versions/{vid}/approve", openapi_extra={"x-agent-tool": {"name": "approve_version", "kind": "approve", "summary": "Approve version {vid}"}})
@activity.logged
def approve(project_id: uuid.UUID, vid: uuid.UUID, auth: Approve, db: DBDep, pass_gate: bool = False) -> dict:
    """Approve one version (replacing an earlier approval, which stays in the history). A script needs
    Gate A passed. With pass_gate, also pass the stage's gate when its checklist is complete."""
    project = load_project(db, auth, project_id)
    v = load_version(db, auth, project, vid)
    it = db.get(WorkItem, v.item_id)
    if it.kind == "script":
        gates.require_passed(db, project.id, "script")
    docs.approve(db, it, v, auth.user.id)
    activity.record(db, auth, project.id, "approved", VERSION_ITEM_TYPE[it.kind], v.id,
                    f"{auth.user.name} approved {it.title.lower()} v{v.n}", {"n": v.n})
    gate: dict[str, Any] | None = None
    if pass_gate:
        stage = _stage_for(db, project, it.kind)
        if stage is None:
            gate = {"passed": False, "error": "no_gate", "detail": "This stage has no gate."}
        elif not allows(auth.project_role or auth.role, GATES_APPROVE):  # as on the gate routes
            gate = {"passed": False, "gate": stage.gate, "stage_id": str(stage.id), "error": "forbidden",
                    "permission": GATES_APPROVE, "detail": f"You don't have permission to do this ({GATES_APPROVE})."}
        else:
            try:
                with db.begin_nested():
                    gates.pass_gate(db, auth, project, stage)
                gate = {"passed": True, "gate": stage.gate, "stage_id": str(stage.id)}
            except ApiError as e:
                gate = {"passed": False, "gate": stage.gate, "stage_id": str(stage.id), "error": e.error,
                        "detail": e.detail, **e.extra}
            except Exception as e:  # Forbidden (not the approver) and the like: approval stands
                gate = {"passed": False, "gate": stage.gate, "stage_id": str(stage.id), "error": "forbidden",
                        "detail": getattr(e, "detail", str(e))}
    out = version_out(db, v)
    out["gate"] = gate
    return out


@router.post("/projects/{project_id}/items/{kind}/unapprove")
@activity.logged
def unapprove(project_id: uuid.UUID, kind: str, auth: Approve, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    it = load_item(db, project, _kind(kind))
    if it.approved_version_id is None:
        raise ApiError(status.HTTP_409_CONFLICT, "not_approved", f"No {it.title.lower()} version is approved.")
    v = db.get(WorkVersion, it.approved_version_id)
    docs.unapprove(db, it, auth.user.id)
    activity.record(db, auth, project.id, "unapproved", VERSION_ITEM_TYPE[kind], v.id,
                    f"{auth.user.name} withdrew the approval of {it.title.lower()} v{v.n}", {"n": v.n})
    return item_out(db, it, docs.running_items(db, project.id))


# ---------------------------------------------------------------- notes

class NoteIn(BaseModel):
    text: str = Field(max_length=10_000)
    quote: str | None = Field(default=None, max_length=10_000)
    line_from: int | None = Field(default=None, ge=1)
    line_to: int | None = Field(default=None, ge=1)


@router.get("/projects/{project_id}/versions/{vid}/notes")
def list_notes(project_id: uuid.UUID, vid: uuid.UUID, auth: View, db: DBDep) -> list[dict]:
    project = load_project(db, auth, project_id)
    return notes_out(db, load_version(db, auth, project, vid).id)


@router.post("/projects/{project_id}/versions/{vid}/notes", status_code=status.HTTP_201_CREATED)
@activity.logged
def add_note(project_id: uuid.UUID, vid: uuid.UUID, body: NoteIn, auth: Comment, db: DBDep) -> list[dict]:
    project = load_project(db, auth, project_id)
    v = load_version(db, auth, project, vid)
    try:
        n = docs.add_note(db, v, body.text, auth.user.id, body.quote, body.line_from, body.line_to)
    except docs.Invalid:
        raise invalid("A note needs some text.") from None
    it = db.get(WorkItem, v.item_id)
    activity.record(db, auth, project.id, "noted", VERSION_ITEM_TYPE[it.kind], v.id,
                    f"{auth.user.name} added a note to {it.title.lower()} v{v.n}", {"note_id": str(n.id)})
    return notes_out(db, v.id)


@router.post("/projects/{project_id}/notes/{nid}/done")
@activity.logged
def note_done(project_id: uuid.UUID, nid: uuid.UUID, auth: Comment, db: DBDep) -> list[dict]:
    from studio.writing.models import VersionNote
    project = load_project(db, auth, project_id)
    n = db.get(VersionNote, nid)
    if n is None:
        raise not_found("Note not found.")
    v = load_version(db, auth, project, n.version_id)
    if n.done_at is None:
        docs.mark_notes_done(db, [n.id], None)
        it = db.get(WorkItem, v.item_id)
        activity.record(db, auth, project.id, "resolved", VERSION_ITEM_TYPE[it.kind], v.id,
                        f"{auth.user.name} marked a note on {it.title.lower()} v{v.n} done", {"note_id": str(n.id)})
    db.expire_all()
    return notes_out(db, v.id)


# ---------------------------------------------------------------- premise run

class RunIn(BaseModel):
    max_cost_usd: float | None = Field(default=None, ge=0)
    from_version_id: uuid.UUID | None = None


@router.post("/projects/{project_id}/premise/run", openapi_extra={"x-agent-tool": {"name": "draft_premise", "kind": "write", "summary": "Draft the premise"}}, status_code=status.HTTP_202_ACCEPTED, response_model=JobOut)
@activity.not_logged("queues a job; the job records what it wrote when it finishes")
def run_premise(project_id: uuid.UUID, body: RunIn, auth: Edit, db: DBDep) -> Job:
    """Queue a premise draft (or, with from_version_id, a revision answering its open notes)."""
    project = load_project(db, auth, project_id)
    require_started(db, project.id)
    from_v = None
    if body.from_version_id:
        from_v = load_version(db, auth, project, body.from_version_id)
        if db.get(WorkItem, from_v.item_id).kind != "premise":
            raise invalid("Revise from a premise version.")
    p, _ = premise_prompt(db, project, from_v)
    model = quote.writing_model()
    quote.check(jobs.PREMISE, model, p.input_chars, body.max_cost_usd)
    it = docs.item(db, project.id, "premise")
    return _enqueue(db, auth, project, jobs.PREMISE, {
        "item_id": str(it.id), "from_version_id": str(from_v.id) if from_v else None, "model": model,
        "max_cost_usd": body.max_cost_usd})


# ---------------------------------------------------------------- ideas

class IdeaIn(BaseModel):
    text: str = Field(max_length=ideas.MAX_LEN)


class IdeaPatch(BaseModel):
    text: str | None = Field(default=None, max_length=ideas.MAX_LEN)
    status: Literal["idea", "kept", "cut"] | None = None


class GenerateIn(BaseModel):
    count: int = Field(default=5, ge=1, le=12)
    max_cost_usd: float | None = Field(default=None, ge=0)


class VoteIn(BaseModel):
    on: bool = True


class ChooseIn(BaseModel):
    chosen: bool = True


def _ideas_out(db: DB, auth: Auth, project: Project, rows) -> list[dict]:
    ok = shares.visible(db, auth, project.id, IDEA, [i.id for i in rows])
    rows = [i for i in rows if i.id in ok]
    counts, mine = ideas.votes(db, [i.id for i in rows], auth.user.id)
    names = people(db, [u for i in rows for u in (i.by_user_id, i.updated_by)])
    return [{"id": str(i.id), "text": i.text, "by_user": names.get(i.by_user_id), "by_model": i.by_model,
             "model": i.model, "status": i.status, "chosen": i.chosen, "votes": counts.get(i.id, 0),
             "voted": i.id in mine, "created_at": i.created_at.isoformat(), "updated_at": i.updated_at.isoformat()}
            for i in rows]


def _load_idea(db: DB, auth: Auth, project: Project, iid: uuid.UUID):
    i = ideas.get(db, project.id, iid)
    if i is None or not shares.can_see(db, auth, project.id, IDEA, i.id):
        raise not_found("Logline not found.")
    return i


@router.get("/projects/{project_id}/ideas")
def list_ideas(project_id: uuid.UUID, auth: View, db: DBDep) -> list[dict]:
    project = load_project(db, auth, project_id)
    return _ideas_out(db, auth, project, ideas.listing(db, project.id))


@router.post("/projects/{project_id}/ideas", status_code=status.HTTP_201_CREATED)
@activity.logged
def add_idea(project_id: uuid.UUID, body: IdeaIn, auth: Edit, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    try:
        i = ideas.add(db, project.company_id, project.id, body.text, by=auth.user.id)
    except ideas.Invalid as e:
        raise invalid(str(e)) from None
    activity.record(db, auth, project.id, "created", IDEA, i.id, f"{auth.user.name} added a logline")
    return _ideas_out(db, auth, project, [i])[0]


@router.post("/projects/{project_id}/ideas/generate", status_code=status.HTTP_202_ACCEPTED, response_model=JobOut)
@activity.not_logged("queues a job; the job records what it wrote when it finishes")
def generate_ideas(project_id: uuid.UUID, body: GenerateIn, auth: Edit, db: DBDep) -> Job:
    project = load_project(db, auth, project_id)
    p = loglines_prompt(db, project, body.count)
    model = quote.writing_model()
    quote.check(jobs.LOGLINES, model, p.input_chars, body.max_cost_usd)
    return _enqueue(db, auth, project, jobs.LOGLINES, {"count": body.count, "model": model,
                                                       "max_cost_usd": body.max_cost_usd})


@router.patch("/projects/{project_id}/ideas/{iid}")
@activity.logged
def edit_idea(project_id: uuid.UUID, iid: uuid.UUID, body: IdeaPatch, auth: Edit, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    i = _load_idea(db, auth, project, iid)
    old = i.text
    try:
        changed = ideas.edit(db, i, body.text, body.status, auth.user.id)
    except ideas.Invalid as e:
        raise invalid(str(e)) from None
    if changed:
        verb = {"kept": "kept", "cut": "cut", "idea": "restored"}.get(body.status or "", "edited") \
            if changed == ["status"] else "edited"
        activity.record(db, auth, project.id, verb, IDEA, i.id, f"{auth.user.name} {verb} a logline",
                        {"changed": changed, "old_text": old if "text" in changed else None})
    return _ideas_out(db, auth, project, [i])[0]


@router.post("/projects/{project_id}/ideas/{iid}/vote")
@activity.logged
def vote_idea(project_id: uuid.UUID, iid: uuid.UUID, auth: Edit, db: DBDep, body: VoteIn | None = None) -> dict:
    project = load_project(db, auth, project_id)
    i = _load_idea(db, auth, project, iid)
    on = body.on if body else True
    if ideas.vote(db, i, auth.user.id, on):
        activity.record(db, auth, project.id, "voted" if on else "unvoted", IDEA, i.id,
                        f"{auth.user.name} {'voted for' if on else 'took back a vote on'} a logline")
    return _ideas_out(db, auth, project, [i])[0]


@router.post("/projects/{project_id}/ideas/{iid}/choose")
@activity.logged
def choose_idea(project_id: uuid.UUID, iid: uuid.UUID, auth: Edit, db: DBDep, body: ChooseIn | None = None) -> dict:
    project = load_project(db, auth, project_id)
    i = _load_idea(db, auth, project, iid)
    chosen = body.chosen if body else True
    try:
        if chosen:
            ideas.choose(db, i, auth.user.id)
            activity.record(db, auth, project.id, "chosen", IDEA, i.id, f"{auth.user.name} chose the logline")
        elif ideas.unchoose(db, i, auth.user.id):
            activity.record(db, auth, project.id, "unchosen", IDEA, i.id,
                            f"{auth.user.name} un-chose the logline")
    except ideas.Invalid as e:
        raise invalid(str(e)) from None
    return _ideas_out(db, auth, project, [i])[0]


@router.get("/projects/{project_id}/ideas/{iid}/history")
def idea_history(project_id: uuid.UUID, iid: uuid.UUID, auth: View, db: DBDep) -> list[dict]:
    project = load_project(db, auth, project_id)
    i = _load_idea(db, auth, project, iid)
    evs = ideas.history(db, i.id)
    names = people(db, (e.by for e in evs))
    return [{"id": e.id, "by": names.get(e.by), "at": e.at.isoformat(), "action": e.action,
             "old_text": e.old_text, "new_text": e.new_text} for e in evs]


# ---------------------------------------------------------------- facts

class FactIn(BaseModel):
    text: str = Field(max_length=2000)
    kind: Literal["decided", "true", "open"] = "decided"
    where: str = Field(default="", max_length=500)
    source: str | None = Field(default=None, max_length=2000)


class FactPatch(BaseModel):
    text: str | None = Field(default=None, max_length=2000)
    kind: Literal["decided", "true", "open"] | None = None
    status: Literal["proposed", "kept", "skipped"] | None = None
    where: str | None = Field(default=None, max_length=500)
    source: str | None = Field(default=None, max_length=2000)


def _fact_out(f: StoryFact, names: dict) -> dict:
    return {"id": str(f.id), "text": f.text, "kind": f.kind, "where": f.where_ref, "source": f.source,
            "status": f.status, "origin_type": f.origin_type, "origin_id": str(f.origin_id) if f.origin_id else None,
            "created_by": names.get(f.created_by), "created_at": f.created_at.isoformat(),
            "updated_at": f.updated_at.isoformat()}


def _facts_out(db: DB, auth: Auth, project: Project, rows: list[StoryFact]) -> list[dict]:
    ok = shares.visible(db, auth, project.id, STORY_FACT, [f.id for f in rows])
    rows = [f for f in rows if f.id in ok]
    names = people(db, (f.created_by for f in rows))
    return [_fact_out(f, names) for f in rows]


def _load_fact(db: DB, auth: Auth, project: Project, fid: uuid.UUID) -> StoryFact:
    f = facts.get(db, project.id, fid)
    if f is None or not shares.can_see(db, auth, project.id, STORY_FACT, f.id):
        raise not_found("Fact not found.")
    return f


@router.get("/projects/{project_id}/facts")
def list_facts(project_id: uuid.UUID, auth: View, db: DBDep,
               status_: Literal["proposed", "kept", "skipped"] | None = Query(default=None, alias="status")) -> list[dict]:
    project = load_project(db, auth, project_id)
    return _facts_out(db, auth, project, facts.listing(db, project.id, status_))


@router.post("/projects/{project_id}/facts", status_code=status.HTTP_201_CREATED)
@activity.logged
def add_fact(project_id: uuid.UUID, body: FactIn, auth: Edit, db: DBDep, response: Response) -> dict:
    """Add a fact by hand (kept). Text the project already has returns that fact (200)."""
    project = load_project(db, auth, project_id)
    try:
        f, created = facts.add(db, project.company_id, project.id, body.text, body.kind, where=body.where,
                               source=body.source, status="kept", origin_type="hand", by=auth.user.id)
    except facts.Invalid as e:
        raise invalid(str(e)) from None
    if created:
        activity.record(db, auth, project.id, "created", STORY_FACT, f.id,
                        f"{auth.user.name} added the fact \"{f.text[:80]}\"", {"kind": f.kind})
    else:
        response.status_code = status.HTTP_200_OK
    return _facts_out(db, auth, project, [f])[0]


@router.patch("/projects/{project_id}/facts/{fid}")
@activity.logged
def edit_fact(project_id: uuid.UUID, fid: uuid.UUID, body: FactPatch, auth: Edit, db: DBDep) -> dict:
    project = load_project(db, auth, project_id)
    f = _load_fact(db, auth, project, fid)
    changes = body.model_dump(exclude_unset=True)
    if "where" in changes:
        changes["where_ref"] = changes.pop("where")
    try:
        changed = facts.update(db, f, changes, auth.user.id)
    except facts.Invalid as e:
        raise invalid(str(e)) from None
    if changed:
        verb = {"kept": "kept", "skipped": "skipped", "proposed": "reopened"}.get(f.status, "edited") \
            if changed == ["status"] else "edited"
        activity.record(db, auth, project.id, verb, STORY_FACT, f.id,
                        f"{auth.user.name} {verb} the fact \"{f.text[:80]}\"", {"changed": changed})
    return _facts_out(db, auth, project, [f])[0]


@router.get("/projects/{project_id}/facts/{fid}/history")
def fact_history(project_id: uuid.UUID, fid: uuid.UUID, auth: View, db: DBDep) -> list[dict]:
    project = load_project(db, auth, project_id)
    f = _load_fact(db, auth, project, fid)
    evs = facts.history(db, f.id)
    names = people(db, (e.by for e in evs))
    return [{"id": e.id, "by": names.get(e.by), "at": e.at.isoformat(), "field": e.field, "old": e.old,
             "new": e.new} for e in evs]
