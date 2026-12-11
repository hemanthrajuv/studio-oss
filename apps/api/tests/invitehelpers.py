# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for tests that need more than one person in a workspace."""
from conftest import Person


def token_of(url: str) -> str:
    return url.rsplit("/invite/", 1)[1]


def refresh(p: Person) -> Person:
    """Re-read /auth/me (the active workspace changes when an invitation is accepted)."""
    r = p.client.get("/api/auth/me")
    assert r.status_code == 200, r.text
    p._signed_in(r.json())
    return p


def invite(p: Person, role="artist", kind="link", **body):
    return p.client.post("/api/invitations", json={"kind": kind, "role": role, **body})


def join(owner: Person, role: str, **body) -> Person:
    """A new person who signs up and accepts a link invitation from `owner` with `role`."""
    r = invite(owner, role, **body)
    assert r.status_code == 201, r.text
    p = Person(name=f"New {role}")
    assert p.signup().status_code == 201
    a = p.client.post(f"/api/invitations/by-token/{token_of(r.json()['link'])}/accept")
    assert a.status_code == 200, a.text
    return refresh(p)
