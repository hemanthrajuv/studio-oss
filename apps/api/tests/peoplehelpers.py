# SPDX-License-Identifier: AGPL-3.0-or-later
"""Put people into each other's workspaces without going through invitations."""
from sqlalchemy import text

from conftest import Person
from studio.db import owner_engine


def join(person: Person, owner: Person, role: str) -> Person:
    """Make `person` a member of `owner`'s active workspace with `role`, and switch them to it."""
    with owner_engine().begin() as c:
        c.execute(text("insert into memberships (company_id, org_id, user_id, role) values (:c, :o, :u, :r)"),
                  {"c": owner.company_id, "o": owner.org_id, "u": person.me["user"]["id"], "r": role})
    r = person.client.post(f"/api/orgs/{owner.org_id}/activate")
    assert r.status_code == 200, r.text
    person.me = {**r.json(), "csrf_token": person.me["csrf_token"]}
    return person


def new_member(owner: Person, role: str, name: str = "Member") -> Person:
    p = Person(name=name)
    assert p.signup().status_code == 201
    return join(p, owner, role)


def uid(p: Person) -> str:
    return p.me["user"]["id"]
