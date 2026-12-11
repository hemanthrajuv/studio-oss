# SPDX-License-Identifier: AGPL-3.0-or-later
"""A small async client for the ComfyUI server API.

    POST /upload/image     reference pictures (multipart; overwrite)
    POST /prompt           queue a graph with our client id -> prompt_id (400 lists node errors)
    WS   /ws?clientId=...  progress, executing, execution_start/success/error/interrupted
    GET  /history/{id}     outputs and status once the prompt has run
    GET  /view             download an output file
    GET  /system_stats     devices with vram_total / vram_free (polled for the observed peak)
    GET  /queue, POST /queue {"delete": [...]}, POST /interrupt   cancel

The base URL is vetted on construction (netguard: http/https, public addresses unless the operator
allows the host) and the vetted IP is pinned for every HTTP and WebSocket connection; redirects are not
followed. Upstream response bodies are logged here, never put into errors: a ProviderError says what
failed in general terms (charged=False: nothing ran, nothing was spent).
"""
from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlencode

import httpx

from studio.generation.providers import netguard
from studio.generation.providers.contract import ProviderError

TIMEOUT = httpx.Timeout(30.0, connect=5.0)
log = logging.getLogger("studio.providers.comfyui")


def _transport_error(base_url: str, e: Exception) -> ProviderError:
    if isinstance(e, httpx.TimeoutException | TimeoutError):
        why = "the connection timed out"
    elif isinstance(e, httpx.ConnectError | ConnectionError):
        why = "the connection was refused or the host is unreachable"
    else:
        why = "a network error occurred"
    log.warning("ComfyUI at %s: %s: %s", base_url, type(e).__name__, e)
    return ProviderError(f"Cannot reach ComfyUI at {base_url}: {why}.")


