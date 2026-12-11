# SPDX-License-Identifier: AGPL-3.0-or-later
"""`can_animate`: the one check that decides whether a keyframe may be animated (video-takes spec, "Single
check before animating").

It is a list of named checks run in order by every path that quotes takes from a keyframe (the pair quote,
re-roll, re-seed), before anything is quoted or queued. Each check raises an `ApiError` (409) whose body
the person reads; the first refusal wins.

    register("my_rule", fn, order=30)       # fn(ctx: AnimateContext) -> None, raises ApiError to refuse
    can_animate(db, auth, project, shot, keyframe, relation="pair")

This change registers:
- `review_gate` (order 10): review-and-approval's `gates.require_open` for the action `takes.animate`,
  whose `GateBlocked` is 409 `gate_blocked` naming the approver. The action is also put in review's
  gated-action registry, addressed by the keyframe (`POST /api/keyframes/{id}/pairs/quote`).
- `chosen_keyframe` (order 50): the keyframe must be the shot's chosen keyframe ("choose a keyframe first",
  or a refusal naming the chosen one). Re-seed pairs start from a frame grabbed from a take, not from the
  chosen keyframe, so the rule is skipped for relation `reseed`.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session as DB

from studio.projects.errors import ApiError

ANIMATE_ACTION = "takes.animate"
CHOOSE_A_KEYFRAME = "Choose a keyframe first: a shot is animated from its chosen keyframe."


@dataclasses.dataclass
class AnimateContext:
    db: DB
    auth: Any
    project: Any
    shot: Any
    keyframe: Any
    relation: str = "pair"   # pair | reroll | reseed


Check = Callable[[AnimateContext], None]


@dataclasses.dataclass(frozen=True)
class _Entry:
    name: str
    order: int
    fn: Check


_CHECKS: dict[str, _Entry] = {}


def register(name: str, fn: Check, *, order: int = 50) -> None:
    """Add (or replace, by name) a check. Lower `order` runs first."""
    _CHECKS[name] = _Entry(name, order, fn)


def unregister(name: str) -> None:
    _CHECKS.pop(name, None)


def checks() -> list[str]:
    return [e.name for e in sorted(_CHECKS.values(), key=lambda e: (e.order, e.name))]


def can_animate(db: DB, auth: Any, project: Any, shot: Any, keyframe: Any, *, relation: str = "pair") -> None:
    """Run every check in order; the first refusal is raised."""
    ctx = AnimateContext(db, auth, project, shot, keyframe, relation)
    for e in sorted(_CHECKS.values(), key=lambda e: (e.order, e.name)):
        e.fn(ctx)


def refusals(db: DB, auth: Any, project: Any, shot: Any, keyframe: Any, *, relation: str = "pair") -> list[dict]:
    """Every check's refusal (not just the first), for a screen that shows why Animate is disabled."""
    ctx = AnimateContext(db, auth, project, shot, keyframe, relation)
    out = []
    for e in sorted(_CHECKS.values(), key=lambda e: (e.order, e.name)):
        try:
            e.fn(ctx)
        except ApiError as err:
            out.append({"check": e.name, "error": err.error, "detail": err.detail, **err.extra})
    return out


# --- built-in checks --------------------------------------------------------------------------------

def no_keyframe_chosen(shot: Any) -> ApiError:
    return ApiError(409, "choose_a_keyframe", CHOOSE_A_KEYFRAME, shot_id=str(shot.id))


def _chosen_keyframe(ctx: AnimateContext) -> None:
    k, shot = ctx.keyframe, ctx.shot
    if k.shot_id != shot.id:
        raise ApiError(404, "not_found", "That keyframe belongs to another shot.")
    if k.state != "ready" or k.media_id is None:
        raise ApiError(409, "keyframe_not_ready", f"Keyframe v{k.n} has no picture yet.")
    if ctx.relation == "reseed":
        return
    if shot.chosen_keyframe_id is None:
        raise no_keyframe_chosen(shot)
    if shot.chosen_keyframe_id != k.id:
        from studio.generation.models import Keyframe
        chosen = ctx.db.get(Keyframe, shot.chosen_keyframe_id)
        label = f"v{chosen.n}" + (" (final)" if chosen.tier == "final" else "") if chosen else "another one"
        raise ApiError(409, "not_chosen_keyframe",
                       f"Keyframe v{k.n} is not {shot.code}'s chosen keyframe; {shot.code} animates from "
                       f"keyframe {label}. Choose this one first to animate it.",
                       chosen_keyframe_id=str(shot.chosen_keyframe_id), chosen_label=label)


def _review_gate(ctx: AnimateContext) -> None:
    from studio.review import gates
    gates.require_open(ctx.db, ctx.auth, ANIMATE_ACTION, "keyframe", ctx.keyframe.id)


def _install() -> None:
    register("chosen_keyframe", _chosen_keyframe, order=50)
    try:
        from studio.review import gates
    except ImportError:  # review-and-approval not installed: the chosen-keyframe rule alone decides
        return
    if ANIMATE_ACTION not in gates.GATED_ACTIONS:
        gates.gated_action(ANIMATE_ACTION, "keyframe_before_animate", method="POST",
                           path="/api/keyframes/{subject_id}/pairs/quote")
    register("review_gate", _review_gate, order=10)


_install()
