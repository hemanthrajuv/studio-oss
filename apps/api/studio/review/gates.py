# SPDX-License-Identifier: AGPL-3.0-or-later
"""Review gates: per-item sign-off by a named approver that blocks a downstream action until given.

One gate now, `keyframe_before_animate`. Actions that a gate blocks are listed in one registry
(`gated_action()`); each gated endpoint calls `require_open(db, auth, action, kind, id)` before quoting
or enqueueing anything, and a test walks the registry calling every endpoint with an unsigned subject.
takes-and-edits registers its animate endpoint here when it lands.

Approver resolution: the project's rule (a person or a role), else the generation stage's approver
(person or role, from stage-gates), else the company's owner (always the case in a workspace of one).
A gate opens when the subject's current verdict is an approval and, since the last rejection, someone
who is the approver gave one: the named person, anyone whose effective role on the project is the
approver role, or an owner when the gate falls back to the owner.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db.models import Membership, Project, ProjectMember, User
from studio.people.permissions import Role, role_matches
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.review import subjects, verdicts
from studio.review.models import GateRule

GATES: dict[str, dict[str, str]] = {
    "keyframe_before_animate": {"label": "Keyframe sign-off before animation", "subject_kind": "keyframe",
                                "short": "keyframe sign-off"},
}


@dataclasses.dataclass(frozen=True)
class GatedAction:
    """An action a gate blocks, and how to reach it over HTTP (for the registry test): `path` holds
    `{subject_id}`; `body` is the JSON sent (its string values may hold `{subject_id}` too)."""
    name: str
    gate: str
    method: str
    path: str
    body: dict[str, Any] | None = None


GATED_ACTIONS: dict[str, GatedAction] = {}


def gated_action(name: str, gate: str, *, method: str, path: str, body: dict[str, Any] | None = None) -> str:
    if gate not in GATES:
        raise ValueError(f"unknown gate {gate!r}")
    GATED_ACTIONS[name] = GatedAction(name, gate, method.upper(), path, body)
    return name


@dataclasses.dataclass
class Approver:
    source: str                 # rule | stage | owner
    user_id: uuid.UUID | None   # a named person
    role: str | None            # a role (rule or stage), or "owner" for the fallback
    name: str

    user_role: str | None = None  # a named person's effective role on the project

    def out(self, db: DB | None = None) -> dict[str, Any]:
        return {"id": str(self.user_id) if self.user_id else None, "name": self.name,
                "role": self.role or self.user_role, "source": self.source}


class GateBlocked(ApiError):
    def __init__(self, gate: str, s: subjects.Subject, approver: dict[str, Any]):
        g = GATES[gate]
        super().__init__(status.HTTP_409_CONFLICT, "gate_blocked",
                         f"{s.label} is waiting for {g['short']} by {approver['name']}.",
                         gate=gate, gate_label=g["label"],
                         subject={"kind": s.kind, "id": str(s.id), "label": s.label},
                         version={"id": str(s.id), "label": s.label}, approver=approver)


def rule(db: DB, project_id: uuid.UUID, gate: str) -> GateRule | None:
    return db.scalar(select(GateRule).where(GateRule.project_id == project_id, GateRule.gate == gate))


def _owner(db: DB, project: Project) -> Approver:
    owners = db.scalars(select(Membership).where(Membership.org_id == project.org_id,
                                                 Membership.role == Role.owner.value)
                        .order_by(Membership.created_at)).all()
    if len(owners) == 1:
        u = db.get(User, owners[0].user_id)
        return Approver("owner", owners[0].user_id, "owner", u.name if u else "the owner")
    return Approver("owner", None, "owner", "an owner")


def approver(db: DB, project: Project, gate: str) -> Approver:
    r = rule(db, project.id, gate)
    if r is not None and r.approver_user_id is not None:
        u = db.get(User, r.approver_user_id)
        return Approver("rule", r.approver_user_id, None, u.name if u else "the named approver",
                        effective_role(db, project, r.approver_user_id))
    if r is not None and r.approver_role is not None:
        return Approver("rule", None, str(r.approver_role), f"a {r.approver_role}")
    from studio.projects.stages import live_stages
    stage = next((st for st in live_stages(db, project.id) if st.kind == "generation"), None)
    if stage is not None and stage.approver_user_id is not None:
        u = db.get(User, stage.approver_user_id)
        return Approver("stage", stage.approver_user_id, None, u.name if u else "the named approver",
                        effective_role(db, project, stage.approver_user_id))
    if stage is not None and stage.approver_role is not None:
        return Approver("stage", None, str(stage.approver_role), f"the {stage.approver_role}")
    return _owner(db, project)


def effective_role(db: DB, project: Project, user_id: uuid.UUID) -> str | None:
    pm = db.get(ProjectMember, (project.id, user_id))
    if pm is not None:
        return str(pm.role)
    m = db.get(Membership, (project.org_id, user_id))
    return str(m.role) if m else None


def is_approver(db: DB, project: Project, a: Approver, user_id: uuid.UUID | None) -> bool:
    if user_id is None:
        return False
    if a.user_id is not None:
        return a.user_id == user_id
    if role_matches(a.role, Role.owner):
        m = db.get(Membership, (project.org_id, user_id))
        return m is not None and role_matches(m.role, Role.owner)
    return a.role is not None and role_matches(effective_role(db, project, user_id), a.role)


def enabled(db: DB, project_id: uuid.UUID, gate: str) -> bool:
    r = rule(db, project_id, gate)
    return True if r is None else r.enabled


def is_open(db: DB, project: Project, gate: str, s: subjects.Subject) -> tuple[bool, Approver]:
    a = approver(db, project, gate)
    if not enabled(db, project.id, gate):
        return True, a
    for v in verdicts.history(db, s.kind, s.id):  # newest first, back to the last rejection
        if v.verdict != "approved":
            break
        if is_approver(db, project, a, v.by_user_id):
            return True, a
    return False, a


def require_open(db: DB, auth, action: str, kind: str, subject_id: uuid.UUID | str) -> subjects.Subject:
    """Refuse a gated action with 409 `gate_blocked` (gate, subject, version, approver) until the gate's
    approver has approved this exact version. Returns the subject (404 when the person cannot see it)."""
    act = GATED_ACTIONS.get(action)
    if act is None:
        raise KeyError(f"action {action!r} is not in the gated-action registry")
    s = subjects.get(db, auth, kind, subject_id)
    if s.kind != GATES[act.gate]["subject_kind"]:
        return s
    project = db.get(Project, s.project_id)
    ok, a = is_open(db, project, act.gate, s)
    if not ok:
        raise GateBlocked(act.gate, s, a.out(db))
    return s


def state(db: DB, project: Project, gate: str) -> dict[str, Any]:
    r = rule(db, project.id, gate)
    a = approver(db, project, gate)
    return {"gate": gate, "label": GATES[gate]["label"], "enabled": r.enabled if r else True,
            "approver": a.out(db), "approver_user_id": str(r.approver_user_id) if r and r.approver_user_id else None,
            "approver_role": str(r.approver_role) if r and r.approver_role else None,
            "updated_at": r.updated_at if r else None}


def update_rule(db: DB, auth, project: Project, gate: str, *, enabled_: bool | None, approver_user_id,
                approver_role: str | None, set_approver: bool) -> dict[str, Any]:
    if gate not in GATES:
        raise ApiError(status.HTTP_404_NOT_FOUND, "no_such_gate", f"No gate {gate!r}.")
    if approver_user_id is not None and approver_role is not None:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "one_approver", "Name a person or a role, not both.")
    if approver_role is not None:
        try:
            Role(approver_role)
        except ValueError:
            raise ApiError(status.HTTP_400_BAD_REQUEST, "bad_role", f"Unknown role {approver_role!r}.") from None
        if approver_role == Role.client.value:
            raise ApiError(status.HTTP_400_BAD_REQUEST, "bad_role", "A client cannot be a gate's approver.")
    if approver_user_id is not None:
        role = effective_role(db, project, approver_user_id)
        if role is None or role == Role.client.value:
            raise ApiError(status.HTTP_400_BAD_REQUEST, "not_a_member",
                           "The approver must be a member of this project's team.")
    r = rule(db, project.id, gate)
    if r is None:
        r = GateRule(company_id=project.company_id, project_id=project.id, gate=gate)
        db.add(r)
    before = (r.enabled if r.enabled is not None else True, r.approver_user_id, r.approver_role)
    if enabled_ is not None:
        r.enabled = enabled_
    if set_approver:
        r.approver_user_id, r.approver_role = approver_user_id, approver_role
    r.updated_by, r.updated_at = auth.user_id, dt.datetime.now(dt.UTC)
    db.flush()
    after = state(db, project, gate)
    changes = []
    if enabled_ is not None and enabled_ != before[0]:
        changes.append("turned it on" if enabled_ else "turned it off")
    if set_approver and (approver_user_id, approver_role) != (before[1], before[2]):
        changes.append(f"named {after['approver']['name']} as approver")
    if changes:
        activity.record(db, auth, project.id, "changed", "review_gate", r.id,
                        f"{auth.user.name} {' and '.join(changes)} for {GATES[gate]['label'].lower()}",
                        {"gate": gate, "enabled": r.enabled, "approver": after["approver"]})
    return after
