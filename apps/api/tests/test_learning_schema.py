# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 1.1: migration 0009_1. RLS on every learning tenant table, immutable company versions,
append-only promotions, the craft index read-only to the app role, and no shipped prompt text in Postgres."""
import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from conftest import alembic_config
from studio.db import app_engine, owner_engine, tenant_session
from studio.learning.models import LEARNING_TENANT_MODELS

TENANT = {"traces", "trace_spans", "company_prompts", "company_prompt_versions", "prompt_promotions",
          "rejection_clusters", "company_rubrics", "company_rubric_versions", "eval_sets", "eval_cases",
          "eval_runs", "eval_results"}


def seed(company_id: str) -> dict:
    """One row in every learning tenant table for a company, written as the owner (bypasses RLS)."""
    with owner_engine().begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        org = q("select id from organisations where company_id = :c")
        project = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        trace = q("insert into traces (company_id, project_id, kind) values (:c, :p, 'demo') returning id", p=project)
        q("insert into trace_spans (company_id, trace_id, kind, name) values (:c, :t, 'step', 's')", t=trace)
        lib_v = str(uuid.uuid4())
        q("insert into company_prompts (company_id, prompt_key, live_version_id, live_origin) "
          "values (:c, 'keyframe.still', :v, 'library')", v=lib_v)
        ver = q("insert into company_prompt_versions (company_id, prompt_key, base_version_id, label, text, source) "
                "values (:c, 'keyframe.still', :v, '1.1', 'text', 'person') returning id", v=lib_v)
        q("insert into prompt_promotions (company_id, prompt_key, to_version_id, kind) "
          "values (:c, 'keyframe.still', :v, 'seed')", v=lib_v)
        q("insert into rejection_clusters (company_id, reason_code, prompt_key) values (:c, 'gaze', 'keyframe.still')")
        q("insert into company_rubrics (company_id, rubric_key, live_version_id, live_origin) "
          "values (:c, 'keyframe-basics', :v, 'library')", v=lib_v)
        q("insert into company_rubric_versions (company_id, rubric_key, label, criteria, pass_threshold) "
          "values (:c, 'keyframe-basics', '1.1', '[]', 0.7)")
        s = q("insert into eval_sets (company_id, name) values (:c, 'set') returning id")
        q("insert into eval_cases (company_id, set_id) values (:c, :s)", s=s)
        run = q("insert into eval_runs (company_id, prompt_key, candidate_version_id, live_version_id, "
                "rubric_version_id, eval_set_ref) values (:c, 'keyframe.still', :v, :v, :v, 'lib:x') returning id",
                v=lib_v)
        q("insert into eval_results (company_id, run_id, case_id, variant) values (:c, :r, 'x', 'live')", r=run)
    return {"project": project, "trace": trace, "version": ver}


@pytest.fixture
def two(database, person, other):
    return person.company_id, other.company_id, seed(person.company_id), seed(other.company_id)


def test_models_cover_the_tenant_tables():
    assert {m.__tablename__ for m in LEARNING_TENANT_MODELS} == TENANT


def test_every_learning_table_is_isolated(two):
    a, b, _, _ = two
    with tenant_session(a) as db:
        for t in sorted(TENANT):
            assert set(db.execute(text(f"select distinct company_id::text from {t}")).scalars()) == {a}, t
    with app_engine().connect() as c:
        for t in sorted(TENANT):
            assert c.execute(text(f"select count(*) from {t}")).scalar() == 0, t


def test_cross_tenant_insert_rejected(two):
    a, b, _, _ = two
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(a) as db:
            db.execute(text("insert into traces (company_id, kind) values (:b, 'x')"), {"b": b})


def test_company_version_text_cannot_change(two):
    a, _, rows_a, _ = two
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:  # the app role may only change status
            db.execute(text("update company_prompt_versions set text = 'new' where id = :v"), {"v": rows_a["version"]})
    with pytest.raises(DBAPIError, match="immutable"):
        with owner_engine().begin() as c:  # and not even the owner
            c.execute(text("update company_prompt_versions set text = 'new' where id = :v"), {"v": rows_a["version"]})
    with pytest.raises(DBAPIError, match="immutable"):
        with owner_engine().begin() as c:
            c.execute(text("update company_rubric_versions set criteria = '[{}]' where company_id = :c"), {"c": a})
    with tenant_session(a) as db:
        assert db.execute(text("update company_prompt_versions set status = 'retired' where id = :v"),
                          {"v": rows_a["version"]}).rowcount == 1


def test_promotions_are_append_only(two):
    a, _, _, _ = two
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("update prompt_promotions set kind = 'promote'"))
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("delete from prompt_promotions"))
    with pytest.raises(DBAPIError, match="append-only"):
        with owner_engine().begin() as c:
            c.execute(text("update prompt_promotions set kind = 'promote' where company_id = :c"), {"c": a})


def test_craft_index_is_read_only_to_the_app(two):
    a, _, _, _ = two
    pack = f"demo-{uuid.uuid4().hex[:8]}"  # the shared index also holds the repo packs: look only at this one
    with owner_engine().begin() as c:
        c.execute(text("insert into packs_installed (name, path, status) values (:p, '/x', 'ok')"), {"p": pack})
        c.execute(text("insert into pack_entries (pack, pack_version, entry_id, kind, title, licence, search_text) "
                       "values (:p, '1', 'gaze', 'note', 'Gaze', 'CC-BY-4.0', 'eyes off the lens')"), {"p": pack})
    try:
        with tenant_session(a) as db:
            assert db.execute(text("select entry_id from pack_entries where pack = :p and search @@ "
                                   "websearch_to_tsquery('english', 'lens')"), {"p": pack}).scalars().all() == ["gaze"]
        with pytest.raises(DBAPIError, match="permission denied"):
            with tenant_session(a) as db:
                db.execute(text("delete from pack_entries where pack = :p"), {"p": pack})
    finally:
        with owner_engine().begin() as c:
            c.execute(text("delete from packs_installed where name = :p"), {"p": pack})


def test_model_calls_record_prompt_version_and_no_shipped_text_in_postgres(database):
    with database.connect() as c:
        cols = set(c.execute(text("select column_name from information_schema.columns "
                                  "where table_name = 'model_calls'")).scalars())
        tables = set(c.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars())
    assert "prompt_version_id" in cols
    # shipped prompts, rubrics and eval cases live in library/library.sqlite, never in a Postgres table
    assert not tables & {"prompts", "prompt_versions", "rubrics", "rubric_versions", "library_prompts"}


def test_downgrade_and_upgrade_this_revision(database):
    from alembic.script import ScriptDirectory
    cfg = alembic_config()
    DOWN = ScriptDirectory.from_config(cfg).get_revision("0009_1").down_revision
    command.downgrade(cfg, DOWN)
    with database.connect() as c:
        assert c.execute(text("select to_regclass('traces')")).scalar() is None
    command.upgrade(cfg, "head")
    with database.connect() as c:
        rls = dict(c.execute(text("select tablename, rowsecurity from pg_tables where schemaname = 'public'")).all())
    assert all(rls[t] for t in TENANT)
    assert not rls["pack_entries"] and not rls["packs_installed"]
