# SPDX-License-Identifier: AGPL-3.0-or-later
"""The FastAPI application. Every route lives under /api (the web app proxies /api/* here)."""
from __future__ import annotations

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from studio import __version__
from studio.auth.csrf import BodyLimitMiddleware, CSRFMiddleware
from studio.auth.routes import router as auth_router
from studio.config import get_settings
from studio.deps import Forbidden
from studio.schemas import Health
from studio.jobs.routes import router as jobs_router
from studio.media.routes import router as media_router
from studio.people.invitations_routes import router as invitations_router
from studio.people.routes import router as people_router
from studio.readaloud.routes import router as readaloud_router
from studio.writing.critique import router as critique_router
from studio.writing.script import router as script_router
from studio.tenancy.routes import router as tenancy_router
from studio.projects.routes import router as projects_router
from studio.usage.routes import router as usage_router

health_router = APIRouter(tags=["system"])


@health_router.get("/health", response_model=Health)
def health():
    """Liveness: the process answers. It stays ok while the database or object store is down, so an
    orchestrator does not restart a healthy process for someone else's outage; GET /api/ready reports
    whether this API can serve (database, object store, schema)."""
    from studio.learning import packs_loader
    loaded = packs_loader.last()
    return {"status": "ok", "checks": {"process": "ok"}, "packs": loaded.health() if loaded else {}}


def create_app() -> FastAPI:
    settings = get_settings()
    from studio.projects import catalog
    catalog.builtin_templates()  # a bad built-in template stops start-up (TemplateError)
    from studio.writing import packs
    packs.check()  # a missing story pack file stops start-up (PackError names it)
    if settings.env == "prod":
        from studio.ops import schema
        schema.guard()  # refuses to start when the database is behind this release (run the migrations)
    app = FastAPI(title="Studio API", version=__version__, openapi_url="/api/openapi.json",
                  docs_url="/api/docs", redoc_url=None)
    from studio import telemetry
    telemetry.setup(app, configure_logs=settings.env != "test")  # exports only what the operator configures
    app.add_middleware(CSRFMiddleware, allowed_origins=settings.app_origin.split(","))
    app.add_middleware(BodyLimitMiddleware, limit=settings.max_upload_bytes + (1 << 20))
    @app.exception_handler(Forbidden)
    def forbidden(request: Request, exc: Forbidden) -> JSONResponse:
        return JSONResponse({"detail": exc.detail, "error": "forbidden", "permission": exc.permission},
                            status_code=exc.status_code)

    from studio.projects import e2e_fakes, errors
    e2e_fakes.install()  # STUDIO_E2E_FAKES=1 only; refused in prod
    app.add_exception_handler(errors.ApiError, errors.handle)
    from studio.projects import board  # tasks, My tasks, notifications, budgets, desk and home
    for router in board.routers():
        app.include_router(router, prefix="/api")

    from studio.ops.routes import router as ready_router  # GET /api/ready (open-source-release 6.1)
    for router in (health_router, ready_router, auth_router, tenancy_router, media_router, jobs_router, projects_router, people_router,
                   readaloud_router,
                   invitations_router, usage_router, critique_router, script_router):
        app.include_router(router, prefix="/api")
    from studio.writing.routes import router as writing_router  # premise, ideas, facts, versions
    app.include_router(writing_router, prefix="/api")
    from studio.preproduction.routes import routers as preproduction_routers  # breakdown, shots, music, refs
    for router in preproduction_routers():
        app.include_router(router, prefix="/api")
    from studio.generation import setup as generation_setup
    generation_setup.init(app)  # providers, model catalogue, generation routes
    from studio.takes import setup as takes_setup
    takes_setup.init(app)  # salvage, blocking (takes-and-edits)
    from studio.takes import api as takes_api
    takes_api.init(app)  # takes, selects, batch and region edits, sound (takes-and-edits)
    from studio.review import setup as review_setup
    review_setup.init(app)  # verdicts, gates, compare, comments, client review, checks
    from studio.learning import setup as learning_setup
    learning_setup.init(app)  # craft index, prompt library, traces
    from studio.evals import setup as evals_setup
    evals_setup.init(app)  # online evals, monitors, judges, labelling, arena (evals-and-arena)
    from studio.edit import setup as edit_setup
    edit_setup.init(app)  # timeline, renders, assembly, upscale and delivery (edit-and-delivery)
    from studio.copilot import setup as copilot_setup
    copilot_setup.init(app)  # API tokens, agent tools, copilot, MCP at /api/mcp (copilot-and-mcp)
    from studio.workflows import setup as workflows_setup
    workflows_setup.init(app)  # workflow templates and runs (workflows)
    from studio.agent import setup as agent_setup
    agent_setup.init(app)  # agents & security; last: wraps the error handlers above to redact secrets
    return app


app = create_app()
