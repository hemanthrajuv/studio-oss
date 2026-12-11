# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wiring for workflows: permissions and routes (the job kinds load through studio.jobs.registry)."""
from __future__ import annotations


def init(app) -> None:
    from studio.workflows import perms  # noqa: F401 - registers the permissions
    from studio.workflows import routes
    for router in routes.routers():
        app.include_router(router, prefix="/api")
