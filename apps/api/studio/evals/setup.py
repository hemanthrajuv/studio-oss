# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wire evals-and-arena into the app: permissions, job handlers, hooks into learning-loop and generation, and
the routers. Called from main after learning-loop's setup."""
from __future__ import annotations

from fastapi import FastAPI

ROUTERS: list = []


def init(app: FastAPI) -> None:
    from studio.evals import perms  # noqa: F401  (registers the permissions)
    from studio.evals import feeds, judges, labels, monitors, online, textruns  # noqa: F401  (job handlers, quote and target hooks)
    from studio.arena import service as arena_service  # noqa: F401  (arena job handlers)
    from studio.arena.routes import router as arena_router
    from studio.evals.judge_routes import router as judge_router
    from studio.evals.routes import router as evals_router
    for router in (evals_router, judge_router, arena_router, *ROUTERS):
        app.include_router(router, prefix="/api")
