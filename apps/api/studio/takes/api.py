# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wires the takes, edits and sound routes of takes-and-edits (session te2's part) into the app, and
registers takes as review subjects. Salvage and blocking are wired by `studio.takes.setup`."""
from fastapi import FastAPI


def init(app: FastAPI) -> None:
    from studio.takes import perms  # noqa: F401 - permissions and item types
    from studio.takes import subjects
    from studio.takes.edit_routes import router as edit_router
    from studio.takes.sound_routes import router as sound_router
    from studio.takes.video_routes import router as video_router
    subjects.register()
    for r in (video_router, edit_router, sound_router):
        app.include_router(r, prefix="/api")
