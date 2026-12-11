# SPDX-License-Identifier: AGPL-3.0-or-later
"""Egress profiles: where Studio, and models acting for it, may reach (agent-security 4.1-4.3).

| Profile | Who fetches | Rules |
|---|---|---|
| `reference-image` | Studio (`safe_fetch.fetch`) | http/https, any public host, image types, 20 MB, 10 s |
| `research-web` | the model's own web tools | hosts on the instance list (`STUDIO_RESEARCH_DOMAINS`) plus the workspace's `agent_settings.research_domains` |
| `provider-api` | provider clients | the providers' base URLs, enforced by generation-core's `netguard` |

Every other outbound HTTP in `studio/` is a mistake: `direct_clients()` lists modules that import an HTTP
client outside `studio/net/` and the provider clients, and a test fails on any.

`exfiltration(url, untrusted)` (4.3) is asked before Studio fetches a URL a model proposed (research
pictures): a URL whose path or query carries a 24-character run of the call's untrusted text or a secret,
or whose query is longer than 256 characters, is refused as `possible_exfiltration`.
"""
from __future__ import annotations

import ast
import dataclasses
import pathlib
import re
import urllib.parse
import uuid
from collections.abc import Iterable

RUN = 24          # characters of untrusted text that make a URL suspicious
MAX_QUERY = 256   # characters of query string a model-proposed URL may carry


@dataclasses.dataclass(frozen=True)
class Profile:
    name: str
    fetched_by: str               # studio | model | provider
    schemes: tuple[str, ...]
    content_types: tuple[str, ...] = ()
    max_bytes: int | None = None
    timeout_s: float | None = None
    hosts: str = "public"         # public | research list | provider base URLs
    description: str = ""


PROFILES: dict[str, Profile] = {p.name: p for p in (
    Profile("reference-image", "studio", ("http", "https"),
            ("image/png", "image/jpeg", "image/webp", "image/gif"), 20 * 1024 * 1024, 10.0, "public",
            "Pictures Studio downloads for references (research results and add by link)."),
    Profile("research-web", "model", ("https", "http"), hosts="research list",
            description="The research model's own search and fetch, limited to the research site list."),
    Profile("provider-api", "provider", ("https",), hosts="provider base URLs",
            description="Generation and model providers, through their clients and netguard."),
)}


def profile(name: str) -> Profile:
    try:
        return PROFILES[name]
    except KeyError:
        raise ValueError(f"unknown egress profile {name!r}") from None


# --- research-web site list ----------------------------------------------------------------------

def instance_domains() -> tuple[str, ...]:
    from studio.references import config
    return config.research_domains()


def research_domains(company_id: uuid.UUID | str | None = None) -> tuple[str, ...]:
    """The instance list plus the workspace's own additions (`agent_settings.research_domains`)."""
    out = list(instance_domains())
    if company_id is not None:
        from sqlalchemy import text
        from studio.db import tenant_session
        with tenant_session(company_id) as db:
            extra = db.execute(text("select research_domains from agent_settings")).scalar() or []
        out += [d for d in extra if d not in out]
    return tuple(out)


def host_allowed(url: str, domains: Iterable[str]) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    return bool(host) and any(host == d or host.endswith("." + d) for d in domains)


# --- exfiltration check (4.3) ----------------------------------------------------------------------

_SPACE = re.compile(r"\s+")


def _norm(s: str) -> str:
    return _SPACE.sub(" ", s)


def _runs(texts: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for t in texts:
        t = _norm(t or "")
        out.update(t[i:i + RUN] for i in range(0, max(0, len(t) - RUN + 1)))
    return out


def exfiltration(url: str, untrusted: Iterable[str] = ()) -> str | None:
    """Why `url` looks like it carries data out (a plain sentence), or None."""
    from studio import secrets
    parts = urllib.parse.urlsplit(url)
    if len(parts.query) > MAX_QUERY:
        return f"the link's query is {len(parts.query)} characters long (more than {MAX_QUERY})"
    carried = _norm(urllib.parse.unquote_plus(parts.path) + " " + urllib.parse.unquote_plus(parts.query))
    if secrets.redact_text(carried) != carried:
        return "the link carries a secret"
    runs = _runs(untrusted)
    if runs and any(carried[i:i + RUN] in runs for i in range(0, max(0, len(carried) - RUN + 1))):
        return f"the link carries {RUN} or more characters of the content the model was given"
    return None


# --- static check: no HTTP client outside studio/net and the provider clients ---------------------------

CLIENTS = ("httpx", "requests", "urllib.request", "http.client", "aiohttp", "urllib3")
ALLOWED = (
    "net/",                          # safe_fetch and this module
    "generation/providers/",         # provider clients (provider-api, netguard)
    "llm/",                          # model adapters (provider-api)
    "readaloud/voices.py",           # the instance's own voice server (provider-api, configured URL)
    "agent/dispatch.py",             # httpx.ASGITransport into the app itself: in-process, never the network
)


def _imports(tree: ast.AST) -> Iterable[tuple[int, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield node.lineno, a.name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.lineno, node.module
            for a in node.names:
                yield node.lineno, f"{node.module}.{a.name}"


def direct_clients(root: pathlib.Path | None = None, allowed: Iterable[str] = ALLOWED) -> list[str]:
    """`<path>:<line> imports <client>` for every HTTP client import outside the allowed places."""
    root = pathlib.Path(root or pathlib.Path(__file__).resolve().parents[1])
    allowed = tuple(allowed)
    out = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(allowed):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        seen: set[int] = set()
        for line, name in _imports(tree):
            if line not in seen and any(name == c or name.startswith(c + ".") for c in CLIENTS):
                seen.add(line)
                out.append(f"{rel}:{line} imports {name}")
    return sorted(out)
