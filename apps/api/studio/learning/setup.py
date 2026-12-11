# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wire learning-loop into the app: permissions, routers, and the pack loader at start."""
from __future__ import annotations

from fastapi import FastAPI


def init(app: FastAPI) -> None:
    from studio.learning import packs_loader, perms  # noqa: F401  (perms registers the permissions)
    from studio.learning.pack_routes import router as packs_router
    from studio.learning.prompt_routes import router as prompts_router
    from studio.learning.eval_routes import router as evals_router
    from studio.learning.feedback_routes import router as feedback_router
    from studio.learning.model_pick_routes import router as picks_router
    from studio.learning.trace_routes import router as traces_router
    # After generation's setup: the loader is the writer of preset_entries, so its rebuild is the one kept.
    packs_loader.load()
    from studio.learning import clusters, links
    links.install()  # human and judge spans, flags on the producing span (3.2)
    clusters.install()  # flags join their (reason, prompt) cluster (5.1)
    from studio.learning import evals
    evals.install()  # automatic checks use the company's live rubric version (6.1)
    for router in (packs_router, prompts_router, traces_router, feedback_router, evals_router, picks_router):
        app.include_router(router, prefix="/api")
