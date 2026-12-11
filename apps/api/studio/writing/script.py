# SPDX-License-Identifier: AGPL-3.0-or-later
"""The script: model drafts and revisions (`writing.script_draft`, `writing.script_revise`), Fountain
import and export, version names, the line diff, and the script stage's gate (Gate B) registrations.

Model drafts and revisions need Gate A passed (`require_passed(project, 'script')`, 409 naming it);
hand writing (ds1's POST /items/script/versions), import, names, diff and critique are allowed any time.
The model's reply is cleaned to plain Fountain (`clean_fountain`); the "what this version does" list
after the split marker is kept apart as the version's `changes`.
"""
from __future__ import annotations

import difflib
import re
import types
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import Project
from studio.deps import Auth, DBDep, load_project, require
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.projects import activity, gates, registry
from studio.projects.errors import ApiError
from studio.schemas import JobOut
from studio.writing import docs, facts, prompts, service, snapshots
from studio.writing.critique import Critique, latest_for, premise_text
from studio.writing.models import WorkItem, WorkVersion

DRAFT = "writing.script_draft"
REVISE = "writing.script_revise"
MAX_IMPORT_BYTES = 2_000_000

router = APIRouter(tags=["writing"])
Edit = Annotated[Auth, Depends(require("content.edit"))]
View = Annotated[Auth, Depends(require("projects.view"))]


# ----------------------------------------------------------------------------- Fountain clean-up

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^#{1,6}\s+")
_TITLE_KEY = re.compile(r"^(title|credit|author|authors|source|draft date|date|contact|copyright|notes|revision)\s*:",
                        re.I)
_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_BOLD = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_ITALIC = re.compile(r"(?<![\w*])([*_])(?=\S)([^*_\n]+?)(?<=\S)\1(?![\w*])")
_BULLET = re.compile(r"^\s*[-*+]\s+(?=\S)")


def _strip_title_page(lines: list[str]) -> list[str]:
    """Drop a leading Fountain title page (Key: value lines, indented continuations, up to a blank)."""
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines) or not _TITLE_KEY.match(lines[i]):
        return lines
    while i < len(lines) and lines[i].strip():
        i += 1
    return lines[i:]


def clean_fountain(text: str) -> str:
    """Plain Fountain from a model reply: no code fences, Markdown headings, bold or italics, bullets,
    horizontal rules or title page. Scene headings, cues, dialogue, transitions and music cues survive."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines = [ln for ln in lines if not _FENCE.match(ln)]
    lines = _strip_title_page(lines)
    out: list[str] = []
    for ln in lines:
        if _RULE.match(ln):
            continue
        ln = _HEADING.sub("", ln)
        ln = _BULLET.sub("", ln)
        ln = _BOLD.sub(r"\2", ln)
        ln = _ITALIC.sub(r"\2", ln)
        out.append(ln.rstrip())
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n")
    return body + "\n" if body.strip() else ""


# ----------------------------------------------------------------------------- prompts

def _idea_text(db: DB, project_id: uuid.UUID) -> str | None:
    s = service.settings_of(db, project_id)
    chosen = service.chosen_idea(db, project_id)
    parts = [s.idea_text.strip()] if s and s.idea_text and s.idea_text.strip() else []
    if chosen is not None:
        parts.append(f"The chosen logline: {chosen.text}")
    return "\n\n".join(parts) or None


def _premise_or_409(db: DB, project_id: uuid.UUID) -> tuple[str, uuid.UUID]:
    text_, vid = premise_text(db, project_id)
    if text_ is None:
        raise ApiError(status.HTTP_409_CONFLICT, "no_approved_premise", "The premise has no approved version.")
    return text_, vid


def draft_prompt(db: DB, project: Project) -> tuple[prompts.Prompt, dict]:
    service.require_started(db, project.id)
    ptext, pid = _premise_or_409(db, project.id)
    chosen = service.chosen_idea(db, project.id)
    p = prompts.script_draft(service.film(db, project), ptext, _idea_text(db, project.id))
    lineage: dict[str, Any] = {"premise_version_id": str(pid), "premise_n": db.get(WorkVersion, pid).n,
                               "fact_ids": [str(f.id) for f in facts.kept(db, project.id)]}
    if chosen is not None:
        lineage["chosen_logline"] = {"id": str(chosen.id), "text": chosen.text}
    return p, lineage


def revise_prompt(db: DB, project: Project, from_v: WorkVersion) -> tuple[prompts.Prompt, dict]:
    service.require_started(db, project.id)
    ptext, pid = premise_text(db, project.id)
    crit = latest_for(db, from_v.id)
    notes = docs.open_notes(db, from_v.id)
    p = prompts.script_revise(service.film(db, project), ptext, from_v.body, from_v.n,
                              critique_text=crit.body_md if crit else None,
                              notes=[(f'On "{n.quote}": ' if n.quote else "") + n.text for n in notes])
    lineage: dict[str, Any] = {
        "from_version_id": str(from_v.id), "from_n": from_v.n,
        "premise_version_id": str(pid) if pid else None,
        "critique_id": str(crit.id) if crit else None, "critique_round": crit.round if crit else None,
        "notes": [{"id": str(n.id), "text": n.text} for n in notes],
        "fact_ids": [str(f.id) for f in facts.kept(db, project.id)]}
    return p, lineage


# ----------------------------------------------------------------------------- jobs

class EmptyScript(ValueError):
    """The model's reply had no screenplay in it (the job fails with the reply in the error)."""


