# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writing jobs: `writing.premise` (a premise draft or revision) and `writing.loglines` (brainstorm).

The prompt is rendered when the job runs (facts and brief as they are then), snapshotted, sent through
the gateway, and the answer is written back as a new version (or ideas) with its lineage. The ceiling
was checked when the job was queued; the gateway records the actual cost against the starter.
"""
from __future__ import annotations

import types
import uuid

from studio.db import tenant_session
from studio.db.models import Project
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.projects import activity
from studio.writing import docs, facts, ideas, prompts, snapshots
from studio.writing.models import WorkVersion

PREMISE = "writing.premise"
LOGLINES = "writing.loglines"
LOGLINES_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["loglines"],
                   "properties": {"loglines": {"type": "array", "items": {"type": "string"}}}}


def _starter(ctx: JobContext):
    """Activity principal for a job: its starter, via the system."""
    return types.SimpleNamespace(user_id=ctx.job.created_by, via="system")


@handler(PREMISE, pool="llm", max_attempts=1)
def premise(ctx: JobContext) -> dict:
    from studio.writing import service
    model = ctx.input["model"]
    with tenant_session(ctx.company_id) as db:
        project = db.get(Project, ctx.project_id)
        it = docs.item(db, project.id, "premise")
        from_v = db.get(WorkVersion, uuid.UUID(ctx.input["from_version_id"])) if ctx.input.get("from_version_id") else None
        p, lineage = service.premise_prompt(db, project, from_v)
        snap = snapshots.store(db, ctx.company_id, p.system, p.task)
        brief = service.settings_of(db, project.id).brief
    ctx.progress("Writing the premise" if from_v is None else f"Revising premise v{from_v.n}")
    result = ctx.llm(PREMISE, p.system, p.task, model, stream=True)
    ctx.check()
    body, proposed = prompts.split_facts(result.text)
    with tenant_session(ctx.company_id) as db:
        it = docs.item(db, ctx.project_id, "premise")
        lineage.update(snapshot_id=str(snap), briefs=p.briefs, job_id=str(ctx.id))
        note_ids = [uuid.UUID(n["id"]) for n in lineage.get("notes", [])]
        v = docs.add_version(db, it, body, role="revision" if from_v is not None else "draft", by_model=True,
                             data={"model": result.model or model, "brief": brief}, lineage=lineage,
                             notes_done=note_ids)
        made = facts.propose(db, ctx.company_id, ctx.project_id, prompts.proposed_facts(proposed),
                             origin_type="version", origin_id=v.id, by=None)
        summary = f"The model wrote premise v{v.n}" + (f" from v{from_v.n}" if from_v is not None else "")
        activity.record(db, _starter(ctx), ctx.project_id, "created", "premise_version", v.id, summary,
                        {"n": v.n, "job_id": str(ctx.id), "notes_done": [str(i) for i in note_ids],
                         "facts_proposed": [str(f.id) for f in made]})
        return {"version_id": str(v.id), "n": v.n, "facts_proposed": len(made)}


@handler(LOGLINES, pool="llm", max_attempts=1)
def loglines(ctx: JobContext) -> dict:
    from studio.writing import service
    model, count = ctx.input["model"], int(ctx.input.get("count", 5))
    with tenant_session(ctx.company_id) as db:
        p = service.loglines_prompt(db, db.get(Project, ctx.project_id), count)
        snapshots.store(db, ctx.company_id, p.system, p.task)
    ctx.progress(f"Writing {count} loglines")
    result = ctx.llm(LOGLINES, p.system, p.task, model, schema=LOGLINES_SCHEMA)
    ctx.check()
    lines = [x.strip() for x in (result.data or {}).get("loglines", []) if isinstance(x, str) and x.strip()]
    with tenant_session(ctx.company_id) as db:
        made = [ideas.add(db, ctx.company_id, ctx.project_id, t[:ideas.MAX_LEN], by=ctx.job.created_by,
                          by_model=True, model=result.model or model) for t in lines[:count]]
        if made:
            activity.record(db, _starter(ctx), ctx.project_id, "created", "idea", made[0].id,
                            f"The model suggested {len(made)} loglines", {"ids": [str(i.id) for i in made]})
        return {"idea_ids": [str(i.id) for i in made]}
