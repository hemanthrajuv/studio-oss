# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wires edit-and-delivery into the app: permissions, item types, event triggers and the timeline, render
and delivery routes."""
from fastapi import FastAPI


def init(app: FastAPI) -> None:
    from studio.edit import perms  # noqa: F401 - permissions and item types
    from studio.edit import render
    from studio.edit.assembly import router as assembly_router
    from studio.edit.render_routes import router as render_router
    from studio.edit.routes import router
    from studio.delivery import otio_export  # noqa: F401 - the edit.otio job handler
    from studio.delivery.routes import register_render_subject
    from studio.delivery.routes import router as delivery_router
    render.register_triggers()
    register_render_subject()
    from studio.edit.media_routes import router as media_router
    from studio.edit.upscale import router as upscale_router
    for r in (router, render_router, assembly_router, delivery_router, upscale_router, media_router):
        app.include_router(r, prefix="/api")
