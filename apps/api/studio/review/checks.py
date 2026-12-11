# SPDX-License-Identifier: AGPL-3.0-or-later
"""Automatic checks (auto-checks): every new keyframe or take version is judged against a rubric when its
project has checks on. Checks never write verdicts; a failing check labels the output "likely fails" and
puts it first in the review queue.

Flow: generation-core / takes-and-edits fire `generation.events.output_completed(kind, id)` → `on_output`
queues a check (an `auto_checks` row) and its first job: `review.framegrid` (render pool) for a video,
which tiles evenly spaced frames into one labelled contact sheet, then `review.judge` (llm pool), which
sends the sheet (or the keyframe picture) with the rubric to the model gateway and scores the answer.

GET  /review/{kind}/{id}/autocheck          projects.view          the latest check, in full
POST /review/{kind}/{id}/autocheck          review.autocheck.run   run a check now (also when checks are off)
GET  /projects/{id}/review-settings         projects.view
PUT  /projects/{id}/review-settings         review.autocheck.run   checks on/off, grid size
"""
from __future__ import annotations

import datetime as dt
import functools
import logging
import math
import os
import pathlib
import uuid
from typing import Annotated, Any

import yaml
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.media import signing
from studio.people import shares
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.review import perms, subjects
from studio.review.models import AutoCheck, ReviewSettings

log = logging.getLogger("studio.review")
router = APIRouter(tags=["review"])

FRAMEGRID = "review.framegrid"
JUDGE = "review.judge"
FEATURE = "review.judge"
RUBRIC_FOR = {"keyframe": "keyframe-basics", "take": "take-basics"}
GRID_MIN, GRID_MAX = 4, 25

ItemView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW, project_param=None, project_from_item=True))]
ItemRun = Annotated[Auth, Depends(require(perms.AUTOCHECK_RUN, project_param=None, project_from_item=True))]
ProjectView = Annotated[Auth, Depends(require(perms.PROJECTS_VIEW))]
ProjectRun = Annotated[Auth, Depends(require(perms.AUTOCHECK_RUN))]


# --- rubrics -----------------------------------------------------------------------------------------

@functools.cache
def rubrics() -> dict[str, dict[str, Any]]:
    """The built-in rubrics (studio/review/rubrics.yaml), checked once on first use."""
    data = yaml.safe_load((pathlib.Path(__file__).with_name("rubrics.yaml")).read_text())
    for key, r in data.items():
        keys = [c["key"] for c in r["criteria"]]
        if len(keys) != len(set(keys)) or not keys:
            raise ValueError(f"rubric {key}: criteria keys must be unique and present")
        if not (0 < r["threshold"] <= 1 and 0 < r["fail_below"] <= 1):
            raise ValueError(f"rubric {key}: threshold and fail_below lie in (0, 1]")
        if any(c["weight"] <= 0 for c in r["criteria"]):
            raise ValueError(f"rubric {key}: weights are positive")
    return data


def rubric(key: str) -> dict[str, Any]:
    return {"key": key, **rubrics()[key]}


# learning-loop 6.1 points these at the company's rubric versions (studio.learning.evals.install):
# RUBRIC_SOURCE(db, key, version=None) -> the company's live version (once it activated one) or its own
# version with that number; LIBRARY_RUBRIC(key, version) -> a library version. None means "not there".
RUBRIC_SOURCE = None
LIBRARY_RUBRIC = None


def rubric_for(kind: str, db: DB | None = None) -> dict[str, Any] | None:
    key = RUBRIC_FOR.get(kind)
    if key and db is not None and RUBRIC_SOURCE is not None:
        r = RUBRIC_SOURCE(db, key)
        if r is not None:
            return r
    return rubric(key) if key else None


def rubric_at(db: DB, key: str, version: int) -> dict[str, Any] | None:
    """The rubric a check recorded: the company's own version, else the built-in one, else the library's."""
    r = RUBRIC_SOURCE(db, key, version) if RUBRIC_SOURCE is not None else None
    if r is None and key in rubrics() and rubrics()[key]["version"] == version:
        r = rubric(key)
    if r is None and LIBRARY_RUBRIC is not None:
        r = LIBRARY_RUBRIC(key, version)
    return r


