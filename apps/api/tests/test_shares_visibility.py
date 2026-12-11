# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shares table and shares.visible() (people-and-roles 3.1)."""
import uuid

import pytest
from sqlalchemy import text

from peoplehelpers import new_member, uid
from studio.db import tenant_session
from studio.deps import Auth
from studio.db.models import User
from studio.people import item_types, shares


def seed_assets(engine, owner, project_id, n):
    with engine.begin() as c:
        return [c.execute(text("insert into assets (company_id, project_id, key, filename, content_type, size, "
                               "sha256) values (:c, :p, 'k', 'f.png', 'image/png', 1, 'x') returning id"),
                          {"c": owner.company_id, "p": project_id}).scalar() for _ in range(n)]


def share(engine, owner, project_id, user_id, item_id, revoked=False):
    with engine.begin() as c:
        c.execute(text("insert into shares (company_id, project_id, user_id, item_type, item_id, shared_by, "
                       "revoked_at) values (:c, :p, :u, 'asset', :i, :by, case when :r then now() end)"),
                  {"c": owner.company_id, "p": project_id, "u": user_id, "i": item_id, "by": uid(owner),
                   "r": revoked})


def visible_to(person, project_id, ids):
    with tenant_session(person.company_id) as db:
        user = db.get(User, uuid.UUID(uid(person)))
        auth = Auth(user=user, session=None, company_id=uuid.UUID(person.company_id),
                    org_id=uuid.UUID(person.org_id), role=None)
        return shares.visible(db, auth, uuid.UUID(project_id), "asset", ids)


@pytest.fixture
def setup(database, person):
    client = new_member(person, "client", "Cleo Client")
    artist = new_member(person, "artist", "Art")
    project = person.project()
    with database.begin() as c:
        c.execute(text("insert into project_members (company_id, project_id, user_id, role) values "
                       "(:c, :p, :u, 'client')"), {"c": person.company_id, "p": project["id"], "u": uid(client)})
    ids = seed_assets(database, person, project["id"], 3)
    return client, artist, project["id"], ids


def test_non_client_sees_everything(person, setup):
    _, artist, project_id, ids = setup
    assert visible_to(artist, project_id, ids) == set(ids)
    assert visible_to(person, project_id, ids) == set(ids)


def test_client_sees_only_unrevoked_shares(database, person, setup):
    client, _, project_id, ids = setup
    assert visible_to(client, project_id, ids) == set()
    share(database, person, project_id, uid(client), ids[0])
    share(database, person, project_id, uid(client), ids[1], revoked=True)
    assert visible_to(client, project_id, ids) == {ids[0]}


def test_client_promoted_on_the_project_sees_everything(database, person, setup):
    client, _, project_id, ids = setup
    with database.begin() as c:
        c.execute(text("update project_members set role = 'reviewer' where user_id = :u"), {"u": uid(client)})
    assert visible_to(client, project_id, ids) == set(ids)


def test_not_on_the_project_sees_nothing(person, setup, other):
    _, _, project_id, ids = setup
    assert visible_to(other, project_id, ids) == set()


def test_only_one_active_share_per_item(database, person, setup):
    client, _, project_id, ids = setup
    share(database, person, project_id, uid(client), ids[2])
    with pytest.raises(Exception, match="shares_active"):
        share(database, person, project_id, uid(client), ids[2])


def test_shares_are_tenant_isolated(database, person, other, setup):
    client, _, project_id, ids = setup
    share(database, person, project_id, uid(client), ids[0])
    with tenant_session(other.company_id) as db:
        assert db.execute(text("select count(*) from shares")).scalar() == 0
    with tenant_session(person.company_id) as db:
        assert db.execute(text("select count(*) from shares where project_id = :p"), {"p": project_id}).scalar() == 1


def test_item_type_registry(person, setup):
    _, _, project_id, ids = setup
    assert "asset" in item_types.ITEM_TYPES
    with pytest.raises(item_types.DuplicateItemType):
        item_types.register_item_type("asset", lambda db, p, i: True)
    with tenant_session(person.company_id) as db:
        assert item_types.item_exists(db, "asset", uuid.UUID(project_id), ids[0])
        assert not item_types.item_exists(db, "asset", uuid.UUID(project_id), uuid.uuid4())
        assert not item_types.item_exists(db, "nope", uuid.UUID(project_id), ids[0])
