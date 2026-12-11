# SPDX-License-Identifier: AGPL-3.0-or-later
"""`preproduction.breakdown`: draft (or re-run) the breakdown of the approved script.

The prompt is rendered when the job runs, snapshotted, sent through the gateway with the breakdown
schema, and the answer is merged onto the project's elements and written as the next version.
"""
from __future__ import annotations

import types

from studio.db import tenant_session
from studio.db.models import Project
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.preproduction import briefs
from studio.preproduction.breakdown import service
from studio.projects import activity
from studio.writing import docs, snapshots
from studio.writing.models import WorkVersion


@handler(service.JOB, pool="llm", max_attempts=1)
def breakdown(ctx: JobContext) -> dict:
    model = ctx.input["model"]
    with tenant_session(ctx.company_id) as db:
        project = db.get(Project, ctx.project_id)
        script = service.require_script(db, project.id)
        p, latest, _ = service.prompt(db, project, script)
        notes = [n.id for n in docs.open_notes(db, latest.id)] if latest is not None else []
        snap = snapshots.store(db, ctx.company_id, p.system, p.task)
        script_id = script.id
    ctx.progress("Breaking down the script" if latest is None else f"Re-running from breakdown v{latest.n}")
    result = ctx.llm(service.JOB, p.system, p.task, model, schema=briefs.schema())
    ctx.check()
    data = result.data if isinstance(result.data, dict) else {}
    with tenant_session(ctx.company_id) as db:
        project = db.get(Project, ctx.project_id)
        script = db.get(WorkVersion, script_id)  # the version the prompt was drawn from
        lineage = {"snapshot_id": str(snap), "briefs": p.briefs, "job_id": str(ctx.id),
                   "model": result.model or model, "notes": [str(i) for i in notes],
                   "from_version_id": str(latest.id) if latest is not None else None}
        v = service.record_run(db, project, script, data, lineage=lineage, notes_done=notes)
        who = types.SimpleNamespace(user_id=ctx.job.created_by, via="system")
        activity.record(db, who, project.id, "created", service.VERSION_ITEM, v.id,
                        f"The model wrote breakdown v{v.n}", {"n": v.n, "job_id": str(ctx.id)})
        return {"version_id": str(v.id), "n": v.n}
