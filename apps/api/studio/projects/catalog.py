# SPDX-License-Identifier: AGPL-3.0-or-later
"""Built-in project templates (YAML files in `templates/`) and per-kind default checklists.

Template file shape::

    key: short-film
    name: Short film
    description: ...
    settings: {runtime_minutes: 22}      # copied into projects.settings at creation
    stages:
      - {kind: premise, name: Premise, gate: Gate A, approver: {role: director}}
      - {kind: preproduction, name: Pre-production, gate: null, approver: null}

`gate` is the gate's display name ("Gate A", "Sign-off", "Picture lock") or null for a stage without a
gate. `approver` is `{role: <role>}`, `{user_id: <uuid>}` or null (only allowed without a gate).

Checklists are not part of templates: `checklists/<kind>.yaml` is shipped by the change that owns the
stage kind. The file is either a list of strings or a mapping with a `checks:` list of strings. A kind
with no file has an empty checklist.

Every built-in template is validated when the API starts (`builtin_templates()` is called while the
projects router is imported), so a bad file stops start-up instead of failing a request later.
"""
from __future__ import annotations

import functools
import pathlib
import uuid
from typing import Any

import yaml

from studio.projects.kinds import is_kind

HERE = pathlib.Path(__file__).resolve().parent
TEMPLATES_DIR = HERE / "templates"
CHECKLISTS_DIR = HERE / "checklists"
DEFAULT_TEMPLATE = "short-film"
BUILTIN_ORDER = ("short-film", "ad", "music-video", "episode")

# Checklists used when a kind has no file (only the e2e fakes set this).
FALLBACK_CHECKLISTS: dict[str, list[str]] = {}

# Roles a stage approver may name (the people-and-roles role enum).
APPROVER_ROLES = frozenset({"owner", "producer", "director", "artist", "editor", "reviewer", "client"})


class TemplateError(ValueError):
    """A template (built-in file or house template body) is malformed."""


def validate_stage(stage: Any, where: str = "stage") -> dict:
    """A normalised copy of one template stage, or TemplateError naming what is wrong."""
    if not isinstance(stage, dict):
        raise TemplateError(f"{where}: must be a mapping")
    unknown = set(stage) - {"kind", "name", "gate", "approver"}
    if unknown:
        raise TemplateError(f"{where}: unknown field(s) {sorted(unknown)}")
    kind = stage.get("kind")
    if not isinstance(kind, str) or not is_kind(kind):
        raise TemplateError(f"{where}: unknown stage kind {kind!r}")
    name = stage.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise TemplateError(f"{where}: name must be 1-80 characters")
    gate = stage.get("gate")
    if gate is not None and (not isinstance(gate, str) or not gate.strip() or len(gate) > 40):
        raise TemplateError(f"{where}: gate must be null or a name of 1-40 characters")
    approver = stage.get("approver")
    norm_approver: dict | None = None
    if approver is not None:
        if not isinstance(approver, dict) or len(approver) != 1:
            raise TemplateError(f"{where}: approver must be {{role: ...}} or {{user_id: ...}}")
        if "role" in approver:
            if approver["role"] not in APPROVER_ROLES:
                raise TemplateError(f"{where}: unknown approver role {approver['role']!r}")
            norm_approver = {"role": approver["role"]}
        elif "user_id" in approver:
            try:
                norm_approver = {"user_id": str(uuid.UUID(str(approver["user_id"])))}
            except ValueError:
                raise TemplateError(f"{where}: approver user_id is not a UUID") from None
        else:
            raise TemplateError(f"{where}: approver must be {{role: ...}} or {{user_id: ...}}")
    if gate is not None and norm_approver is None:
        raise TemplateError(f"{where}: a stage with a gate needs an approver")
    return {"kind": kind, "name": name.strip(), "gate": gate.strip() if gate else None,
            "approver": norm_approver}


def validate_stages(stages: Any) -> list[dict]:
    if not isinstance(stages, list) or not stages:
        raise TemplateError("stages must be a non-empty list")
    return [validate_stage(s, f"stage {i + 1}") for i, s in enumerate(stages)]


def validate_template(data: Any, source: str = "template") -> dict:
    if not isinstance(data, dict):
        raise TemplateError(f"{source}: must be a mapping")
    for field in ("key", "name"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise TemplateError(f"{source}: missing {field}")
    settings = data.get("settings") or {}
    if not isinstance(settings, dict):
        raise TemplateError(f"{source}: settings must be a mapping")
    try:
        stages = validate_stages(data.get("stages"))
    except TemplateError as e:
        raise TemplateError(f"{source}: {e}") from None
    return {"key": data["key"], "name": data["name"], "description": data.get("description") or "",
            "settings": settings, "stages": stages, "builtin": True}


def load_templates(directory: pathlib.Path) -> dict[str, dict]:
    """Every `*.yaml` template in `directory`, validated, keyed by `key`."""
    out: dict[str, dict] = {}
    for path in sorted(directory.glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text())
        except yaml.YAMLError as e:
            raise TemplateError(f"{path.name}: not valid YAML: {e}") from None
        t = validate_template(data, path.name)
        if t["key"] != path.stem:
            raise TemplateError(f"{path.name}: key {t['key']!r} does not match the file name")
        out[t["key"]] = t
    return out


@functools.lru_cache
def builtin_templates() -> dict[str, dict]:
    """The built-in templates in display order. Raises TemplateError if any file is bad."""
    found = load_templates(TEMPLATES_DIR)
    missing = [k for k in BUILTIN_ORDER if k not in found]
    if missing:
        raise TemplateError(f"built-in template(s) missing: {missing}")
    return {k: found[k] for k in BUILTIN_ORDER} | {k: v for k, v in found.items() if k not in BUILTIN_ORDER}


def load_checklist(kind: str, directory: pathlib.Path | None = None) -> list[str]:
    """The default checklist of a stage kind, read fresh from `checklists/<kind>.yaml` (no file → [])."""
    if not is_kind(kind):
        raise TemplateError(f"unknown stage kind {kind!r}")
    path = (directory or CHECKLISTS_DIR) / f"{kind}.yaml"
    if not path.is_file():
        return list(FALLBACK_CHECKLISTS.get(kind, []))
    data = yaml.safe_load(path.read_text())
    if isinstance(data, dict):
        data = data.get("checks")
    if data is None:
        return []
    if not isinstance(data, list) or not all(isinstance(c, str) and c.strip() for c in data):
        raise TemplateError(f"checklists/{kind}.yaml: must be a list of non-empty strings (or checks: [...])")
    return [c.strip() for c in data]
