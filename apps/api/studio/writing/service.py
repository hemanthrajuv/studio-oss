# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the writing routes and jobs share: the film a prompt knows, loaders with share checks, and the
read shapes agreed with the web app."""
from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db.models import Project, User
from studio.deps import Auth, not_found
from studio.people import shares
from studio.projects.errors import ApiError
from studio.writing import docs, facts, packs, prompts
from studio.writing.models import Idea, VersionNote, WorkItem, WorkVersion, WritingSettings

# item types (shares, task links, activity)
PREMISE_VERSION, SCRIPT_VERSION, CRITIQUE, STORY_FACT, IDEA = (
    "premise_version", "script_version", "critique", "story_fact", "idea")
VERSION_ITEM_TYPE = {"premise": PREMISE_VERSION, "script": SCRIPT_VERSION}

# Hooks the script and critique module (ds2) fills: critiques of versions, and critique rounds.
VersionCritiquesFn = Callable[[DB, list[uuid.UUID]], dict[uuid.UUID, list[dict]]]
RoundsFn = Callable[[DB, uuid.UUID], list[dict]]
VERSION_CRITIQUES: list[VersionCritiquesFn] = []
EXTRA_ROUNDS: list[RoundsFn] = []
# Estimators for GET /writing/estimate: action -> fn(db, project, version_id) -> (feature, input_chars)
ESTIMATORS: dict[str, Callable[[DB, Project, uuid.UUID | None], tuple[str, int]]] = {}


def estimator(action: str):
    def add(fn):
        ESTIMATORS[action] = fn
        return fn
    return add


# ---------------------------------------------------------------- errors

def not_started() -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, "writing_not_started", "This project's writing has not started yet.")


def invalid(message: str) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", message)


# ---------------------------------------------------------------- loading

def settings_of(db: DB, project_id: uuid.UUID) -> WritingSettings | None:
    return db.get(WritingSettings, project_id)


def require_started(db: DB, project_id: uuid.UUID) -> WritingSettings:
    s = settings_of(db, project_id)
    if s is None:
        raise not_started()
    return s


def load_item(db: DB, project: Project, kind: str) -> WorkItem:
    try:
        return docs.item(db, project.id, kind)
    except docs.NotFound:
        raise not_found("No such item.") from None


def load_version(db: DB, auth: Auth, project: Project, vid: uuid.UUID) -> WorkVersion:
    """A version of this project the person may see (clients: only shared ones); else 404."""
    try:
        v = docs.version(db, vid, project.id)
    except docs.NotFound:
        raise not_found("Version not found.") from None
    it = db.get(WorkItem, v.item_id)
    item_type = VERSION_ITEM_TYPE.get(it.kind, it.kind)
    if not shares.can_see(db, auth, project.id, item_type, v.id):
        raise not_found("Version not found.")
    return v


def visible_versions(db: DB, auth: Auth, project: Project, kind: str, vs: list[WorkVersion]) -> list[WorkVersion]:
    ok = shares.visible(db, auth, project.id, VERSION_ITEM_TYPE.get(kind, kind), [v.id for v in vs])
    return [v for v in vs if v.id in ok]


def is_guest(db: DB, auth: Auth, project: Project) -> bool:
    return bool(shares.is_guest(auth.project_role)) if auth.project_id == project.id else False


# ---------------------------------------------------------------- the film a prompt knows

def gates_text(db: DB, project: Project) -> str:
    from studio.projects.models import ProjectStage
    stages = db.scalars(select(ProjectStage).where(ProjectStage.project_id == project.id,
                                                   ProjectStage.kind.in_(("premise", "script")),
                                                   ProjectStage.removed_at.is_(None))
                        .order_by(ProjectStage.position)).all()
    out = []
    for s in stages:
        if s.gate and s.checklist:
            out.append(f"{s.gate} ({s.name}):\n" + "\n".join(f"- {c}" for c in s.checklist))
    return "\n\n".join(out)


def film(db: DB, project: Project) -> prompts.Film:
    """Everything every writing prompt of this project knows: title, brief, kept facts, gates, packs."""
    s = settings_of(db, project.id)
    return prompts.Film(title=project.title, brief=s.brief if s else "", facts=facts.canon(db, project.id),
                        gates=gates_text(db, project), craft=packs.craft(), checks=packs.rubric().text())


def chosen_idea(db: DB, project_id: uuid.UUID) -> Idea | None:
    return db.scalar(select(Idea).where(Idea.project_id == project_id, Idea.chosen.is_(True)))


def script_source(db: DB, project_id: uuid.UUID) -> WorkVersion | None:
    """The script a premise is drawn from: the approved script version, else the latest."""
    it = docs.item(db, project_id, "script")
    if it.approved_version_id:
        return db.get(WorkVersion, it.approved_version_id)
    return docs.latest(db, it.id)


def premise_prompt(db: DB, project: Project, from_version: WorkVersion | None) -> tuple[prompts.Prompt, dict]:
    """The premise prompt for a fresh draft or, with `from_version`, a revision; and its lineage."""
    s = require_started(db, project.id)
    lineage: dict[str, Any] = {}
    if s.entry == "script":
        src = script_source(db, project.id)
        if src is None:
            raise ApiError(status.HTTP_409_CONFLICT, "no_script", "There is no script to draw the premise from.")
        source_kind, source_text = "script", src.body
        lineage["script_version_id"], lineage["script_n"] = str(src.id), src.n
    else:
        source_kind, source_text = "idea", s.idea_text or ""
    notes: list[VersionNote] = []
    if from_version is not None:
        notes = docs.open_notes(db, from_version.id)
        lineage.update(from_version_id=str(from_version.id), from_n=from_version.n,
                       notes=[{"id": str(n.id), "text": n.text} for n in notes])
    chosen = chosen_idea(db, project.id)
    if chosen is not None:
        lineage["chosen_logline"] = {"id": str(chosen.id), "text": chosen.text}
    p = prompts.premise(film(db, project), source_kind, source_text,
                        prev_text=from_version.body if from_version else None,
                        notes=[(f'On "{n.quote}": ' if n.quote else "") + n.text for n in notes],
                        chosen_logline=chosen.text if chosen else None)
    return p, lineage


def loglines_prompt(db: DB, project: Project, count: int) -> prompts.Prompt:
    s = require_started(db, project.id)
    prem = docs.item(db, project.id, "premise")
    v = db.get(WorkVersion, prem.approved_version_id) if prem.approved_version_id else docs.latest(db, prem.id)
    if v is not None:
        kind, text = "premise", v.body
    elif s.entry == "script":
        src = script_source(db, project.id)
        kind, text = "script", src.body if src else ""
    else:
        kind, text = "idea", s.idea_text or ""
    existing = [i.text for i in db.scalars(select(Idea).where(Idea.project_id == project.id, Idea.status != "cut"))]
    return prompts.loglines(film(db, project), kind, text, count, existing=existing)


# ---------------------------------------------------------------- read shapes

def people(db: DB, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, dict]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: {"id": str(u.id), "name": u.name} for u in db.scalars(select(User).where(User.id.in_(ids)))}


def critiques_of(db: DB, version_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    out: dict[uuid.UUID, list[dict]] = {}
    for fn in VERSION_CRITIQUES:
        for k, v in fn(db, version_ids).items():
            out.setdefault(k, []).extend(v)
    return out


def version_row(v: WorkVersion, approved_id: uuid.UUID | None, names: dict, critiques: list[dict] | None = None
                ) -> dict:
    return {"id": str(v.id), "n": v.n, "round": v.round, "role": v.role, "name": v.name, "colour": v.colour,
            "by_model": v.by_model, "by_user": names.get(v.by_user_id), "model": (v.data or {}).get("model")
            if isinstance(v.data, dict) else None, "created_at": v.created_at.isoformat(),
            "approved": v.id == approved_id, "critiques": critiques or []}


def note_out(n: VersionNote, names: dict, done_n: dict[uuid.UUID, int]) -> dict:
    return {"id": str(n.id), "text": n.text, "quote": n.quote, "line_from": n.line_from, "line_to": n.line_to,
            "by": names.get(n.by), "at": n.at.isoformat(),
            "done_by_version_id": str(n.done_by_version_id) if n.done_by_version_id else None,
            "done_by_n": done_n.get(n.done_by_version_id) if n.done_by_version_id else None}


def notes_out(db: DB, version_id: uuid.UUID) -> list[dict]:
    ns = docs.notes(db, version_id)
    names = people(db, (n.by for n in ns))
    done_ids = {n.done_by_version_id for n in ns if n.done_by_version_id}
    done_n = {v.id: v.n for v in db.scalars(select(WorkVersion).where(WorkVersion.id.in_(done_ids)))} if done_ids else {}
    return [note_out(n, names, done_n) for n in ns]


def version_out(db: DB, v: WorkVersion) -> dict:
    it = db.get(WorkItem, v.item_id)
    names = people(db, [v.by_user_id])
    crit = critiques_of(db, [v.id]).get(v.id, [])
    out = version_row(v, it.approved_version_id, names, crit)
    out.update(kind=it.kind, item_id=str(it.id), body=v.body, changes=v.changes, data=v.data,
               based_on=v.based_on, lineage=v.lineage, notes=notes_out(db, v.id),
               needs_a_look_reason=docs.needs_a_look_reason(db, it, v) if docs.latest(db, it.id) == v else None)
    return out


def item_out(db: DB, it: WorkItem, running: set[str]) -> dict:
    latest_v = docs.latest(db, it.id)
    appr = docs.current_approval(db, it.id)
    approved_v = db.get(WorkVersion, it.approved_version_id) if it.approved_version_id else None
    names = people(db, [appr.approved_by] if appr else [])
    return {"id": str(it.id), "kind": it.kind, "title": it.title, "status": docs.status(db, it, running),
            "approved_version_id": str(it.approved_version_id) if it.approved_version_id else None,
            "latest_version_id": str(latest_v.id) if latest_v else None, "latest_n": latest_v.n if latest_v else None,
            "approved_n": approved_v.n if approved_v else None,
            "approved_by": names.get(appr.approved_by) if appr else None,
            "approved_at": appr.approved_at.isoformat() if appr else None,
            "needs_a_look_reason": docs.needs_a_look_reason(db, it, latest_v)}


def rounds(db: DB, project_id: uuid.UUID) -> list[dict]:
    it = docs.item(db, project_id, "script")
    out = [{"round": v.round, "kind": "draft", "version_id": str(v.id), "n": v.n, "critique_id": None}
           for v in docs.versions(db, it.id) if v.round is not None]
    for fn in EXTRA_ROUNDS:
        out += fn(db, project_id)
    return sorted(out, key=lambda r: r["round"])


def writing_out(db: DB, auth: Auth, project: Project) -> dict:
    s = settings_of(db, project.id)
    if s is None:
        return {"started": False, "entry": None, "idea_text": None, "brief": None, "script_round": None,
                "items": [], "rounds": [], "chosen_logline": None}
    running = docs.running_items(db, project.id)
    chosen = chosen_idea(db, project.id)
    guest = is_guest(db, auth, project)
    return {"started": True, "entry": s.entry, "idea_text": None if guest else s.idea_text,
            "brief": None if guest else s.brief, "script_round": s.script_round,
            "items": [item_out(db, it, running) for it in docs.items(db, project.id)],
            "rounds": [] if guest else rounds(db, project.id),
            "chosen_logline": {"id": str(chosen.id), "text": chosen.text} if chosen and not guest else None}
