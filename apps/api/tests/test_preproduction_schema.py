# SPDX-License-Identifier: AGPL-3.0-or-later
"""1.1: migration 0005_1 runs both ways, and the foundations isolation checks hold for every new table
(one row per tenant in each, written as the owner; the app role sees only its own company's rows)."""
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from conftest import alembic_config
from studio.db import app_engine, tenant_session
from studio.preproduction.models import TENANT_MODELS as PRE
from studio.references.models import TENANT_MODELS as REF

NEW = [m.__tablename__ for m in PRE + REF]


def seed(owner, company_id: str) -> dict:
    ids = {}
    with owner.begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        org = q("select id from organisations where company_id = :c")
        user = q("select user_id from memberships where company_id = :c limit 1")
        p = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        media = q("insert into assets (company_id, project_id, key, filename, content_type, size, sha256) "
                  "values (:c, :p, 'k', 'a.wav', 'audio/wav', 1, 'x') returning id", p=p)
        asset = q("insert into library_assets (company_id, project_id, kind, name) "
                  "values (:c, :p, 'character', 'Nell') returning id", p=p)
        q("insert into project_assets (company_id, project_id, asset_id) values (:c, :p, :a)", p=p, a=asset)
        scene = q("insert into breakdown_elements (company_id, project_id, kind, key) "
                  "values (:c, :p, 'scene', '1') returning id", p=p)
        lock = q("insert into character_locks (company_id, asset_id, n, descriptor) "
                 "values (:c, :a, 1, 'Forty, coal dust in her hands') returning id", a=asset)
        q("insert into lock_tests (company_id, lock_id, idx, purpose) values (:c, :l, 1, 'front')", l=lock)
        shot = q("insert into shots (company_id, project_id, scene_element_id, code) "
                 "values (:c, :p, :s, '1A') returning id", p=p, s=scene)
        q("insert into shot_revisions (company_id, shot_id, reason, by) values (:c, :s, 'create', :u)", s=shot, u=user)
        track = q("insert into music_tracks (company_id, project_id, media_id) values (:c, :p, :m) returning id",
                  p=p, m=media)
        run = q("insert into research_runs (company_id, project_id, asset_id) values (:c, :p, :a) returning id",
                p=p, a=asset)
        ref = q("insert into reference_images (company_id, project_id, origin, research_run_id) "
                "values (:c, :p, 'research', :r) returning id", p=p, r=run)
        q("insert into reference_links (company_id, reference_id, target_kind, target_id) "
          "values (:c, :r, 'shot', :s)", r=ref, s=shot)
        ids.update(project=p, asset=asset, lock=lock, shot=shot, track=track, ref=ref)
    return ids


@pytest.fixture
def two(database, person, other):
    a, b = person.company_id, other.company_id
    return a, b, seed(database, a), seed(database, b)


def test_every_new_table_has_row_level_security(database):
    with database.connect() as c:
        rls = dict(c.execute(text("select tablename, rowsecurity from pg_tables where schemaname = 'public'")).all())
    assert {t: rls.get(t) for t in NEW} == {t: True for t in NEW}


def test_company_sees_only_its_own_rows_in_every_new_table(two):
    a, b, _, _ = two
    with tenant_session(a) as db:
        for t in NEW:
            got = set(db.execute(text(f"select distinct company_id::text from {t}")).scalars())
            assert got == {a}, t
    with app_engine().connect() as c:
        for t in NEW:
            assert c.execute(text(f"select count(*) from {t}")).scalar() == 0, t


def test_cross_tenant_writes_are_refused(two):
    a, b, rows_a, rows_b = two
    with tenant_session(a) as db:
        assert db.execute(text("update shots set action = 'x' where id = :s"), {"s": rows_b["shot"]}).rowcount == 0
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(a) as db:
            db.execute(text("insert into library_assets (company_id, kind, name) values (:b, 'prop', 'Lamp')"),
                       {"b": b})


def test_append_only_history(two):
    a, _, rows, _ = two
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("update shot_revisions set reason = 'edit'"))
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("update character_locks set descriptor = 'changed'"))
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("delete from shots"))
    with tenant_session(a) as db:  # a lock's state may change
        assert db.execute(text("update character_locks set state = 'held', held_at = now() where id = :l"),
                          {"l": rows["lock"]}).rowcount == 1


def test_one_held_lock_and_one_running_research_per_asset(two):
    a, _, rows, _ = two
    with pytest.raises(DBAPIError, match="research_runs_one_running"):
        with tenant_session(a) as db:
            db.execute(text("insert into research_runs (company_id, project_id, asset_id) values (:c, :p, :a)"),
                       {"c": a, "p": rows["project"], "a": rows["asset"]})


def test_state_needs_a_base_asset(two):
    a, _, rows, _ = two
    with pytest.raises(DBAPIError, match="check"):
        with tenant_session(a) as db:
            db.execute(text("insert into library_assets (company_id, kind, name, state) "
                            "values (:c, 'character', 'Nell', 'wet')"), {"c": a})
    with tenant_session(a) as db:
        db.execute(text("insert into library_assets (company_id, project_id, kind, name, state, base_asset_id) "
                        "values (:c, :p, 'character', 'Nell', 'wet', :b)"),
                   {"c": a, "p": rows["project"], "b": rows["asset"]})


def test_downgrade_one_and_upgrade_again(database):
    cfg = alembic_config()
    command.downgrade(cfg, "0005_1-1")  # to just below this change (and anything stacked on it)
    with database.connect() as c:
        tables = set(c.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars())
        cols = set(c.execute(text("select column_name from information_schema.columns "
                                  "where table_name = 'projects'")).scalars())
    assert not tables & set(NEW) and "beat_grid_track_id" not in cols
    command.upgrade(cfg, "head")
    with database.connect() as c:
        tables = set(c.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars())
    assert set(NEW) <= tables