def _starter(ctx: JobContext):
    return types.SimpleNamespace(user_id=ctx.job.created_by, via="system")


def _write(ctx: JobContext, kind: str, from_id: uuid.UUID | None) -> dict:
    model = ctx.input["model"]
    with tenant_session(ctx.company_id) as db:
        project = db.get(Project, ctx.project_id)
        from_v = docs.version(db, from_id, project.id) if from_id else None
        p, lineage = revise_prompt(db, project, from_v) if from_v else draft_prompt(db, project)
        snap = snapshots.store(db, ctx.company_id, p.system, p.task)
    ctx.progress(f"Revising draft {from_v.n}" if from_v else "Writing the first draft")
    result = ctx.llm(kind, p.system, p.task, model, stream=True)
    ctx.check()
    raw, changes, proposed = prompts.split_changes(result.text)
    body = clean_fountain(raw)
    if not body:
        raise EmptyScript(f"the model's reply had no screenplay in it: {result.text[:1500]!r}")
    with tenant_session(ctx.company_id) as db:
        it = docs.item(db, ctx.project_id, "script")
        lineage.update(snapshot_id=str(snap), briefs=p.briefs, job_id=str(ctx.id))
        note_ids = [uuid.UUID(n["id"]) for n in lineage.get("notes", [])]
        v = docs.add_version(db, it, body, role="revision" if from_v else "draft", by_model=True,
                             changes=changes, data={"model": result.model or model}, lineage=lineage,
                             notes_done=note_ids)
        made = facts.propose(db, ctx.company_id, ctx.project_id, prompts.proposed_facts(proposed),
                             origin_type="version", origin_id=v.id, by=None)
        summary = f"The model wrote script v{v.n}" + (f" from v{from_v.n}" if from_v else "")
        activity.record(db, _starter(ctx), ctx.project_id, "created", service.SCRIPT_VERSION, v.id, summary,
                        {"n": v.n, "round": v.round, "job_id": str(ctx.id),
                         "notes_done": [str(i) for i in note_ids], "facts_proposed": [str(f.id) for f in made]})
        return {"version_id": str(v.id), "n": v.n, "round": v.round, "facts_proposed": len(made)}


@handler(DRAFT, pool="llm", max_attempts=1)
def script_draft(ctx: JobContext) -> dict:
    return _write(ctx, DRAFT, None)


@handler(REVISE, pool="llm", max_attempts=1)
def script_revise(ctx: JobContext) -> dict:
    return _write(ctx, REVISE, uuid.UUID(ctx.input["from_version_id"]))


@service.estimator("script_draft")
def _estimate_draft(db: DB, project: Project, version_id: uuid.UUID | None) -> tuple[str, int]:
    p, _ = draft_prompt(db, project)
    return DRAFT, p.input_chars


@service.estimator("script_revise")
def _estimate_revise(db: DB, project: Project, version_id: uuid.UUID | None) -> tuple[str, int]:
    if version_id is None:
        raise service.invalid("Name the script version to revise.")
    p, _ = revise_prompt(db, project, _script_version(db, project, version_id))
    return REVISE, p.input_chars


# ----------------------------------------------------------------------------- routes

class ScriptRun(BaseModel):
    max_cost_usd: float | None = Field(default=None, ge=0)


class ScriptRevise(ScriptRun):
    from_version_id: uuid.UUID


def _script_version(db: DB, project: Project, vid: uuid.UUID) -> WorkVersion:
    v = docs.version(db, vid, project.id)
    if db.get(WorkItem, v.item_id).kind != "script":
        raise service.invalid("That is not a script version.")
    return v


def _visible_script(db: DB, auth: Auth, project: Project, vid: uuid.UUID) -> WorkVersion:
    v = service.load_version(db, auth, project, vid)
    if db.get(WorkItem, v.item_id).kind != "script":
        raise service.invalid("That is not a script version.")
    return v


