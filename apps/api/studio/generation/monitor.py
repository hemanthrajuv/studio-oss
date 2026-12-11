# SPDX-License-Identifier: AGPL-3.0-or-later
"""Job monitor: a project's jobs with what they are for, their quote and cost, the real error, and
retry/cancel rules.

Retry of a generation run builds a new quote from the stored request (purpose and target as before, linked
by `retry_of` to the failed run): free runs start at once, paid runs wait for a yes. Other jobs are queued
again with the same input. Cancel and retry are for the person who started the job (when their role may
still start work) or for whoever holds `jobs.manage` (owner, producer).
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session as DB

from studio.db.models import Job
from studio.generation import perms, quotes
from studio.generation.providers.contract import GenRequest
from studio.jobs import queue
from studio.projects.errors import ApiError

STATES = ("queued", "running", "succeeded", "failed", "cancelled")
GEN_KIND = "gen.run"
TARGET_KEYS = ("shot_id", "asset_id", "card_id", "element_id", "lock_id", "keyframe_id", "track_id")

_LIST_SQL = """
select j.id, j.kind, j.state, j.error, j.attempts, j.max_attempts, j.input, j.created_by, u.name as created_by_name,
       j.created_at, j.started_at, j.finished_at, j.result,
       (select e.payload from job_events e where e.job_id = j.id and e.kind = 'progress' order by e.id desc limit 1)
           as progress,
       r.id as run_id, r.quote_id, r.cost_usd, r.charged, r.output_media_ids, r.retry_of, r.model_id, r.provider_id,
       r.error as run_error
from jobs j
left join users u on u.id = j.created_by
left join lateral (select * from generation_runs g where g.job_id = j.id order by g.started_at desc limit 1) r
       on true
where j.project_id = :pid {where}
order by j.created_at desc, j.id desc
limit :limit
"""


def may_manage(auth, job_created_by) -> bool:
    from studio.people.permissions import allows
    role = auth.project_role or auth.role
    if allows(role, "jobs.manage"):
        return True
    return job_created_by is not None and job_created_by == auth.user_id and allows(role, perms.GENERATION_RUN)


def _target(db: DB, kind: str, inp: dict[str, Any]) -> dict[str, Any]:
    t = dict(inp.get("target") or {}) if kind == GEN_KIND else {k: inp[k] for k in TARGET_KEYS if inp.get(k)}
    if t.get("keyframe_id"):
        row = db.execute(text("select k.shot_id, k.lock_test_id, k.tier, k.n, s.code from keyframes k "
                              "left join shots s on s.id = k.shot_id where k.id = :i"),
                         {"i": t["keyframe_id"]}).first()
        if row is not None:
            t.update({"kind": t.get("kind") or "keyframe", "shot_id": str(row[0]) if row[0] else None,
                      "lock_test_id": str(row[1]) if row[1] else None, "tier": row[2], "n": row[3],
                      "shot_code": row[4]})
    elif t.get("shot_id"):
        code = db.scalar(text("select code from shots where id = :i"), {"i": t["shot_id"]})
        t["shot_code"] = code
    return t


def rows(db: DB, auth, project_id: uuid.UUID, *, state: str | None = None, kind: str | None = None,
         limit: int = 100) -> list[dict[str, Any]]:
    where, params = "", {"pid": project_id, "limit": limit}
    if state:
        where += " and j.state = :state"
        params["state"] = state
    if kind:
        where += " and j.kind = :kind"
        params["kind"] = kind
    out = []
    for r in db.execute(text(_LIST_SQL.format(where=where)), params).mappings():
        manage = may_manage(auth, r["created_by"])
        inp = r["input"] or {}
        out.append({
            "id": r["id"], "kind": r["kind"], "state": r["state"],
            "error": r["error"] if r["error"] is not None else r["run_error"],  # verbatim, never reworded
            "attempts": r["attempts"], "max_attempts": r["max_attempts"],
            "created_by": {"id": r["created_by"], "name": r["created_by_name"]} if r["created_by"] else None,
            "created_at": r["created_at"], "started_at": r["started_at"], "finished_at": r["finished_at"],
            "progress": r["progress"], "target": _target(db, r["kind"], inp),
            "quote_id": r["quote_id"] or (uuid.UUID(inp["quote_id"]) if inp.get("quote_id") else None),
            "run_id": r["run_id"], "cost_usd": float(r["cost_usd"]) if r["cost_usd"] is not None else None,
            "charged": r["charged"], "outputs": [str(m) for m in (r["output_media_ids"] or [])],
            "retry_of": r["retry_of"] or (uuid.UUID(inp["retry_of"]) if inp.get("retry_of") else None),
            "model_id": r["model_id"] or (inp.get("request") or {}).get("model_id"),
            "can_cancel": manage and r["state"] in ("queued", "running"),
            "can_retry": manage and r["state"] in ("failed", "cancelled"),
        })
    return out


def _refuse_manage() -> ApiError:
    return ApiError(403, "forbidden", "Only the person who started this job, or an owner or producer, may do that.",
                    permission="jobs.manage")


def cancel(db: DB, auth, job: Job) -> Job:
    if not may_manage(auth, job.created_by):
        raise _refuse_manage()
    if not queue.cancel(db, job):
        raise ApiError(409, f"job_{job.state}", f"This job has already {job.state}.")
    return job


def retry(db: DB, auth, job: Job, *, via: str = "app") -> dict[str, Any]:
    """{"job": new job} for a plain job, {"quote": quote} for a generation run (accepted at once when free)."""
    if not may_manage(auth, job.created_by):
        raise _refuse_manage()
    if job.state not in ("failed", "cancelled"):
        raise ApiError(409, "not_retryable", f"Only a failed or cancelled job can be retried; this one is {job.state}.")
    if job.kind != GEN_KIND:
        new = queue.enqueue(db, job.company_id, job.kind, dict(job.input or {}), project_id=job.project_id,
                            created_by=auth.user_id)
        return {"job": new}
    from studio.generation.models import GenerationRun, Quote
    inp = job.input or {}
    old_q = db.get(Quote, uuid.UUID(inp["quote_id"])) if inp.get("quote_id") else None
    run_id = db.execute(text("select id from generation_runs where job_id = :j order by started_at desc limit 1"),
                        {"j": job.id}).scalar()
    run = db.get(GenerationRun, run_id) if run_id else None
    spec = quotes.RunSpec(GenRequest(**inp["request"]), dict(inp.get("target") or {}), label="retry")
    try:
        q = quotes.create(db, auth, job.project_id, purpose=old_q.purpose if old_q else "retry", runs=[spec],
                          context={"retry_of_job": str(job.id), **({"retry_of_quote": str(old_q.id)} if old_q else {})},
                          retry_of=run.id if run else None, via=via)
    except quotes.QuoteError as e:
        raise ApiError(409, e.error, e.detail) from None
    return {"quote": q}
