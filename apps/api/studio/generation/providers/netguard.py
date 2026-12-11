# SPDX-License-Identifier: AGPL-3.0-or-later
"""Outbound address checks for provider servers a workspace configures (SSRF guard).

A workspace can point a provider (ComfyUI) at any URL, and the API and worker then call it. Without a
check that is a server-side request forgery hole: a URL naming 127.0.0.1, the cloud metadata address or
an internal service would make Studio call it. So every provider URL is vetted when it is saved and again
when a client is built for a call:

- the scheme is http or https, there is a host, and no user:password in the URL;
- the host is resolved, and every address it resolves to must be public (globally routable);
- the vetted address is pinned: the connection goes to that IP (Host header and TLS name keep the original
  host name), so a DNS answer that changes after the check cannot redirect the call;
- redirects are never followed.

Private hosts (the dev box GPU over a private network, a ComfyUI on the same machine) are allowed only by
the operator, with STUDIO_PROVIDER_HOST_ALLOWLIST: a comma-separated list of host names, IP addresses or
CIDR ranges. An allowed host name may resolve to private, loopback or shared (CGNAT) addresses; link-local
(cloud metadata), multicast and unspecified addresses still need their IP or range listed explicitly.
"""
from __future__ import annotations

import dataclasses
import ipaddress
import os
import socket
from urllib.parse import urlsplit

ENV = "STUDIO_PROVIDER_HOST_ALLOWLIST"
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class UnsafeURL(ValueError):
    """The address may not be called. The message is safe to show to the person who entered it."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclasses.dataclass(frozen=True)
class Vetted:
    url: str  # as entered, without a trailing slash
    scheme: str
    host: str  # host name as entered (for Host and TLS)
    port: int
    ip: str  # the pinned address
    path: str

    @property
    def ip_netloc(self) -> str:
        ip = ipaddress.ip_address(self.ip)
        literal = f"[{self.ip}]" if ip.version == 6 else self.ip
        return f"{literal}:{self.port}"

    @property
    def host_header(self) -> str:
        default = 443 if self.scheme == "https" else 80
        host = f"[{self.host}]" if ":" in self.host else self.host
        return host if self.port == default else f"{host}:{self.port}"

    @property
    def pinned_base(self) -> str:
        return f"{self.scheme}://{self.ip_netloc}{self.path}"


def _allowlist() -> tuple[set[str], list[ipaddress.IPv4Network | ipaddress.IPv6Network]]:
    names: set[str] = set()
    nets = []
    for raw in (os.environ.get(ENV) or "").split(","):
        item = raw.strip().lower()
        if not item:
            continue
        try:
            nets.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            names.add(item.rstrip("."))
    return names, nets


def _unmapped(ip: IPAddress) -> IPAddress:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _ip_allowed(ip: IPAddress, host_allowed: bool, nets) -> bool:
    if any(ip in n for n in nets):
        return True
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved or ip.is_loopback and not host_allowed:
        return False
    # operator vouched for the host name: private and loopback networks yes, metadata and oddities no
    return ip.is_global or host_allowed


def resolve(host: str, port: int) -> list[str]:
    """Every address the host resolves to (separate so tests can stand in for DNS)."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


def vet(url: str) -> Vetted:
    """Check a provider URL and pin the address to call. Raises UnsafeURL."""
    url = (url or "").strip()
    if not url:
        raise UnsafeURL("missing", "Enter the server address, e.g. https://comfy.example.com.")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise UnsafeURL("bad_scheme", "The address must start with http:// or https://.")
    if parts.username is not None or parts.password is not None:
        raise UnsafeURL("credentials_in_url", "Put keys in the key field, not in the address.")
    if parts.query or parts.fragment:
        raise UnsafeURL("bad_url", "The address must not carry a query or fragment.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeURL("no_host", "The address has no host name.")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        raise UnsafeURL("bad_url", "The address has an invalid port.") from None
    names, nets = _allowlist()
    host_allowed = host in names
    try:
        addresses = resolve(host, port)
    except (socket.gaierror, UnicodeError, OSError):
        raise UnsafeURL("unresolvable", "The host name could not be resolved.") from None
    if not addresses:
        raise UnsafeURL("unresolvable", "The host name could not be resolved.")
    ips = [_unmapped(ipaddress.ip_address(a.split("%", 1)[0])) for a in addresses]
    if not all(_ip_allowed(ip, host_allowed, nets) for ip in ips):
        raise UnsafeURL("private_address",
                        "The address points to a private, local or reserved network. An operator can allow "
                        f"this host with {ENV}.")
    return Vetted(url=url.rstrip("/"), scheme=scheme, host=host, port=port, ip=str(ips[0]),
                  path=parts.path.rstrip("/"))
