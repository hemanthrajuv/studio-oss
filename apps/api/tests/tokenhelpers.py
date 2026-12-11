# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for API token, copilot and MCP tests: issue tokens through the API, call with a bearer."""
from fastapi.testclient import TestClient
from sqlalchemy import text

from studio.db import owner_engine


def issue(person, scopes=("read", "write"), name="Claude laptop", **body) -> dict:
    r = person.client.post("/api/tokens", json={"name": name, "scopes": list(scopes), **body})
    assert r.status_code == 201, r.text
    return r.json()


def bearer(value: str) -> TestClient:
    """A client with no cookies that sends the token on every request."""
    from studio.main import app
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {value}"
    return c


def set_role(owner, member, role: str) -> None:
    with owner_engine().begin() as c:
        c.execute(text("update memberships set role = :r where company_id = :c and user_id = :u"),
                  {"r": role, "c": owner.company_id, "u": member.me["user"]["id"]})