def judge_model() -> str:
    from studio.writing.quote import writing_model
    return os.environ.get("STUDIO_JUDGE_MODEL", "").strip() or writing_model()


# --- tiles, scores and usable spans --------------------------------------------------------------------

def tiles(duration: float, n: int) -> list[dict[str, float]]:
    """`n` evenly spaced tiles over the clip: tile k (1-based) covers [start, end) and shows the frame at start."""
    step = duration / n
    return [{"n": k + 1, "t": round(k * step, 4), "start": round(k * step, 4),
             "end": round(duration if k == n - 1 else (k + 1) * step, 4)} for k in range(n)]


def frame_time(t: float, fps: float, last: float) -> float:
    """The frame on screen at `t`: `t` snapped down to a frame boundary (frames at k/fps), never past the
    clip's last frame `last`. Tiles past the last frame (short or low-fps clips) show the last frame."""
    return round(min(math.floor(t * fps + 1e-6) / fps, last), 4)


def grid_shape(n: int) -> tuple[int, int]:
    cols = math.ceil(math.sqrt(n))
    return cols, math.ceil(n / cols)


def schema_for(r: dict[str, Any]) -> dict[str, Any]:
    keys = [c["key"] for c in r["criteria"]]
    return {
        "type": "object", "additionalProperties": False, "required": ["criteria", "notes"],
        "properties": {
            "criteria": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "required": ["key", "score", "note", "failed_tiles"],
                "properties": {"key": {"type": "string", "enum": keys},
                               "score": {"type": "number", "minimum": 0, "maximum": 1},
                               "note": {"type": "string"},
                               "failed_tiles": {"type": "array", "items": {"type": "integer", "minimum": 1}}}}},
            "notes": {"type": "string"}}}


class JudgeError(Exception):
    """The judge's answer cannot be scored (a criterion missing or repeated)."""


def score(r: dict[str, Any], answer: dict[str, Any], grid: list[dict[str, float]] | None) -> dict[str, Any]:
    """Score a judge answer against rubric `r`. `grid` is the tile list for a video, None for a picture."""
    got = {}
    for c in answer.get("criteria", []):
        if c["key"] in got:
            raise JudgeError(f"the judge scored {c['key']} twice")
        got[c["key"]] = c
    missing = [c["key"] for c in r["criteria"] if c["key"] not in got]
    if missing:
        raise JudgeError(f"the judge left out {', '.join(missing)}")
    n_tiles = len(grid) if grid else 0
    criteria, bad_tiles, critical_failed = [], set(), False
    for c in r["criteria"]:
        a = got[c["key"]]
        failed = a["score"] < r["fail_below"]
        tiles_failed = sorted({t for t in a.get("failed_tiles", []) if 1 <= t <= n_tiles})
        if c["critical"]:
            if failed:
                critical_failed = True
                bad_tiles |= set(tiles_failed) if tiles_failed else set(range(1, n_tiles + 1))
            else:
                bad_tiles |= set(tiles_failed)
        criteria.append({"key": c["key"], "label": c["label"], "weight": c["weight"], "critical": c["critical"],
                         "score": round(float(a["score"]), 4), "failed": failed, "note": a["note"].strip(),
                         "failed_tiles": tiles_failed})
    total = sum(c["weight"] for c in r["criteria"])
    overall = round(sum(c["weight"] * x["score"] for c, x in zip(r["criteria"], criteria)) / total, 4)
    return {"criteria": criteria, "score": overall,
            "passed": overall >= r["threshold"] and not critical_failed,
            "usable_spans": usable_spans(grid, bad_tiles) if grid else [],
            "notes": (answer.get("notes") or "").strip() or None}


def usable_spans(grid: list[dict[str, float]], bad: set[int]) -> list[dict[str, float]]:
    """Merged time ranges of the tiles with no critical failure."""
    spans: list[dict[str, float]] = []
    for t in grid:
        if t["n"] in bad:
            continue
        if spans and math.isclose(spans[-1]["end"], t["start"], abs_tol=1e-6):
            spans[-1]["end"] = t["end"]
        else:
            spans.append({"start": t["start"], "end": t["end"]})
    return spans


# --- settings and starting a check ----------------------------------------------------------------------

