# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0002_1: the role enum, member → producer, and project_members."""
import uuid

from alembic import command
from sqlalchemy import text

from conftest import alembic_config


def test_member_becomes_producer_and_back(database):
    cfg = alembic_config()
    command.downgrade(cfg, "0001")
    try:
        with database.begin() as c:
            users = [c.execute(text("insert into users (email, name, password_hash) values (:e, 'x', 'x') "
                                    "returning id"), {"e": f"m-{uuid.uuid4().hex[:8]}@example.com"}).scalar()
                     for _ in range(3)]
            company = c.execute(text("insert into companies (name) values ('c') returning id")).scalar()
            org = c.execute(text("insert into organisations (company_id, name) values (:c, 'o') returning id"),
                            {"c": company}).scalar()
            for user, role in zip(users, ("owner", "member", "member")):
                c.execute(text("insert into memberships (company_id, org_id, user_id, role) "
                               "values (:c, :o, :u, :r)"), {"c": company, "o": org, "u": user, "r": role})
        command.upgrade(cfg, "0002_1")
        with database.begin() as c:
            c.execute(text("update memberships set role = 'client' where user_id = :u"), {"u": users[2]})
        with database.connect() as c:
            roles = dict(c.execute(text("select user_id, role::text from memberships where org_id = :o"),
                                   {"o": org}).all())
            assert roles == {users[0]: "owner", users[1]: "producer", users[2]: "client"}
            assert c.execute(text("select count(*) from memberships where org_id = :o and joined_at is null"),
                             {"o": org}).scalar() == 0
        command.downgrade(cfg, "0001")
        with database.connect() as c:
            roles = dict(c.execute(text("select user_id, role from memberships where org_id = :o"),
                                   {"o": org}).all())
            assert roles == {users[0]: "owner", users[1]: "member"}  # the client is removed, not widened
    finally:
        command.upgrade(cfg, "head")


def test_role_enum_has_seven_values(database):
    with database.connect() as c:
        got = c.execute(text("select unnest(enum_range(null::role))::text")).scalars().all()
    assert got == ["owner", "producer", "director", "artist", "editor", "reviewer", "client"]
