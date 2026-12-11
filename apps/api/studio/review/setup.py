# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wires review-and-approval into the app: permissions, the keyframe subject, and routes."""
from __future__ import annotations

from fastapi import FastAPI


def init(app: FastAPI) -> None:
    from studio.review import perms, subjects  # noqa: F401 - registers the permissions
    from studio.review import check_jobs  # noqa: F401  job handlers and the output_completed subscriber
    from studio.review.checks import router as checks_router
    from studio.review.clients import link_router
    from studio.review.clients import router as clients_router
    from studio.review.comments import router as comments_router
    from studio.review.routes import router

    subjects.registered()  # the built-in keyframe kind
    for r in (router, comments_router, clients_router, link_router, checks_router):
        app.include_router(r, prefix="/api")
