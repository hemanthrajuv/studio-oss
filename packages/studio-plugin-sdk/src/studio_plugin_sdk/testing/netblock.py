# SPDX-License-Identifier: MIT
"""Block the network for a block of code: every TCP/UDP connect or DNS lookup raises NetworkBlocked and is
recorded, so a plugin that reaches the internet during its tests is caught (local Unix sockets still work)."""
from __future__ import annotations

import contextlib
import socket
from collections.abc import Iterator


class NetworkBlocked(OSError):
    """Raised instead of opening a network connection while the kit runs."""


@contextlib.contextmanager
def no_network() -> Iterator[list[str]]:
    attempts: list[str] = []
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_getaddrinfo, real_create = socket.getaddrinfo, socket.create_connection

    def _blocked(what: str):
        attempts.append(what)
        return NetworkBlocked(f"network access blocked during the Studio plugin kit: {what}")

    def connect(self, address):
        if self.family == getattr(socket, "AF_UNIX", None):
            return real_connect(self, address)
        raise _blocked(f"connect {address!r}")

    def connect_ex(self, address):
        if self.family == getattr(socket, "AF_UNIX", None):
            return real_connect_ex(self, address)
        raise _blocked(f"connect {address!r}")

    def getaddrinfo(host, *a, **kw):
        raise _blocked(f"DNS lookup {host!r}")

    def create_connection(address, *a, **kw):
        raise _blocked(f"connect {address!r}")

    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    socket.getaddrinfo, socket.create_connection = getaddrinfo, create_connection
    try:
        yield attempts
    finally:
        socket.socket.connect, socket.socket.connect_ex = real_connect, real_connect_ex
        socket.getaddrinfo, socket.create_connection = real_getaddrinfo, real_create
