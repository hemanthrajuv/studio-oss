# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fetch a picture from a URL someone else chose (a research finding, "add by link") without
letting that URL reach inside our network.

    result = fetch_image("https://example.org/a.jpg")   # FetchResult or raises FetchRefused
    result = fetch(url, "reference-image", audit={...})  # the same under an egress profile, refusals audited

Rules:
- http and https only, no user:password in the URL.
- The host name is resolved here and every address it resolves to is checked; loopback, private,
  link-local, shared (100.64/10), multicast, reserved and unspecified addresses (and IPv4-mapped
  IPv6 forms of them) are refused. The connection is then made to the checked address, so a DNS
  answer that changes between check and connect (rebinding) cannot slip through. TLS still verifies
  the certificate against the host name.
- Redirects are followed by hand, at most three, and each new URL goes through the same checks.
- At most 20 MB is read (a larger Content-Length is refused before reading); 10 s overall.
- The bytes must sniff as an image with foundations' signature check (png, jpeg, webp, gif).

`FetchRefused.reason` is a short code (scheme, credentials, dns, private_address, redirects,
http_status, too_large, not_image, timeout, network, not_listed, possible_exfiltration) recorded on research runs; the message is plain.
"""
from __future__ import annotations

import dataclasses
import http.client
import ipaddress
import socket
import ssl
import time
import urllib.parse
from collections.abc import Callable, Iterable

from studio.media.sniff import SNIFF_BYTES, sniff

MAX_BYTES = 20 * 1024 * 1024
TIMEOUT_S = 10.0
MAX_REDIRECTS = 3
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")
USER_AGENT = "StudioReferenceFetcher/1.0"
_SHARED = ipaddress.ip_network("100.64.0.0/10")  # gitleaks:allow (the shared range itself)

Resolver = Callable[[str, int], Iterable[str]]


# What a person may be told for each refusal: no host names, addresses or resolver details, so the
# refusal cannot be used to map internal DNS. The detailed `message` is for server logs only.
PUBLIC_MESSAGES = {
    "scheme": "only http and https links can be fetched",
    "credentials": "links with a user name or password are not fetched",
    "dns": "the site's name could not be looked up",
    "private_address": "the link points at a private or local network",
    "not_listed": "the site is not on the allowed list",
    "redirects": "the link redirects too many times",
    "http_status": "the site did not return the picture",
    "too_large": "the picture is larger than the size limit",
    "not_image": "the link did not return a picture",
    "timeout": "the picture took too long to download",
    "network": "the picture could not be downloaded",
    "possible_exfiltration": "the link looks like it carries the project's text or a secret out",
}


class FetchRefused(Exception):
    @property
    def public(self) -> str:
        return PUBLIC_MESSAGES.get(self.reason, "the link could not be fetched")

    def __init__(self, reason: str, message: str, url: str = ""):
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.url = url


@dataclasses.dataclass(frozen=True)
class FetchResult:
    url: str             # the final URL after redirects
    content: bytes
    content_type: str    # sniffed, never the server's claim
    redirects: tuple[str, ...] = ()

    @property
    def size(self) -> int:
        return len(self.content)


def blocked(ip: str) -> bool:
    """True for any address that is not a plain public unicast address."""
    addr = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address):
        mapped = addr.ipv4_mapped or addr.sixtofour
        if mapped is not None:
            return blocked(str(mapped))
    return (not addr.is_global or addr.is_private or addr.is_loopback or addr.is_link_local
            or addr.is_multicast or addr.is_reserved or addr.is_unspecified
            or (addr.version == 4 and addr in _SHARED))


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, port, ip, timeout, dial):
        super().__init__(host, port, timeout=timeout)
        self._ip, self._dial = ip, dial

    def connect(self):
        self.sock = socket.create_connection(self._dial(self._ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, port, ip, timeout, dial):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip, self._dial = ip, dial

    def connect(self):
        sock = socket.create_connection(self._dial(self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _check_url(url: str) -> tuple[urllib.parse.SplitResult, int]:
    try:
        parts = urllib.parse.urlsplit(url.strip())
        port = parts.port
    except ValueError as e:
        raise FetchRefused("scheme", f"not a usable web address: {e}", url) from e
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchRefused("scheme", "only http and https addresses can be fetched", url)
    if parts.username or parts.password:
        raise FetchRefused("credentials", "addresses with a user name or password are not fetched", url)
    return parts, port or (443 if parts.scheme == "https" else 80)


def _pick_address(host: str, port: int, resolver: Resolver, url: str) -> str:
    try:
        ipaddress.ip_address(host)
        addresses = [host]
    except ValueError:
        try:
            addresses = list(resolver(host, port))
        except (OSError, UnicodeError) as e:
            raise FetchRefused("dns", f"the host {host} could not be found", url) from e
    if not addresses:
        raise FetchRefused("dns", f"the host {host} could not be found", url)
    for ip in addresses:
        if blocked(ip):
            raise FetchRefused("private_address",
                               f"{host} points at a private or local network address ({ip})", url)
    return addresses[0]


def fetch_image(url: str, *, max_bytes: int = MAX_BYTES, timeout: float = TIMEOUT_S,
                max_redirects: int = MAX_REDIRECTS, resolver: Resolver = system_resolver,
                dial: Callable[[str, int], tuple[str, int]] | None = None,
                allowed_types: Iterable[str] = IMAGE_TYPES,
                allowed_url: Callable[[str], bool] | None = None) -> FetchResult:
    """Fetch `url` under the rules above. `allowed_url`, when given, is asked about the first URL and
    every redirect target before anything is connected to; a False answer is refused as `not_listed`.
    `resolver` and `dial` (the address actually connected to for a checked address) are replaceable for
    tests only."""
    dial = dial or (lambda ip, port: (ip, port))
    deadline = time.monotonic() + timeout
    redirects: list[str] = []
    current = url
    while True:
        parts, port = _check_url(current)
        if allowed_url is not None and not allowed_url(current):
            raise FetchRefused("not_listed", "the address is not on the allowed site list", current)
        host = parts.hostname
        ip = _pick_address(host, port, resolver, current)
        left = deadline - time.monotonic()
        if left <= 0:
            raise FetchRefused("timeout", "the picture took too long to download", current)
        cls = _PinnedHTTPS if parts.scheme == "https" else _PinnedHTTP
        conn = cls(host, port, ip, left, dial)
        path = urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, ""))
        try:
            conn.request("GET", path, headers={"User-Agent": USER_AGENT, "Accept": "image/*",
                                               "Accept-Encoding": "identity"})
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                location = resp.getheader("Location")
                if not location:
                    raise FetchRefused("http_status", f"redirect without a target ({resp.status})", current)
                if len(redirects) >= max_redirects:
                    raise FetchRefused("redirects", f"more than {max_redirects} redirects", current)
                current = urllib.parse.urljoin(current, location)
                redirects.append(current)
                continue
            if resp.status != 200:
                raise FetchRefused("http_status", f"the server answered {resp.status}", current)
            length = resp.getheader("Content-Length")
            if length and length.isdigit() and int(length) > max_bytes:
                raise FetchRefused("too_large", "the picture is larger than the size limit", current)
            body = bytearray()
            while True:
                if time.monotonic() > deadline:
                    raise FetchRefused("timeout", "the picture took too long to download", current)
                chunk = resp.read(min(65536, max_bytes + 1 - len(body)))
                if not chunk:
                    break
                body += chunk
                if len(body) > max_bytes:
                    raise FetchRefused("too_large", "the picture is larger than the size limit", current)
        except FetchRefused:
            raise
        except (TimeoutError, socket.timeout) as e:
            raise FetchRefused("timeout", "the picture took too long to download", current) from e
        except (OSError, http.client.HTTPException, ssl.SSLError) as e:
            raise FetchRefused("network", f"the picture could not be downloaded ({type(e).__name__})",
                               current) from e
        finally:
            conn.close()
        kind = sniff(bytes(body[:SNIFF_BYTES]), complete=len(body) <= SNIFF_BYTES)
        if kind not in set(allowed_types):
            raise FetchRefused("not_image", "the address did not return a picture", current)
        return FetchResult(url=current, content=bytes(body), content_type=kind, redirects=tuple(redirects))


def fetch(url: str, profile: str = "reference-image", *, audit: dict | None = None, **kw) -> FetchResult:
    """Fetch `url` under an egress profile (`studio.net.egress.PROFILES`); `fetch_image` is this with the
    `reference-image` profile's limits. With `audit` (company_id, agent, via and optionally job_id,
    project_id, user_id), a refusal is also written to the agent audit log as `fetch_refused`."""
    from studio.net import egress
    p = egress.profile(profile)
    if p.fetched_by != "studio":
        raise ValueError(f"profile {profile!r} is not fetched by Studio")
    kw.setdefault("max_bytes", p.max_bytes or MAX_BYTES)
    kw.setdefault("timeout", p.timeout_s or TIMEOUT_S)
    kw.setdefault("allowed_types", p.content_types or IMAGE_TYPES)
    try:
        return fetch_image(url, **kw)
    except FetchRefused as e:
        if audit:
            audit_refusal(e, profile=profile, **audit)
        raise


def audit_refusal(e: FetchRefused, *, company_id, agent: str, via: str = "job", profile: str = "reference-image",
                  url: str | None = None, **ids) -> None:
    """One `fetch_refused` row in `agent_calls` for a refused fetch (the URL and reason code, redacted)."""
    from studio.agent import audit as agent_audit
    agent_audit.record(company_id=company_id, agent=agent, via=via, decision="fetch_refused", tool="fetch",
                       args={"url": (url or e.url or "")[:2000], "profile": profile, "reason": e.reason},
                       reason=f"{e.reason}: {e.message}", **ids)
