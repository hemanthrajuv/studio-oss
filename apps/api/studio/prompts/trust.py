# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which prompt variables carry untrusted content (agent-security 2.2).

A library prompt version declares each variable as `{"name": "script", "trust": "untrusted"}` (or
`"trusted"`); there is no default. Rendering a version (`ResolvedPrompt.render`) then

  - wraps nothing itself: the caller passes `Untrusted(text, source=...)` for an untrusted variable and a plain
    value for a trusted one, and gets back a list of parts for `gateway.complete(prompt=...)` in which each
    untrusted value stays an `Untrusted` block;
  - raises `TrustError` when a plain string is passed to an untrusted variable or an `Untrusted` value to a
    trusted one, so a call site cannot quietly drop the wrapping.

Rows written before the rule existed (`REQUIRED_FROM`) hold bare names; they are image and video prompts
that never reach a language model, render to a plain string as before, and are left alone because library
rows are append-only. `library check --base <ref>` fails on any version new since <ref> (and created since
`REQUIRED_FROM`) whose variables are not all declared (`problems`), naming the prompt, version and variable.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from studio.llm.untrusted import Part, Untrusted

TRUSTS = ("trusted", "untrusted")
REQUIRED_FROM = "2026-12-10T20:00:00Z"   # versions created from here on must declare every variable's trust
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class TrustError(TypeError):
    """A value of the wrong kind for a variable's declared trust."""


def split(variables: Iterable[Any] | None) -> tuple[tuple[str, ...], dict[str, str]]:
    """Stored variables (bare names or `{name, trust}` objects) as (names, {name: trust} for declared ones)."""
    names: list[str] = []
    trust: dict[str, str] = {}
    for v in variables or ():
        if isinstance(v, Mapping):
            name = str(v.get("name") or "")
            names.append(name)
            if v.get("trust") in TRUSTS:
                trust[name] = v["trust"]
        else:
            names.append(str(v))
    return tuple(names), trust


def declare(names: Iterable[str], trust: Mapping[str, str]) -> list[Any]:
    """Names as stored: `{name, trust}` objects when every name has a declared trust, else bare names."""
    names = sorted(names)
    if names and all(n in trust for n in names):
        return [{"name": n, "trust": trust[n]} for n in names]
    return names


def render(key: str, label: str, text: str, names: Iterable[str], trust: Mapping[str, str],
           values: Mapping[str, Any]) -> str | list[Part]:
    """Fill `{{name}}` placeholders. A plain string when the version declares no untrusted variable (and
    for legacy versions with no declarations), otherwise a list of parts with each untrusted value kept as
    its `Untrusted` block."""
    missing = [n for n in names if n not in values]
    if missing:
        raise KeyError(f"prompt {key} v{label} needs {', '.join(missing)}")
    for n in names:
        t, v = trust.get(n), values[n]
        if t == "untrusted" and not isinstance(v, Untrusted):
            raise TrustError(f"prompt {key} v{label}: variable {n!r} is untrusted; pass Untrusted(text, source=...)")
        if t == "trusted" and isinstance(v, Untrusted):
            raise TrustError(f"prompt {key} v{label}: variable {n!r} is trusted; an Untrusted value cannot fill it")
        if t is None and isinstance(v, Untrusted):
            raise TrustError(f"prompt {key} v{label}: variable {n!r} declares no trust; an Untrusted value "
                             f"cannot fill it")
    if "untrusted" not in {trust.get(n) for n in names}:
        return PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)
    parts: list[Part] = []
    pos = 0
    for m in PLACEHOLDER.finditer(text):
        name = m.group(1)
        if name not in values:
            continue
        v = values[name]
        if isinstance(v, Untrusted):
            parts.append(text[pos:m.start()])
            parts.append(v)
        else:
            parts.append(text[pos:m.start()] + str(v))
        pos = m.end()
    parts.append(text[pos:])
    out: list[Part] = []
    for p in parts:  # join neighbouring plain strings so the prompt reads as written
        if isinstance(p, str) and out and isinstance(out[-1], str):
            out[-1] += p
        elif p != "":
            out.append(p)
    return out


def problems(versions: Iterable[Mapping[str, Any]], base: Iterable[Mapping[str, Any]]) -> list[str]:
    """`library check --base`: each version new since the base (and created since REQUIRED_FROM) declares
    every variable's trust."""
    import json
    old = {(b.get("prompt_key"), b.get("number")) for b in base}
    out = []
    for v in versions:
        if (v.get("prompt_key"), v.get("number")) in old or str(v.get("created_at") or "") < REQUIRED_FROM:
            continue
        raw = v.get("variables")
        try:
            items = json.loads(raw) if isinstance(raw, str) else (raw or [])
        except ValueError:
            items = []
        names = set(PLACEHOLDER.findall(v.get("text") or ""))
        declared, trust = split(items)
        for n in sorted(set(declared) | names):
            if n not in trust:
                out.append(f"prompt_versions {v.get('prompt_key')} v{v.get('number')}: variable {n!r} declares no "
                           f"trust; write it as {{\"name\": \"{n}\", \"trust\": \"trusted\" or \"untrusted\"}} "
                           f"(untrusted for anything from a project, an upload or the web)")
    return out
