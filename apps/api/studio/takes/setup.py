# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wires takes-and-edits into the app: permissions, item types and routes."""
from fastapi import FastAPI


def init(app: FastAPI) -> None:
    from studio.takes import perms  # noqa: F401 - registers permissions and item types
    from studio.takes.routes import router
    app.include_router(router, prefix="/api")
