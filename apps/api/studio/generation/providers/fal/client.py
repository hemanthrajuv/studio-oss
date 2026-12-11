# SPDX-License-Identifier: AGPL-3.0-or-later
"""HTTP to fal.ai under the generation egress rules (agent-security's `provider-api` profile).

Every call goes to a fixed set of fal.ai hosts over https only: the price API (`api.fal.ai`), the queue
(`queue.fal.run`) and, for result files, fal's media hosts (`fal.media`, `*.fal.media`, and
`storage.googleapis.com/falserverless/...`). Each URL — including the status, result and cancel URLs fal
hands back and every result file URL — is checked against that list before anything connects, then
vetted by generation-core's `netguard` (public addresses only) and called on the pinned address with
redirects off and proxy settings ignored. Result downloads stop at `MAX_FILE_BYTES`.

The workspace's key goes only in the `Authorization: Key ...` header of price and queue calls (never to
media hosts) and is registered with the log redactor; vendor answers are logged redacted.
"""
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from studio.generation.providers import credentials, netguard
from studio.generation.providers.contract import ProviderError

log = logging.getLogger("studio.providers.fal")

PRICE_URL = "https://api.fal.ai/v1/models/pricing"
QUEUE_BASE = "https://queue.fal.run"
API_HOSTS = frozenset({"api.fal.ai"})
QUEUE_HOSTS = frozenset({"queue.fal.run"})
FILE_HOSTS = frozenset({"fal.media"})
FILE_HOST_SUFFIXES = (".fal.media",)
FILE_PATH_HOSTS = {"storage.googleapis.com": "/falserverless/"}
TIMEOUT = httpx.Timeout(30.0, connect=5.0)
MAX_FILE_BYTES = 300 * 1024 * 1024


def _host_ok(purpose: str, host: str, path: str) -> bool:
    if purpose == "api":
        return host in API_HOSTS
    if purpose == "queue":
        return host in QUEUE_HOSTS
    if purpose == "file":
        return (host in FILE_HOSTS or host.endswith(FILE_HOST_SUFFIXES)
                or (host in FILE_PATH_HOSTS and path.startswith(FILE_PATH_HOSTS[host])))
    return False


def check_url(url: str, purpose: str) -> str:
    """The URL if fal.ai calls of this kind may go there; ProviderError otherwise."""
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password or not _host_ok(purpose, host, parts.path):
        log.warning("fal.ai: refused a %s URL on host %r", purpose, host)
        raise ProviderError(f"fal.ai pointed to an address Studio does not call ({host or 'no host'}).")
    return url


def vendor_error(r: httpx.Response) -> str:
    """fal.ai's own words for a failed call (`error.message`, `detail`), redacted, else the status."""
    try:
        body = r.json()
    except ValueError:
        body = None
    msg = None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            msg = err.get("message")
        elif isinstance(err, str):
            msg = err
        detail = body.get("detail")
        if msg is None and isinstance(detail, str):
            msg = detail
        elif msg is None and isinstance(detail, list) and detail and isinstance(detail[0], dict):
            msg = "; ".join(str(d.get("msg") or d) for d in detail[:3])
    return credentials.redact(str(msg)[:500]) if msg else f"HTTP {r.status_code}"


class FalHTTP:
    def __init__(self, key: str | None, *, transport: httpx.AsyncBaseTransport | None = None,
                 timeout: httpx.Timeout | float = TIMEOUT):
        self.key = key
        if key:
            credentials.remember(key)
        self._transport = transport
        self._timeout = timeout

    async def call(self, method: str, url: str, purpose: str, *, json: Any = None,
                   params: dict[str, Any] | None = None, auth: bool = True) -> httpx.Response:
        check_url(url, purpose)
        u = urlsplit(url)
        try:
            v = netguard.vet(f"{u.scheme}://{u.netloc}")
        except netguard.UnsafeURL as e:
            raise ProviderError(f"fal.ai's address is not allowed: {e}") from e
        pinned = urlunsplit((v.scheme, v.ip_netloc, u.path or "/", u.query, ""))
        headers = {"Host": v.host_header, "Accept": "application/json"}
        if auth and purpose != "file":
            if not self.key:
                raise ProviderError("No fal.ai key is saved: add your key in Settings → Providers.")
            headers["Authorization"] = f"Key {self.key}"
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout, follow_redirects=False,
                                         trust_env=False) as http:
                return await http.request(method, pinned, headers=headers, json=json, params=params,
                                          extensions={"sni_hostname": v.host})
        except httpx.TransportError as e:
            log.warning("fal.ai %s %s: %s", method, v.host, type(e).__name__)
            raise ProviderError(f"Cannot reach fal.ai ({v.host}): the connection failed or timed out.") from e

    async def json(self, method: str, url: str, purpose: str, what: str, **kw) -> tuple[int, Any]:
        r = await self.call(method, url, purpose, **kw)
        if 300 <= r.status_code < 400:
            raise ProviderError(f"fal.ai answered {what} with a redirect (HTTP {r.status_code}); not followed.")
        if r.status_code >= 400:
            log.warning("fal.ai %s answered HTTP %s: %s", what, r.status_code, credentials.redact(r.text[:2000]))
        try:
            body = r.json()
        except ValueError:
            body = None
        return r.status_code, body

    async def download(self, url: str) -> tuple[bytes, str]:
        check_url(url, "file")
        u = urlsplit(url)
        try:
            v = netguard.vet(f"{u.scheme}://{u.netloc}")
        except netguard.UnsafeURL as e:
            raise ProviderError(f"fal.ai's file address is not allowed: {e}") from e
        pinned = urlunsplit((v.scheme, v.ip_netloc, u.path or "/", u.query, ""))
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout, follow_redirects=False,
                                         trust_env=False) as http:
                async with http.stream("GET", pinned, headers={"Host": v.host_header},
                                       extensions={"sni_hostname": v.host}) as r:
                    if r.status_code != 200:
                        raise ProviderError(f"fal.ai's result file could not be downloaded (HTTP {r.status_code}).")
                    chunks, size = [], 0
                    async for chunk in r.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            raise ProviderError("fal.ai's result file is larger than Studio accepts.")
                        chunks.append(chunk)
                    return b"".join(chunks), r.headers.get("content-type", "").split(";")[0].strip()
        except httpx.TransportError as e:
            log.warning("fal.ai download from %s: %s", v.host, type(e).__name__)
            raise ProviderError("fal.ai's result file could not be downloaded: the connection failed.") from e
