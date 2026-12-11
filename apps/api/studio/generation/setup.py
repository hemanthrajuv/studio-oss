# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wires generation into the app: permissions, routes and the model catalogue rebuild at start-up."""
from __future__ import annotations

from fastapi import FastAPI


def init(app: FastAPI) -> None:
    from studio.generation import catalog, perms  # noqa: F401 - registers the permissions
    from studio.generation.comfy_routes import router as comfy_router
    from studio.generation.keyframe_routes import router as keyframe_router
    from studio.generation.monitor_routes import router as monitor_router
    from studio.generation.plugin_routes import router as plugin_router
    from studio.generation.preset_routes import router as preset_router
    from studio.generation.provider_routes import router as provider_router
    from studio.generation.quote_routes import router as quote_router
    from studio.generation.settings_routes import router as settings_router
    from studio.generation.shot_ref_routes import router as shot_ref_router
    from studio.generation.providers import credentials, registry

    credentials.install_log_redaction()
    registry.entries()  # load providers once; a broken plugin is kept with its error, never fatal
    catalog.sync()
    # preset_entries (and the /presets warnings) are written by learning-loop's pack loader at start-up
    for router in (provider_router, comfy_router, preset_router, settings_router, quote_router, shot_ref_router,
                   keyframe_router, monitor_router, plugin_router):
        app.include_router(router, prefix="/api")
