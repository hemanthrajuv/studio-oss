# SPDX-License-Identifier: AGPL-3.0-or-later
"""workflows 1.1 and 1.3: the four workflow tables (migration 0013_1) are tenant-isolated, template versions
are append-only, `downgrade -1` and `upgrade head` work, and the role map has the two permissions."""
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from studio.db import app_engine, owner_engine, tenant_session
from studio.people.permissions import PERMISSIONS, Role, allows, permissions_of
from studio.workflows import perms  # noqa: F401 - registers the permissions
from studio.workflows.models import WORKFLOW_TENANT_MODELS


def seed(company_id: str) -> dict:
    with owner_engine().begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        org = q("select id from organisations where company_id = :c")
        project = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        t = q("insert into workflow_templates (company_id, name) values (:c, 'House') returning id")
        v = q("insert into workflow_template_versions (company_id, template_id, version, definition) "
              "values (:c, :t, 1, '{}') returning id", t=t)
        r = q("insert into workflow_runs (company_id, project_id, template_ref, template_version_id, template_version, "
              "definition, mode) values (:c, :p, :tr, :v, 1, '{}', 'draft') returning id", p=project, tr=str(t), v=v)
        q("insert into workflow_step_runs (company_id, run_id, step_key, round) values (:c, :r, 'premise', 1)", r=r)
    return {"project": project, "template": t, "version": v, "run": r}


@pytest.fixture
def two(database, person, other):
    return person.company_id, other.company_id, seed(person.company_id), seed(other.company_id)


def test_every_workflow_table_is_isolated(two):
    a, b, _, _ = two
    names = {m.__tablename__ for m in WORKFLOW_TENANT_MODELS}
    assert names == {"workflow_templates", "workflow_template_versions", "workflow_runs", "workflow_step_runs"}
    with tenant_session(a) as db:
        for table in sorted(names):
            got = set(db.execute(text(f"select distinct company_id::text from {table}")).scalars())
            assert got == {a}, table  # company A sees none of B's rows
    with app_engine().connect() as c:
        for table in sorted(names):
            assert c.execute(text(f"select count(*) from {table}")).scalar() == 0, table


def test_cross_tenant_insert_is_refused(two):
    a, b, _, rows_b = two
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("insert into workflow_runs (company_id, project_id, template_ref, template_version, "
                            "definition, mode) values (:b, :p, 'x', 1, '{}', 'draft')"),
                       {"b": b, "p": rows_b["project"]})


def test_template_versions_are_append_only(two):
    a, _, rows, _ = two
    for sql in ("update workflow_template_versions set note = 'x' where id = :v",
                "delete from workflow_template_versions where id = :v"):
        with pytest.raises(DBAPIError):
            with tenant_session(a) as db:
                db.execute(text(sql), {"v": rows["version"]})


def test_one_round_per_step_key(two):
    a, _, rows, _ = two
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("insert into workflow_step_runs (company_id, run_id, step_key, round) "
                            "values (:c, :r, 'premise', 1)"), {"c": a, "r": rows["run"]})


def test_downgrade_one_and_upgrade_again(database):
    """Down to just before 0013_1 (later migrations chained on it come down with it), then up to head."""
    from tests.conftest import alembic_config
    cfg = alembic_config()
    command.downgrade(cfg, "0010_1")
    with owner_engine().connect() as c:
        assert c.execute(text("select to_regclass('workflow_runs')")).scalar() is None
    command.upgrade(cfg, "head")
    with owner_engine().connect() as c:
        assert c.execute(text("select to_regclass('workflow_runs')")).scalar() is not None


def test_role_map():
    O, P, D, A, E, R, C = (Role(r) for r in ("owner", "producer", "director", "artist", "editor", "reviewer",  # noqa: E741
                                              "client"))
    assert PERMISSIONS["workflows.manage"] == {O, P}
    assert PERMISSIONS["workflows.run"] == {O, P, D}
    assert "workflows.manage" in permissions_of("producer") and "workflows.run" in permissions_of("director")
    assert not allows(A, "workflows.run") and not allows(D, "workflows.manage") and not allows(C, "workflows.run")