def default_enabled() -> bool:
    """Checks are on for a project that never set them (the product default). Under STUDIO_ENV=test the
    default is off, so other changes' tests that count a project's jobs see only their own;
    STUDIO_AUTOCHECK_DEFAULT=on|off overrides both. A project's own setting always wins."""
    from studio.config import get_settings
    raw = os.environ.get("STUDIO_AUTOCHECK_DEFAULT", "").strip().lower()
    if raw in ("on", "off"):
        return raw == "on"
    return not get_settings().is_test


def settings_of(db: DB, project_id: uuid.UUID) -> ReviewSettings:
    s = db.get(ReviewSettings, project_id)
    if s is not None:
        return s
    return ReviewSettings(project_id=project_id, autocheck_enabled=default_enabled(), grid_frames=9)


def start(db: DB, company_id: uuid.UUID, s: subjects.Subject, *, by: uuid.UUID | None = None,
          force: bool = False) -> AutoCheck | None:
    """Queue a check of `s` and its first job. Returns None when its kind has no rubric, checks are off (and
    not `force`), or a check of it is already queued or running."""
    from studio.jobs import queue

    r = rubric_for(s.kind, db)
    if r is None:
        return None
    if not force and not settings_of(db, s.project_id).autocheck_enabled:
        return None
    busy = db.scalar(select(AutoCheck.id).where(AutoCheck.subject_kind == s.kind, AutoCheck.subject_id == s.id,
                                                AutoCheck.status.in_(("queued", "running"))))
    if busy is not None:
        return None if not force else db.get(AutoCheck, busy)
    c = AutoCheck(company_id=company_id, project_id=s.project_id, subject_kind=s.kind, subject_id=s.id,
                  status="queued", rubric_key=r["key"], rubric_version=r["version"], judge_model=judge_model(),
                  requested_by=by)
    db.add(c)
    db.flush()
    first = FRAMEGRID if s.is_video else JUDGE
    job = queue.enqueue(db, company_id, first, {"check_id": str(c.id)}, project_id=s.project_id, created_by=by)
    c.job_id = job.id
    db.flush()
    return c


def on_output(kind: str, item_id: Any) -> None:
    """generation.events subscriber: queue a check of a new output in its own transaction. The output's
    own transaction may not have committed yet, so the jobs wait (retry) until the output is ready."""
    if kind not in RUBRIC_FOR or subjects.kind_of(kind) is None:
        return  # no rubric, or the kind is not registered yet (take: takes-and-edits registers it)
    from studio.db import owner_engine, tenant_session
    from studio.db.models import Project

    with DB(owner_engine()) as owner:  # trusted internal lookup: which company and project the output is in
        s = subjects.load(owner, kind, uuid.UUID(str(item_id)))
        project = owner.get(Project, s.project_id) if s else None
        company_id = project.company_id if project else None
    if s is None or company_id is None:
        return
    with tenant_session(company_id) as db:
        start(db, company_id, s)


def install() -> None:
    from studio.generation import events
    events.on_output_completed(on_output)


# --- routes ----------------------------------------------------------------------------------------------

class CheckOut(BaseModel):
    id: uuid.UUID
    subject_kind: str
    subject_id: uuid.UUID
    status: str
    rubric_key: str
    rubric_version: int
    judge_model: str | None
    score: float | None
    passed: bool | None
    likely_fails: bool
    threshold: float
    criteria: list[dict[str, Any]]
    usable_spans: list[dict[str, float]]
    notes: str | None
    grid: dict[str, Any] | None
    error: str | None
    job_id: uuid.UUID | None
    trace_id: str | None
    created_at: dt.datetime
    updated_at: dt.datetime


class SettingsIn(BaseModel):
    autocheck_enabled: bool | None = None
    grid_frames: int | None = Field(None, ge=GRID_MIN, le=GRID_MAX)


class SettingsOut(BaseModel):
    project_id: uuid.UUID
    autocheck_enabled: bool
    grid_frames: int


