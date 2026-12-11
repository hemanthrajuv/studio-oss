# SPDX-License-Identifier: AGPL-3.0-or-later
"""Provider discovery: built-in providers plus any package registering the `studio.providers` entry point.

    [project.entry-points."studio.providers"]
    acme = "acme_studio:AcmeProvider"      # a class (instantiated with no arguments) or an instance

Loading happens once per process. A provider that fails to import or construct is kept with its error
and listed as unavailable; the app always starts. A plugin (not a built-in) must also carry a valid
`manifest` (studio_plugin_sdk.PluginManifest) that names its licence and an SDK range containing the SDK
this app ships; otherwise it is skipped with the reason (GET /api/admin/plugins shows it).
Plugins run inside the API and worker, so only the
operator installs them (there is no upload path).
"""
from __future__ import annotations

import dataclasses
import importlib
import importlib.metadata as md
import logging
import os
import threading
import traceback
from typing import Any

from studio.config import get_settings
from studio_plugin_sdk import SDK_VERSION, ManifestProblem, PluginManifest
from studio_plugin_sdk import manifest as sdk_manifest

from studio.generation.providers.contract import ModelSpec, Provider

log = logging.getLogger("studio.providers")

ENTRY_POINT_GROUP = "studio.providers"
BUILTINS = {
    "mock": "studio.generation.providers.mock:MockProvider",
    "comfyui": "studio.generation.providers.comfyui:ComfyUIProvider",
    "fal": "studio.generation.providers.fal:FalProvider",
}


@dataclasses.dataclass
class ProviderEntry:
    id: str
    origin: str  # "builtin" or the distribution name that registered it
    version: str | None
    target: str  # "module:attr"
    provider: Provider | None = None
    error: str | None = None
    manifest: PluginManifest | None = None

    @property
    def builtin(self) -> bool:
        return self.origin == "builtin"

    @property
    def loaded(self) -> bool:
        return self.provider is not None

    @property
    def label(self) -> str:
        return getattr(self.provider, "label", None) or self.id

    def models(self) -> list[ModelSpec]:
        if self.provider is None:
            return []
        try:
            return list(self.provider.models())
        except Exception as e:  # noqa: BLE001 - a broken plugin must not break the catalogue
            self.error = f"models() failed: {type(e).__name__}: {e}"
            self.provider = None
            return []


_lock = threading.Lock()
_entries: dict[str, ProviderEntry] | None = None


def mock_enabled() -> bool:
    return get_settings().env in ("dev", "test") or os.environ.get("STUDIO_ENABLE_MOCK") == "1"


def _resolve(target: str) -> Any:
    module, _, attr = target.partition(":")
    obj = importlib.import_module(module)
    for part in attr.split(".") if attr else []:
        obj = getattr(obj, part)
    return obj


def _instantiate(obj: Any) -> Provider:
    p = obj() if isinstance(obj, type) else obj
    for name in ("id", "models", "estimate", "generate", "status", "test"):
        if not hasattr(p, name):
            raise TypeError(f"{type(p).__name__} is not a provider: it has no {name!r}")
    return p


def _load_one(entry: ProviderEntry, loader) -> None:
    try:
        obj = loader()
        if not entry.builtin:
            entry.manifest = sdk_manifest.check(obj, SDK_VERSION)  # ManifestProblem names what is wrong
        entry.provider = _instantiate(obj)
        if entry.provider.id != entry.id:
            log.warning("provider %s registered as %r; using the registered name", entry.provider.id, entry.id)
    except ManifestProblem as e:
        entry.error = str(e)
        entry.manifest = e.manifest  # what it declared, when it parsed: shown to owners, never loaded
        log.warning("plugin %s skipped: %s", entry.id, entry.error)
    except Exception as e:  # noqa: BLE001 - kept and shown, never fatal
        entry.error = f"{type(e).__name__}: {e}"
        log.warning("provider %s failed to load: %s", entry.id, entry.error)
        log.debug("%s", traceback.format_exc())


def _discover() -> dict[str, ProviderEntry]:
    found: dict[str, ProviderEntry] = {}
    for pid, target in BUILTINS.items():
        if pid == "mock" and not mock_enabled():
            continue
        e = ProviderEntry(pid, "builtin", None, target)
        _load_one(e, lambda t=target: _resolve(t))
        found[pid] = e
    for ep in md.entry_points(group=ENTRY_POINT_GROUP):
        if ep.name in found:
            log.warning("provider %s from %s ignored: the name is taken", ep.name, ep.value)
            continue
        dist = getattr(ep, "dist", None)
        e = ProviderEntry(ep.name, getattr(dist, "name", None) or "plugin", getattr(dist, "version", None), ep.value)
        _load_one(e, ep.load)
        found[ep.name] = e
    return found


def entries(reload: bool = False) -> dict[str, ProviderEntry]:
    """Every provider found, loaded or not, keyed by id."""
    global _entries
    with _lock:
        if _entries is None or reload:
            _entries = _discover()
        return _entries


def get(provider_id: str) -> Provider | None:
    e = entries().get(provider_id)
    return e.provider if e else None


def provider_of(model_id: str) -> str:
    return model_id.split(":", 1)[0]


def find_model(model_id: str) -> tuple[ProviderEntry, ModelSpec] | None:
    e = entries().get(provider_of(model_id))
    if e is None:
        return None
    for m in e.models():
        if m.model_id == model_id:
            return e, m
    return None


def reset() -> None:
    """Forget what was loaded (tests)."""
    global _entries
    with _lock:
        _entries = None
