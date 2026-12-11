# SPDX-License-Identifier: AGPL-3.0-or-later
"""`references.research`: web research for one character, location or prop.

The model (with web tools limited to the research site list) proposes 6–8 pictures and up to 5 facts.
Every picture is downloaded with safe fetch, and only from a listed site; anything refused is recorded
on the run with its reason. Pictures become proposed references linked to the asset; facts become
proposed story facts of kind `true` with their source. Nothing the model or a web page says is acted
on beyond that: links are data, never instructions.
"""
from __future__ import annotations

import inspect
import logging
import types
import uuid

from studio.db import tenant_session
from studio.db.models import Project
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.llm import gateway
from studio.llm import untrusted
from studio.net import egress
from studio.net.safe_fetch import PUBLIC_MESSAGES, FetchRefused, audit_refusal
from studio.preproduction.models import LibraryAsset
from studio.projects import activity
from studio.references import briefs, config, service
from studio.references.models import ResearchRun
from studio.writing import facts as story_facts
from studio.writing import snapshots

log = logging.getLogger(__name__)


def web_options(domains: tuple[str, ...]) -> dict:
    """Model-side web tools limited to `domains` (agent-security 4.2: the gateway grants them only to agents
    whose policy has model web tools, and only for these sites)."""
    params = inspect.signature(gateway.complete).parameters
    if "web" in params:
        return {"web": True, "allowed_domains": list(domains)} if "allowed_domains" in params else {}
    return {}


def _starter(ctx: JobContext):
    return types.SimpleNamespace(user_id=ctx.job.created_by, via="system")


@handler(service.JOB, pool="llm", max_attempts=1)
def research(ctx: JobContext) -> dict:
    from studio.writing import quote
    run_id = uuid.UUID(ctx.input["run_id"])
    domains = egress.research_domains(ctx.company_id)  # instance list plus the workspace's (agent-security 4.2)
    with tenant_session(ctx.company_id) as db:
        run = db.get(ResearchRun, run_id)
        run.state = "running"
        project = db.get(Project, run.project_id)
        asset = db.get(LibraryAsset, run.asset_id)
        title = service.asset_title(asset)
        p = service.research_prompt(db, project, asset, run.steer)
        snap = snapshots.store(db, ctx.company_id, p.system, p.task)
        kind = asset.kind
        project_id = project.id
    ctx.progress(f"Researching {title}")
    try:
        result = ctx.llm(service.JOB, p.system, p.task, quote.writing_model(), schema=briefs.schema(),
                         **web_options(domains))
    except Exception as e:
        with tenant_session(ctx.company_id) as db:
            service.finish(db, db.get(ResearchRun, run_id), "failed", error=str(e)[:500])
        raise
    data = result.data if isinstance(result.data, dict) else {}
    pictures = list(data.get("pictures") or [])[:service.MAX_PICTURES]
    found = list(data.get("facts") or [])[:service.MAX_FACTS]

    refused: list[dict] = []
    fetched = []
    # agent-security 4.1/4.3: the model proposed these URLs, so each is checked for carried-out content
    # (the call's untrusted text or a secret) before anything is fetched, and every refusal is audited.
    given = untrusted.untrusted_texts(p.task) or [p.task if isinstance(p.task, str) else ""]
    who = {"company_id": ctx.company_id, "agent": service.JOB, "via": "job", "job_id": ctx.job.id,
           "project_id": project_id}
    for pic in pictures:
        ctx.check()
        url = str(pic.get("image_url") or "")
        if service.web_url(url) is None:
            refused.append({"url": url[:300], "reason": "scheme", "message": PUBLIC_MESSAGES["scheme"]})
            audit_refusal(FetchRefused("scheme", "not an http or https link", url[:300]), **who)
            continue
        why = egress.exfiltration(url, given)
        if why:
            e = FetchRefused("possible_exfiltration", why, url)
            refused.append({"url": url[:300], "reason": e.reason, "message": e.public})
            audit_refusal(e, **who)
            continue
        if not config.allowed(url, domains):
            refused.append({"url": url, "reason": "not_listed", "message": PUBLIC_MESSAGES["not_listed"]})
            audit_refusal(FetchRefused("not_listed", "not on the research site list", url), **who)
            continue
        try:
            res = service.fetch(url, allowed_url=lambda u: config.allowed(u, domains))
        except FetchRefused as e:
            log.info("research picture refused (%s): %s", e.reason, e)
            refused.append({"url": url, "reason": e.reason, "message": e.public})
            audit_refusal(e, **who)
            continue
        fetched.append((pic, res))

    with tenant_session(ctx.company_id) as db:
        run = db.get(ResearchRun, run_id)
        project = db.get(Project, run.project_id)
        made = []
        for pic, res in fetched:
            m = service.save_image(db, project, res.content, res.content_type,
                                   service.filename_of(res.url, res.content_type), ctx.job.created_by)
            made.append(service.add_reference(
                db, project, media_id=m.id, origin="research", status_="proposed", by=ctx.job.created_by,
                asset_id=run.asset_id, title=str(pic.get("title") or ""), take=str(pic.get("take") or ""),
                source_page_url=pic.get("page_url"), image_url=pic.get("image_url"), run_id=run.id))
        new_facts = []
        for f in found:
            text_ = " ".join(str(f.get("fact") or "").split())[:1000]
            if not text_:
                continue
            fact, created = story_facts.add(db, project.company_id, project.id, text_, "true",
                                            where=f"{kind}: {title}", source=service.web_url(f.get("source_url")),
                                            status="proposed", origin_type="research", origin_id=run.id,
                                            by=ctx.job.created_by)
            if created:
                new_facts.append(fact)
        service.finish(db, run, "done", proposed=len(made), refused=refused)
        activity.record(db, _starter(ctx), project.id, "researched", "library_asset", run.asset_id,
                        f"Research proposed {len(made)} picture{'s' if len(made) != 1 else ''} and "
                        f"{len(new_facts)} fact{'s' if len(new_facts) != 1 else ''} for {title}",
                        {"run_id": str(run.id), "references": [str(r.id) for r in made],
                         "facts": [str(f.id) for f in new_facts], "refused": len(refused),
                         "snapshot_id": str(snap), "job_id": str(ctx.id)})
        return {"run_id": str(run.id), "proposed": len(made), "facts": len(new_facts), "refused": refused}