def _enqueue(db: DB, auth: Auth, project: Project, kind: str, p: prompts.Prompt, max_cost: float | None,
             extra: dict) -> Any:
    from studio.writing import quote
    model = quote.writing_model()
    quote.check(kind, model, p.input_chars, max_cost)
    it = docs.item(db, project.id, "script")
    return queue.enqueue(db, project.company_id, kind,
                         {"item_id": str(it.id), "model": model, "max_cost_usd": max_cost, **extra},
                         project_id=project.id, created_by=auth.user.id)


@router.post("/projects/{project_id}/script/draft", openapi_extra={"x-agent-tool": {"name": "draft_script", "kind": "write", "summary": "Draft the script"}}, status_code=status.HTTP_202_ACCEPTED, response_model=JobOut,
             responses={409: {"description": "Gate A not passed, or estimate above max_cost_usd"},
                        422: {"description": "max_cost_usd needed (the estimate is in the body)"}})
@activity.not_logged("queues a job; the job records what it wrote when it finishes")
def post_draft(project_id: uuid.UUID, body: ScriptRun, auth: Edit, db: DBDep):
    """Queue the first (or a fresh) model draft from the approved premise. Needs Gate A passed."""
    project = load_project(db, auth, project_id)
    service.require_started(db, project.id)
    gates.require_passed(db, project.id, "script")
    p, _ = draft_prompt(db, project)
    return _enqueue(db, auth, project, DRAFT, p, body.max_cost_usd, {})


@router.post("/projects/{project_id}/script/revise", openapi_extra={"x-agent-tool": {"name": "revise_script", "kind": "write", "summary": "Revise the script"}}, status_code=status.HTTP_202_ACCEPTED, response_model=JobOut,
             responses={409: {"description": "Gate A not passed, or estimate above max_cost_usd"},
                        422: {"description": "max_cost_usd needed (the estimate is in the body)"}})
@activity.not_logged("queues a job; the job records what it wrote when it finishes")
def post_revise(project_id: uuid.UUID, body: ScriptRevise, auth: Edit, db: DBDep):
    """Queue the next draft from a script version, its latest critique and its open notes."""
    project = load_project(db, auth, project_id)
    service.require_started(db, project.id)
    gates.require_passed(db, project.id, "script")
    v = _visible_script(db, auth, project, body.from_version_id)
    p, _ = revise_prompt(db, project, v)
    return _enqueue(db, auth, project, REVISE, p, body.max_cost_usd, {"from_version_id": str(v.id)})


@router.post("/projects/{project_id}/script/import", status_code=status.HTTP_201_CREATED,
             responses={422: {"description": "Empty, too large, or not UTF-8 text"}})
@activity.logged
def import_fountain(project_id: uuid.UUID, auth: Edit, db: DBDep, file: UploadFile = File(...),
                    name: str | None = None) -> dict:
    """Import a `.fountain` (or plain text) file as a new script version, text kept as it is."""
    project = load_project(db, auth, project_id)
    service.require_started(db, project.id)
    data = file.file.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise service.invalid("The file is larger than 2 MB.")
    try:
        body = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise service.invalid("The file is not UTF-8 text.") from None
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    it = docs.item(db, project.id, "script")
    try:
        v = docs.add_version(db, it, body, role="imported", by_user_id=auth.user.id,
                             name=name or (file.filename or "").rsplit(".", 1)[0] or None)
    except docs.Invalid as e:
        raise service.invalid(str(e)) from None
    activity.record(db, auth, project.id, "imported", service.SCRIPT_VERSION, v.id,
                    f"{auth.user.name} imported script v{v.n}", {"n": v.n, "filename": file.filename})
    return service.version_out(db, v)


def _filename(title: str, n: int) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower() or "script"
    return f"{slug[:60]}-v{n}.fountain"


@router.get("/projects/{project_id}/versions/{vid}/fountain", response_class=Response,
            responses={200: {"content": {"text/plain": {}}, "description": "The version's text as a .fountain file"}})
