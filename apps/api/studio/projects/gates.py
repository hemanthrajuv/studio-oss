# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stage gates: checklist ticks, passing and reopening, needs-a-look, and `require_passed()`.

A gate is passed when its stage's latest pass exists and is not reopened. A passed gate "needs a look"
when a version it approved (the `gate_snapshot` registry, stored on the pass) is no longer the approved
version (`current_versions`); that is computed on read and does not close later stages.
"""
from __future__ import annotations

import datetime as dt
import uuid

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db.models import Membership, Project, User
from studio.people.permissions import role_matches
from studio.projects import activity, registry
from studio.projects.errors import ApiError
from studio.projects.kinds import KIND_ORDER
from studio.projects.models import GateCheck, GatePass, ProjectStage
from studio.projects.stages import live_stages
from studio.agent import scope as run_scope


class GateClosed(ApiError):
    """Work in a stage was refused because the nearest earlier gate has not passed (409)."""

    def __init__(self, stage: ProjectStage):
        super().__init__(status.HTTP_409_CONFLICT, "gate_closed",
                         f"{stage.gate} ({stage.name}) has not passed yet.",
                         gate=stage.gate, stage_id=str(stage.id))
        # plain values, not the ORM row: callers often catch this after the session has closed
        self.gate, self.stage_id, self.stage_name, self.kind = stage.gate, stage.id, stage.name, stage.kind


def passes(db: DB, stage_id: uuid.UUID) -> list[GatePass]:
    """Every pass of a stage's gate, newest first."""
    return list(db.scalars(select(GatePass).where(GatePass.stage_id == stage_id)
                           .order_by(GatePass.passed_at.desc(), GatePass.id)))


def latest_pass(db: DB, stage_id: uuid.UUID) -> GatePass | None:
    found = passes(db, stage_id)
    return found[0] if found else None


def is_passed(p: GatePass | None) -> bool:
    return p is not None and p.reopened_at is None


def needs_look(db: DB, project: Project, stage: ProjectStage, p: GatePass | None) -> list[str]:
    """Item refs the current pass approved whose approved version has changed since."""
    if not is_passed(p) or not registry.has_versions(stage.kind):
        return []
    return registry.changed(p.approved_versions or {}, registry.current(db, project, stage.kind))


def stage_state(db: DB, project: Project, stage: ProjectStage, p: GatePass | None = None,
                *, loaded: bool = False) -> str:
    """"none" (no gate), "open", "passed" or "needs_look"."""
    if not stage.gate:
        return "none"
    if not loaded:
        p = latest_pass(db, stage.id)
    if not is_passed(p):
        return "open"
    return "needs_look" if needs_look(db, project, stage, p) else "passed"


def blocking_stage(stages: list[ProjectStage], kind: str, latest: dict[uuid.UUID, GatePass | None]
                   ) -> ProjectStage | None:
    """The nearest earlier gated, non-removed stage whose gate is not passed, or None.

    "Earlier" is by position when `kind` is a stage of the project; when it is not (removed, or never
    in the template), by canonical kind order.
    """
    own = next((s for s in stages if s.kind == kind), None)
    if own is not None:
        earlier = [s for s in stages if s.position < own.position and s.gate]
    else:
        earlier = [s for s in stages if KIND_ORDER[s.kind] < KIND_ORDER[kind] and s.gate]
    if not earlier:
        return None
    nearest = max(earlier, key=lambda s: s.position)
    return None if is_passed(latest.get(nearest.id)) else nearest


def require_passed(db: DB, project_id: uuid.UUID, kind: str) -> None:
    """Raise GateClosed (409 naming the gate) unless work in `kind` may proceed.

    Features call this in their service layer before writing work that belongs to a stage. A stage's
    own gate never blocks work inside it.
    """
    if kind not in KIND_ORDER:
        raise ValueError(f"unknown stage kind {kind!r}")
    stages = live_stages(db, project_id)
    latest = {s.id: latest_pass(db, s.id) for s in stages if s.gate}
    blocker = blocking_stage(stages, kind, latest)
    if blocker is not None:
        raise GateClosed(blocker)


# --- approver rule -------------------------------------------------------------------------------

def is_owner(db: DB, auth, project: Project) -> bool:
    m = db.get(Membership, (project.org_id, auth.user_id))
    return role_matches(m.role if m else None, "owner") or role_matches(auth.project_role, "owner")


def approver_label(db: DB, stage: ProjectStage) -> str:
    if stage.approver_user_id:
        u = db.get(User, stage.approver_user_id)
        return u.name if u else "the named approver"
    if stage.approver_role:
        return f"a {stage.approver_role}"
    return "an owner"


def can_approve(db: DB, auth, project: Project, stage: ProjectStage) -> bool:
    """The approver rule: the named approver, anyone whose effective project role is the approver
    role, or an owner. (The route's `gates.approve` permission is checked separately.)"""
    if not stage.gate:
        return False
    if is_owner(db, auth, project):
        return True
    if stage.approver_user_id is not None:
        return stage.approver_user_id == auth.user_id
    return stage.approver_role is not None and role_matches(auth.project_role or auth.role, stage.approver_role)


