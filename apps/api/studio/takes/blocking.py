# SPDX-License-Identifier: AGPL-3.0-or-later
"""Blender blocking: an LLM writes a Blender script from the shot plan, the sandbox renders it, and the
render becomes a composition reference of the shot (blender-blocking spec).

    blocking.script  (llm pool)     brief → {script, notes}; static check; store; queue the render
    blocking.render  (render pool)  static check again; sandbox; store outputs; attach as a reference

Every request makes a new `blocking_runs` row (n = 1, 2, ...): a revision with a note or a hand edit keeps
the earlier run, its script and its render (spec, "Edit and re-run").
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.db import tenant_session
from studio.db.models import Asset
from studio.jobs import queue
from studio.jobs.context import Cancelled, JobContext
from studio.jobs.registry import handler
from studio.takes import allowlist, sandbox
from studio.takes.models import BlockingRun

SCRIPT_KIND = "blocking.script"
RENDER_KIND = "blocking.render"
FEATURE = "blocking.script"
FPS = 24
WIDTH, HEIGHT = 960, 540
STATIC_MOVES = {"", "static", "locked off", "locked-off", "none", "still"}

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["script", "notes"],
    "properties": {
        "script": {"type": "string", "minLength": 1,
                   "description": "The complete Blender Python script."},
        "notes": {"type": "string", "description": "One or two lines on the staging choices made."},
    },
}

SYSTEM = f"""You write Blender Python scripts that block out one film shot for a director: grey stand-ins,
not finished art. The script runs headless with `blender -b --factory-startup --python script.py` in a
sandbox with no network and no files except an empty writable /out folder.

Rules:
- Import only bpy, mathutils, math and random. No other module, no file reading or writing except the
  render output, no exec/eval/open/__import__, no names starting with an underscore, no classes.
- Start by deleting every object in the factory scene.
- Units are metres, Z is up, the ground is the plane z = 0 (add a large grey plane).
- Each character is a capsule mannequin about 1.75 m tall (a cylinder with sphere head) named exactly as
  the character; give each a different flat colour. Props are boxes named for the prop.
- Add one camera named "Camera" with the lens (focal length in mm) given; set it as the scene camera.
  Place it to match the shot size and angle. Add a sun light and a soft fill.
- Render with scene.render.engine = "BLENDER_EEVEE_NEXT" at {WIDTH}x{HEIGHT}, {FPS} fps, 16 samples.
- A still: set scene.render.filepath = "/out/still.png" and call bpy.ops.render.render(write_still=True).
- An animatic: keyframe the camera move and the action over the shot's seconds at {FPS} fps (frame 1 to
  round(seconds * {FPS})), set scene.render.filepath = "/out/frames/" with PNG output and call
  bpy.ops.render.render(animation=True).