class ComfyClient:
    def __init__(self, base_url: str, *, timeout: httpx.Timeout | float = TIMEOUT,
                 transport: httpx.AsyncBaseTransport | None = None):
        if not base_url:
            raise ProviderError("No ComfyUI address is saved: set base_url in Settings → Providers.")
        try:
            self.vetted = netguard.vet(base_url)
        except netguard.UnsafeURL as e:
            raise ProviderError(f"The ComfyUI address is not allowed: {e}") from e
        self.base_url = self.vetted.url
        headers = {"Host": self.vetted.host_header}
        self._ext = {"sni_hostname": self.vetted.host} if self.vetted.scheme == "https" else {}
        self._http = httpx.AsyncClient(base_url=self.vetted.pinned_base, timeout=timeout, transport=transport,
                                       headers=headers, follow_redirects=False, trust_env=False)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> ComfyClient:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    # --- plumbing ----------------------------------------------------------------------------------
    async def _call(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            return await self._http.request(method, path, extensions=self._ext or None, **kw)
        except httpx.TransportError as e:
            raise _transport_error(self.base_url, e) from e

    def _fail(self, r: httpx.Response, what: str) -> ProviderError:
        """A generic error for an unexpected answer; the body goes to the server log only."""
        log.warning("ComfyUI at %s: %s answered HTTP %s: %s", self.base_url, what, r.status_code, r.text[:2000])
        if 300 <= r.status_code < 400:
            return ProviderError(f"ComfyUI answered {what} with a redirect (HTTP {r.status_code}); "
                                 "redirects are not followed. Save the final address instead.")
        nodes = ""
        try:
            body = r.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and isinstance(body.get("node_errors"), dict) and body["node_errors"]:
            listed = ", ".join(f"{nid} ({str(ne.get('class_type', '?'))[:60]})"
                               for nid, ne in list(body["node_errors"].items())[:10] if isinstance(ne, dict))
            nodes = f" The workflow has errors in node(s) {listed}; details are in the server log."
        return ProviderError(f"ComfyUI refused {what} (HTTP {r.status_code}).{nodes}")

    def ws_url(self, client_id: str) -> str:
        scheme = "wss" if self.vetted.scheme == "https" else "ws"
        host = self.vetted.host_header
        return f"{scheme}://{host}{self.vetted.path}/ws?{urlencode({'clientId': client_id})}"

    async def system_stats(self) -> dict[str, Any]:
        r = await self._call("GET", "/system_stats")
        if r.status_code != 200:
            raise self._fail(r, "system_stats")
        return r.json()

    async def upload_image(self, name: str, data: bytes, content_type: str = "image/png") -> str:
        """Upload a picture into ComfyUI's input folder; returns the name to put in a LoadImage node."""
        r = await self._call("POST", "/upload/image", files={"image": (name, data, content_type)},
                             data={"overwrite": "true", "type": "input"})
        if r.status_code != 200:
            raise self._fail(r, f"upload of {name}")
        body = r.json()
        sub = body.get("subfolder") or ""
        return f"{sub}/{body['name']}" if sub else body["name"]

    async def queue_prompt(self, graph: dict[str, Any], client_id: str) -> str:
        r = await self._call("POST", "/prompt", json={"prompt": graph, "client_id": client_id})
        if r.status_code != 200:
            raise self._fail(r, "queueing the workflow")
        body = r.json()
        if body.get("node_errors"):
            raise self._fail(httpx.Response(400, json={"node_errors": body["node_errors"]}), "queueing the workflow")
        return body["prompt_id"]

    async def history(self, prompt_id: str) -> dict[str, Any] | None:
        r = await self._call("GET", f"/history/{prompt_id}")
        if r.status_code != 200:
            raise self._fail(r, "history")
        return (r.json() or {}).get(prompt_id)

    async def view(self, filename: str, subfolder: str = "", type_: str = "output") -> bytes:
        r = await self._call("GET", "/view", params={"filename": filename, "subfolder": subfolder, "type": type_})
        if r.status_code != 200:
            raise self._fail(r, f"download of {filename}")
        return r.content

    async def queue_state(self) -> dict[str, Any]:
        r = await self._call("GET", "/queue")
        if r.status_code != 200:
            raise self._fail(r, "queue")
        return r.json()

    async def interrupt(self) -> None:
        r = await self._call("POST", "/interrupt")
        if r.status_code != 200:
            raise self._fail(r, "interrupt")

    async def delete_queued(self, prompt_ids: list[str]) -> None:
        r = await self._call("POST", "/queue", json={"delete": prompt_ids})
        if r.status_code != 200:
            raise self._fail(r, "queue delete")

    async def follow(self, client_id: str, on_message: Callable[[dict], Awaitable[bool] | bool]) -> None:
        """Read the WebSocket until on_message returns True. Binary frames (previews) are skipped.
        The connection goes to the pinned IP; the URI keeps the host name for Host and TLS."""
        import websockets
        kw: dict[str, Any] = {"host": self.vetted.ip, "port": self.vetted.port}
        if self.vetted.scheme == "https":
            kw["server_hostname"] = self.vetted.host
        try:
            async with websockets.connect(self.ws_url(client_id), max_size=None, open_timeout=5, proxy=None,
                                          **kw) as ws:
                async for raw in ws:
                    if isinstance(raw, bytes):
                        continue
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue
                    done = on_message(msg)
                    if hasattr(done, "__await__"):
                        done = await done
                    if done:
                        return
        except (OSError, TimeoutError, websockets.WebSocketException) as e:
            raise _transport_error(self.base_url, e) from e


def peak_used_mb(stats: dict[str, Any]) -> float | None:
    """Memory in use on the busiest GPU, in MB (total - free; includes other processes on the card)."""
    used = [(d.get("vram_total") or 0) - (d.get("vram_free") or 0) for d in stats.get("devices", [])
            if d.get("type") != "cpu" and d.get("vram_total")]
    return max(used) / (1024 * 1024) if used else None
