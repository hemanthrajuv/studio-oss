# SPDX-License-Identifier: AGPL-3.0-or-later
"""Installed provider plugins, for workspace owners: what loaded, with its version and licences, and what
was skipped and why (open-source-release 7.2). Plugins are installed by the operator into the API and
worker images; this page only reports them.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from studio_plugin_sdk import SDK_VERSION

from studio.deps import Auth, require
from studio.generation.providers import registry

router = APIRouter(tags=["plugins"])
Owner = Annotated[Auth, Depends(require("workspace.manage", project_param=None))]

BUILTIN_LICENCE = "AGPL-3.0-or-later (part of Studio)"


class PluginOut(BaseModel):
    id: str
    name: str
    label: str
    builtin: bool
    origin: str
    version: str | None
    loaded: bool
    reason: str | None  # why it was skipped
    licence: str | None
    capabilities: list[str]
    sdk: str | None  # the SDK range the plugin declares
    model_licences: dict[str, str]
    models: list[str]


class PluginsOut(BaseModel):
    sdk_version: str
    plugins: list[PluginOut]


@router.get("/admin/plugins", response_model=PluginsOut, operation_id="list_installed_plugins")
def list_installed_plugins(auth: Owner) -> PluginsOut:
    """Every provider found at start-up: built-ins and installed plugins, loaded or skipped with the reason."""
    out = []
    for e in sorted(registry.entries().values(), key=lambda e: (not e.builtin, e.id)):
        m = e.manifest
        models = e.models()
        out.append(PluginOut(
            id=e.id, name=m.name if m else e.id, label=e.label, builtin=e.builtin, origin=e.origin,
            version=(m.version if m else e.version), loaded=e.loaded, reason=e.error,
            licence=BUILTIN_LICENCE if e.builtin else (m.licence if m else None),
            capabilities=list(m.capabilities) if m else sorted({x.kind for x in models}),
            sdk=m.sdk if m else None, model_licences=dict(m.model_licences) if m else {},
            models=[x.model_id for x in models]))
    return PluginsOut(sdk_version=SDK_VERSION, plugins=out)