def export_fountain(project_id: uuid.UUID, vid: uuid.UUID, auth: View, db: DBDep) -> Response:
    project = load_project(db, auth, project_id)
    v = _visible_script(db, auth, project, vid)
    return Response(v.body, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{_filename(project.title, v.n)}"'})


class VersionName(BaseModel):
    name: str | None = Field(default=None, max_length=200)


@router.patch("/projects/{project_id}/versions/{vid}")
@activity.logged
def rename_version(project_id: uuid.UUID, vid: uuid.UUID, body: VersionName, auth: Edit, db: DBDep) -> dict:
    """Name (or, with an empty name, unname) a version. The text never changes."""
    project = load_project(db, auth, project_id)
    v = service.load_version(db, auth, project, vid)
    old = v.name
    docs.rename(db, v, body.name)
    it = db.get(WorkItem, v.item_id)
    activity.record(db, auth, project.id, "renamed", service.VERSION_ITEM_TYPE[it.kind], v.id,
                    f"{auth.user.name} named {it.title.lower()} v{v.n} “{v.name}”" if v.name
                    else f"{auth.user.name} removed the name of {it.title.lower()} v{v.n}",
                    {"n": v.n, "old": old, "new": v.name})
    return service.version_out(db, v)


def diff_lines(a: str, b: str) -> list[dict]:
    """Line diff in screenplay order: equal, remove (from a) and add (in b), with 1-based line numbers."""
    al, bl = a.splitlines(), b.splitlines()
    out: list[dict] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, al, bl, autojunk=False).get_opcodes():
        if tag == "equal":
            out += [{"op": "equal", "text": al[i], "a": i + 1, "b": j1 + (i - i1) + 1} for i in range(i1, i2)]
            continue
        out += [{"op": "remove", "text": al[i], "a": i + 1, "b": None} for i in range(i1, i2)]
        out += [{"op": "add", "text": bl[j], "a": None, "b": j + 1} for j in range(j1, j2)]
    return out


@router.get("/projects/{project_id}/versions/{a}/diff/{b}")
def diff(project_id: uuid.UUID, a: uuid.UUID, b: uuid.UUID, auth: View, db: DBDep) -> dict:
    """What changed from version a to version b (same item)."""
    project = load_project(db, auth, project_id)
    va, vb = service.load_version(db, auth, project, a), service.load_version(db, auth, project, b)
    if va.item_id != vb.item_id:
        raise service.invalid("Compare two versions of the same document.")
    lines = diff_lines(va.body, vb.body)
    return {"a": {"id": str(va.id), "n": va.n, "name": va.name},
            "b": {"id": str(vb.id), "n": vb.n, "name": vb.name},
            "lines": lines, "added": sum(x["op"] == "add" for x in lines),
            "removed": sum(x["op"] == "remove" for x in lines)}


# ----------------------------------------------------------------------------- Gate B (script)

def _item(db: DB, project, kind: str) -> WorkItem | None:
    try:
        return docs.item(db, project.id, kind)
    except docs.NotFound:
        return None


@registry.gate_requirement("script")
def script_requirement(db: DB, project) -> list[str]:
    it = _item(db, project, "script")
    if it is None or it.approved_version_id is None:
        return ["The script has an approved version."]
    reason = docs.needs_a_look_reason(db, it)
    return [f"The script needs a look: {reason}"] if reason else []


def script_versions(db: DB, project) -> dict[str, str]:
    out = {}
    for kind in ("script", "premise"):
        it = _item(db, project, kind)
        if it is not None and it.approved_version_id is not None:
            out[f"{kind}:{it.id}"] = str(it.approved_version_id)
    return out


# Snapshot only: registry.current() falls back to the snapshot functions (same answer), which
# keeps other registrants and test fakes for "script" composable.
registry.gate_snapshot("script", script_versions)


@registry.stage_items("script")
def script_items(db: DB, project) -> list[str]:
    it = _item(db, project, "script")
    if it is None:
        return []
    n = db.scalar(select(func.count()).select_from(WorkVersion).where(WorkVersion.item_id == it.id)) or 0
    c = db.scalar(select(func.count()).select_from(Critique).where(Critique.project_id == project.id)) or 0
    out = [f"{n} script version{'s' if n != 1 else ''}"] if n else []
    return out + ([f"{c} critique{'s' if c != 1 else ''}"] if c else [])


@registry.next_steps("script")
def script_steps(db: DB, project, principal) -> list[registry.Step]:
    base = f"/p/{project.id}"
    it = _item(db, project, "script")
    if it is None or service.settings_of(db, project.id) is None:
        return []
    latest = docs.latest(db, it.id)
    if latest is None:
        return [registry.Step("Draft the script", f"{base}/script")]
    href = f"{base}/script?v={latest.id}"
    reason = docs.needs_a_look_reason(db, it, latest)
    if reason:
        return [registry.Step(f"Needs a look: {reason}", href, kind="attention")]
    crit = latest_for(db, latest.id)
    if crit is None:
        return [registry.Step(f"Critique draft {latest.n}", href)]
    if it.approved_version_id == latest.id:
        return []
    steps = [registry.Step(f"Read the critique of draft {latest.n}", f"{href}&mode=critique&c={crit.id}")]
    if crit.passed:
        steps.append(registry.Step(f"Approve draft {latest.n}", href))
    else:
        steps.append(registry.Step(f"Revise draft {latest.n}", href))
    return steps