def check_approver(db: DB, auth, project: Project, stage: ProjectStage) -> None:
    if not stage.gate:
        raise ApiError(status.HTTP_409_CONFLICT, "no_gate", f"{stage.name} has no gate.")
    if not can_approve(db, auth, project, stage):
        raise ApiError(status.HTTP_403_FORBIDDEN, "not_approver",
                       f"Only {approver_label(db, stage)} (or an owner) can pass {stage.gate}.",
                       approver=approver_label(db, stage))


# --- checklist ------------------------------------------------------------------------------------

def checks(db: DB, stage: ProjectStage) -> dict[int, GateCheck]:
    return {c.idx: c for c in db.scalars(select(GateCheck).where(GateCheck.stage_id == stage.id))}


def open_checks(db: DB, stage: ProjectStage) -> list[str]:
    ticked = {i for i, c in checks(db, stage).items() if c.checked}
    return [label for i, label in enumerate(stage.checklist or []) if i not in ticked]


def tick(db: DB, auth, project: Project, stage: ProjectStage, idx: int, checked: bool) -> GateCheck:
    items = stage.checklist or []
    if not 0 <= idx < len(items):
        raise ApiError(status.HTTP_404_NOT_FOUND, "no_such_check", "That checklist box does not exist.")
    row = db.get(GateCheck, (stage.id, idx))
    now = dt.datetime.now(dt.UTC)
    if row is None:
        row = GateCheck(company_id=project.company_id, stage_id=stage.id, idx=idx, checked=checked,
                        by=auth.user_id, at=now)
        db.add(row)
    else:
        row.checked, row.by, row.at = checked, auth.user_id, now
    db.flush()
    activity.record(db, auth, project.id, "ticked" if checked else "unticked", "gate", stage.id,
                    f"{auth.user.name} {'ticked' if checked else 'unticked'} “{items[idx]}” on {stage.gate}",
                    {"idx": idx, "label": items[idx], "stage": stage.name})
    return row


# --- pass and reopen -----------------------------------------------------------------------------

def pass_gate(db: DB, auth, project: Project, stage: ProjectStage, anyway: bool = False,
              reason: str | None = None) -> GatePass:
    run_scope.check("gate", target=str(stage.id))  # a workflow run never decides a gate (agent-security 3.3)
    check_approver(db, auth, project, stage)
    current = latest_pass(db, stage.id)
    if is_passed(current) and not needs_look(db, project, stage, current):
        raise ApiError(status.HTTP_409_CONFLICT, "already_passed", f"{stage.gate} has already passed.")
    unmet = registry.unmet(db, project, stage.kind)
    if unmet:
        raise ApiError(status.HTTP_409_CONFLICT, "unmet",
                       f"{stage.gate} cannot pass yet: " + "; ".join(unmet), unmet=unmet)
    open_ = open_checks(db, stage)
    reason = (reason or "").strip() or None
    if open_ and not anyway:
        raise ApiError(status.HTTP_409_CONFLICT, "open_checks",
                       f"{len(open_)} checklist box(es) are not ticked. Tick them or approve anyway.",
                       open=open_)
    if open_ and not reason:
        raise ApiError(422, "reason_required",
                       "Approving anyway needs a reason.")
    p = GatePass(company_id=project.company_id, project_id=project.id, stage_id=stage.id,
                 passed_by=auth.user_id, anyway=bool(open_), open_checks=open_,
                 reason=reason, approved_versions=registry.snapshot(db, project, stage.kind))
    db.add(p)
    db.flush()
    db.refresh(p)
    summary = f"{auth.user.name} passed {stage.gate} ({stage.name})"
    if open_:
        summary += f" anyway: {reason}"
    activity.record(db, auth, project.id, "passed", "gate", stage.id, summary,
                    {"pass_id": str(p.id), "anyway": bool(open_), "open_checks": open_,
                     "approved_versions": p.approved_versions})
    return p


def reopen_gate(db: DB, auth, project: Project, stage: ProjectStage, reason: str) -> GatePass:
    run_scope.check("gate", target=str(stage.id))  # a workflow run never decides a gate (agent-security 3.3)
    check_approver(db, auth, project, stage)
    reason = (reason or "").strip()
    if not reason:
        raise ApiError(422, "reason_required", "Reopening needs a reason.")
    p = latest_pass(db, stage.id)
    if not is_passed(p):
        raise ApiError(status.HTTP_409_CONFLICT, "not_passed", f"{stage.gate} is not passed.")
    p.reopened_at, p.reopened_by, p.reopen_reason = dt.datetime.now(dt.UTC), auth.user_id, reason
    db.flush()
    activity.record(db, auth, project.id, "reopened", "gate", stage.id,
                    f"{auth.user.name} reopened {stage.gate} ({stage.name}): {reason}",
                    {"pass_id": str(p.id), "reason": reason})
    return p