Answer with JSON: {{"script": "...", "notes": "..."}}."""


def render_kind(move: str | None) -> str:
    return "still" if (move or "").strip().lower() in STATIC_MOVES else "animatic"


def shot_plan(db: DB, shot: Any) -> dict[str, Any]:
    """The fields of the shot plan the brief uses, plus the characters named in its action."""
    from studio.preproduction.complexity import people_named
    from studio.preproduction.models import BreakdownElement, LibraryAsset, ProjectAsset
    from sqlalchemy import or_
    in_project = select(ProjectAsset.asset_id).where(ProjectAsset.project_id == shot.project_id)
    names = list(db.scalars(select(LibraryAsset.name).where(
        LibraryAsset.kind == "character", LibraryAsset.archived_at.is_(None),
        or_(LibraryAsset.project_id == shot.project_id, LibraryAsset.id.in_(in_project)))))
    location = None
    if shot.scene_element_id:
        scene = db.get(BreakdownElement, shot.scene_element_id)
        if scene is not None:
            d = scene.data
            location = d.get("location") or d.get("heading") or d.get("slug")
    return {"code": shot.code, "size": shot.size, "angle": shot.angle,
            "lens_mm": float(shot.lens_mm) if shot.lens_mm is not None else 35.0,
            "move": shot.move or "static", "seconds": float(shot.seconds or 3), "action": shot.action or "",
            "characters": people_named(f"{shot.action or ''}\n{shot.keyframe_prompt or ''}", names),
            "location": location, "screen_direction": shot.screen_direction}


def brief(plan: dict[str, Any], *, parent_script: str | None = None, note: str | None = None) -> list:
    """The task as prompt parts: the shot plan, the previous script and the director's note come from the
    project, so they are `Untrusted` blocks (agent-security 2.3)."""
    from studio.llm.untrusted import Untrusted
    kind = render_kind(plan.get("move"))
    parts: list = [f"Block out the shot in the plan below as {'an animatic' if kind == 'animatic' else 'a still'}.",
                   "", "Shot plan:", Untrusted(json.dumps(plan, indent=2, ensure_ascii=False), source="shot_plan")]
    if parent_script is not None:
        parts += ["", "The director's previous blocking script:",
                  Untrusted(f"```python\n{parent_script}\n```", source="previous_script"),
                  "", "Revise it for this note, changing nothing else:",
                  Untrusted(note or "(no note)", source="director_note")]
    return parts


def next_n(db: DB, shot_id: uuid.UUID) -> int:
    return int(db.scalar(select(func.coalesce(func.max(BlockingRun.n), 0))
                         .where(BlockingRun.shot_id == shot_id)) or 0) + 1


def request(db: DB, *, shot: Any, by: uuid.UUID | None, model: str, note: str | None = None,
            parent: BlockingRun | None = None) -> tuple[BlockingRun, Any]:
    """A new run drafted by the model (a revision when `parent` is given) and its `blocking.script` job."""
    run = BlockingRun(company_id=shot.company_id, project_id=shot.project_id, shot_id=shot.id,
                      n=next_n(db, shot.id), parent_run_id=parent.id if parent else None, note=note or "",
                      origin="model", state="drafting", render_kind=render_kind(shot.move), created_by=by)
    db.add(run)
    db.flush()
    job = queue.enqueue(db, shot.company_id, SCRIPT_KIND, {"run_id": str(run.id), "model": model},
                        project_id=shot.project_id, created_by=by, max_attempts=1)
    run.job_id = job.id
    return run, job


def edit(db: DB, *, source: BlockingRun, script: str, by: uuid.UUID | None, note: str | None = None) -> BlockingRun:
    """A hand-edited script is a new version (the source run and its render are kept). It is checked now
    and runs only when asked."""
    problems = allowlist.check(script)
    run = BlockingRun(company_id=source.company_id, project_id=source.project_id, shot_id=source.shot_id,
                      n=next_n(db, source.shot_id), parent_run_id=source.id, script=script,
                      note=note or "Edited by hand", origin="you",
                      state="refused" if problems else "scripted", render_kind=source.render_kind,
                      error=str(problems[0]) if problems else None,
                      problems=[dataclasses.asdict(p) for p in problems], created_by=by)
    db.add(run)
    db.flush()
    return run


def start_render(db: DB, run: BlockingRun, by: uuid.UUID | None) -> Any:
    problems = allowlist.check(run.script)
    if problems:
        run.state, run.error, run.problems = "refused", str(problems[0]), [dataclasses.asdict(p) for p in problems]
        return None
    run.state, run.error = "rendering", None
    job = queue.enqueue(db, run.company_id, RENDER_KIND, {"run_id": str(run.id)}, project_id=run.project_id,
                        created_by=by, max_attempts=1)
    run.job_id = job.id
    return job


# --- jobs -----------------------------------------------------------------------------------------

def _fail(ctx: JobContext, run_id: uuid.UUID, error: str, *, state: str = "failed", problems: list | None = None):
    with tenant_session(ctx.company_id) as db:
        run = db.get(BlockingRun, run_id)
        run.state, run.error, run.finished_at = state, error, dt.datetime.now(dt.UTC)
        if problems is not None:
            run.problems = problems
    queue.fail(_last_attempt(ctx), error)
    raise Cancelled()


def _last_attempt(ctx: JobContext):
    return dataclasses.replace(ctx.job, max_attempts=ctx.job.attempt)


@handler(SCRIPT_KIND, pool="llm", max_attempts=1)
def script_job(ctx: JobContext) -> dict:
    from studio.preproduction.models import Shot
    run_id = uuid.UUID(ctx.input["run_id"])
    with tenant_session(ctx.company_id) as db:
        run = db.get(BlockingRun, run_id)
        shot = db.get(Shot, run.shot_id)
        parent = db.get(BlockingRun, run.parent_run_id) if run.parent_run_id else None
        prompt = brief(shot_plan(db, shot), parent_script=parent.script if parent else None,
                       note=run.note if parent else None)
    ctx.progress("Writing the blocking script" if parent is None else f"Revising blocking v{parent.n}")
    result = ctx.llm(FEATURE, SYSTEM, prompt, ctx.input["model"], schema=SCHEMA)
    ctx.check()
    data = result.data if isinstance(result.data, dict) else {}
    script = str(data.get("script") or "")
    problems = allowlist.check(script)
    with tenant_session(ctx.company_id) as db:
        run = db.get(BlockingRun, run_id)
        run.script, run.notes = script, str(data.get("notes") or "")
        if problems:
            run.state, run.error = "refused", f"Refused before running: {problems[0]}"
            run.problems = [dataclasses.asdict(p) for p in problems]
            run.finished_at = dt.datetime.now(dt.UTC)
            return {"run_id": str(run_id), "state": "refused", "error": run.error}
        run.state = "scripted"
        start_render(db, run, ctx.job.created_by)
    return {"run_id": str(run_id), "state": "scripted"}


@handler(RENDER_KIND, pool="render", max_attempts=1)
def render_job(ctx: JobContext) -> dict:
    from studio.generation.models import ShotReference
    from studio.media.store import get_store
    run_id = uuid.UUID(ctx.input["run_id"])
    with tenant_session(ctx.company_id) as db:
        run = db.get(BlockingRun, run_id)
        script, kind, n, project_id, shot_id = run.script, run.render_kind, run.n, run.project_id, run.shot_id
    problems = allowlist.check(script)          # the script may have been edited since it was queued
    if problems:
        _fail(ctx, run_id, f"Refused before running: {problems[0]}", state="refused",
              problems=[dataclasses.asdict(p) for p in problems])
    ctx.progress("Rendering the blocking in the sandbox")
    try:
        res = sandbox.get_sandbox().run(script, render_kind=kind, fps=FPS)
    except sandbox.SandboxUnavailable as e:
        _fail(ctx, run_id, str(e))
    if res.state == "timed_out":
        _fail(ctx, run_id, "timed out")
    if res.state != "ok" or not res.outputs:
        _fail(ctx, run_id, res.error or "the sandbox rendered nothing")
    store = get_store()
    keys: list[str] = []
    try:
        with tenant_session(ctx.company_id) as db:
            ids = []
            for out in res.outputs:
                asset_id = uuid.uuid4()
                key = f"{ctx.company_id}/{project_id}/{asset_id}"
                store.put(key, out.data, out.content_type)
                keys.append(key)
                db.add(Asset(id=asset_id, company_id=ctx.company_id, project_id=project_id, key=key,
                             filename=f"blocking-v{n}-{out.name}"[:255], content_type=out.content_type,
                             size=len(out.data), sha256=hashlib.sha256(out.data).hexdigest(),
                             created_by=ctx.job.created_by))
                ids.append((asset_id, out.content_type))
            db.flush()
            # the reference is a picture: the still (an animatic's middle frame) goes into References
            still = next((i for i, ct in ids if ct.startswith("image/")), ids[0][0])
            ref = ShotReference(company_id=ctx.company_id, shot_id=shot_id, source_kind="upload", media_id=still,
                                role="composition", note=f"Blocking v{n}", origin="you",
                                created_by=ctx.job.created_by)
            db.add(ref)
            db.flush()
            run = db.get(BlockingRun, run_id)
            run.output_media_ids = [i for i, _ in ids]
            run.reference_id = ref.id
            run.state, run.finished_at = "rendered", dt.datetime.now(dt.UTC)
            run.limits = {"wall_s": round(float(res.wall_s), 3)}
    except Exception:
        for k in keys:
            store.delete(k)
        raise
    return {"run_id": str(run_id), "state": "rendered", "reference_id": str(ref.id)}
