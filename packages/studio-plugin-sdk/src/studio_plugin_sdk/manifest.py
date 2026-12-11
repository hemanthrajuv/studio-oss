# SPDX-License-Identifier: MIT
"""The plugin manifest: what a provider plugin declares about itself.

A plugin exposes it as a `manifest` attribute on the object its entry point names (the provider class or
instance):

    class AcmeProvider:
        manifest = PluginManifest(name="acme", version="1.2.0", sdk=">=1,<2", licence="Apache-2.0",
                                  capabilities=["image"], settings=[Setting(key="api_key", secret=True)],
                                  model_licences={"acme:sprite-2": "Acme model terms (commercial use allowed)"})

Studio loads a plugin only when the manifest is present and valid, names a licence, and its `sdk` range
contains the SDK version the app ships (see `sdk_supported`); otherwise the plugin is listed as skipped
with the reason.
"""
from __future__ import annotations

from typing import Literal

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import Version
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

Capability = Literal["image", "video", "audio", "edit", "upscale"]


class Setting(BaseModel):
    """A setting the plugin needs from the operator (shown in Settings → Providers)."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str = ""
    secret: bool = False  # secrets are stored encrypted and never shown again
    required: bool = True
    help: str = ""


class PluginManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_-]*$")
    version: str
    sdk: str = Field(description="Supported SDK versions as a PEP 440 range, e.g. '>=1,<2'.")
    capabilities: list[Capability] = Field(min_length=1)
    licence: str = Field(min_length=1, description="SPDX id of the plugin's own licence.")
    settings: list[Setting] = []
    model_licences: dict[str, str] = Field(default_factory=dict,
                                           description="model id -> licence or terms of the models it can call")
    homepage: str = ""

    @field_validator("sdk")
    @classmethod
    def _range(cls, v: str) -> str:
        try:
            SpecifierSet(v)
        except InvalidSpecifier as e:
            raise ValueError(f"sdk {v!r} is not a version range like '>=1,<2'") from e
        return v

    @field_validator("licence")
    @classmethod
    def _licence(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("licence is empty")
        return v.strip()


def sdk_supported(manifest: PluginManifest, sdk_version: str) -> bool:
    return SpecifierSet(manifest.sdk).contains(Version(sdk_version), prereleases=True)


class ManifestProblem(Exception):
    """Why a plugin's manifest was refused, in words shown on the admin page. `manifest` is the declared
    manifest when it parsed but failed a check (e.g. an SDK range this Studio doesn't ship), so the admin page
    can still show what was installed."""

    def __init__(self, message: str, manifest: PluginManifest | None = None):
        super().__init__(message)
        self.manifest = manifest


def check(obj: object, sdk_version: str) -> PluginManifest:
    """The manifest of a plugin object, or ManifestProblem naming what is wrong."""
    raw = getattr(obj, "manifest", None)
    if raw is None:
        raise ManifestProblem("no manifest: the provider has no `manifest` attribute")
    try:
        manifest = raw if isinstance(raw, PluginManifest) else PluginManifest.model_validate(raw)
    except ValidationError as e:
        err = e.errors()[0]
        field = ".".join(str(x) for x in err["loc"]) or "manifest"
        if field == "licence":
            raise ManifestProblem("the manifest declares no licence") from None
        raise ManifestProblem(f"invalid manifest: {field}: {err['msg']}") from None
    if not sdk_supported(manifest, sdk_version):
        raise ManifestProblem(f"needs SDK {manifest.sdk}, but this Studio ships SDK {sdk_version}", manifest)
    return manifest