def check_out(c: AutoCheck) -> CheckOut:
    r = rubrics().get(c.rubric_key, {})
    grid = None
    if c.grid_asset_id is not None:
        url, expires = signing.sign(c.grid_asset_id)
        grid = {"media_id": str(c.grid_asset_id), "url": url,
                "expires_at": dt.datetime.fromtimestamp(expires, dt.UTC).isoformat()}
    return CheckOut(id=c.id, subject_kind=c.subject_kind, subject_id=c.subject_id, status=c.status,
                    rubric_key=c.rubric_key, rubric_version=c.rubric_version, judge_model=c.judge_model,
                    score=c.score, passed=c.passed, likely_fails=c.status == "done" and c.passed is False,
                    threshold=r.get("threshold", 0), criteria=c.criteria or [], usable_spans=c.usable_spans or [],
                    notes=c.notes, grid=grid, error=c.error, job_id=c.job_id, trace_id=c.trace_id,
                    created_at=c.created_at, updated_at=c.updated_at)


def _team_subject(db: DB, auth: Auth, kind: str, subject_id: str) -> subjects.Subject:
    s = subjects.get(db, auth, kind, subject_id)
    if shares.is_guest(auth.project_role):
        raise not_found("Not found.")  # checks are internal: clients never see them
    return s


@router.get("/review/{kind}/{subject_id}/autocheck")
def get_check(kind: str, subject_id: str, auth: ItemView, db: DBDep) -> CheckOut:
    s = _team_subject(db, auth, kind, subject_id)
    c = db.scalar(select(AutoCheck).where(AutoCheck.subject_kind == s.kind, AutoCheck.subject_id == s.id)
                  .order_by(AutoCheck.created_at.desc()).limit(1))
    if c is None:
        raise not_found(f"{s.label} has not been checked.")
    return check_out(c)


@router.post("/review/{kind}/{subject_id}/autocheck", status_code=201)
@activity.logged
def run_check(kind: str, subject_id: str, auth: ItemRun, db: DBDep) -> CheckOut:
    s = _team_subject(db, auth, kind, subject_id)
    if rubric_for(s.kind) is None:
        raise ApiError(400, "no_rubric", f"There is no automatic check for {s.kind}s yet.")
    if s.state != "ready" or s.media_id is None:
        raise ApiError(400, "not_ready", f"{s.label} is not finished yet.")
    project = load_project(db, auth, s.project_id)
    c = start(db, project.company_id, s, by=auth.user_id, force=True)
    activity.record(db, auth, s.project_id, "checked", s.kind, s.id, f"{auth.user.name} ran a check on {s.label}",
                    {"check_id": str(c.id)})
    return check_out(c)


@router.get("/projects/{project_id}/review-settings")
def get_settings(project_id: uuid.UUID, auth: ProjectView, db: DBDep) -> SettingsOut:
    project = load_project(db, auth, project_id)
    s = settings_of(db, project.id)
    return SettingsOut(project_id=project.id, autocheck_enabled=s.autocheck_enabled, grid_frames=s.grid_frames)


@router.put("/projects/{project_id}/review-settings")
@activity.logged
def put_settings(project_id: uuid.UUID, body: SettingsIn, auth: ProjectRun, db: DBDep) -> SettingsOut:
    project = load_project(db, auth, project_id)
    s = db.get(ReviewSettings, project.id)
    if s is None:
        s = ReviewSettings(project_id=project.id, company_id=project.company_id,
                           autocheck_enabled=default_enabled(), grid_frames=9)
        db.add(s)
    changes = {}
    if body.autocheck_enabled is not None and body.autocheck_enabled != s.autocheck_enabled:
        s.autocheck_enabled = changes["autocheck_enabled"] = body.autocheck_enabled
    if body.grid_frames is not None and body.grid_frames != s.grid_frames:
        s.grid_frames = changes["grid_frames"] = body.grid_frames
    s.updated_by, s.updated_at = auth.user_id, dt.datetime.now(dt.UTC)
    db.flush()
    if changes:
        words = []
        if "autocheck_enabled" in changes:
            words.append("turned automatic checks " + ("on" if changes["autocheck_enabled"] else "off"))
        if "grid_frames" in changes:
            words.append(f"set the frame grid to {changes['grid_frames']} frames")
        activity.record(db, auth, project.id, "updated", "review_settings", project.id,
                        f"{auth.user.name} {' and '.join(words)}", changes)
    return SettingsOut(project_id=project.id, autocheck_enabled=s.autocheck_enabled, grid_frames=s.grid_frames)
