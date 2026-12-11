# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 1.1: migration 0010_1. RLS on every new tenant table, variant/monitor columns on eval runs,
arena votes and labels append-only, and the migration downgrades and upgrades cleanly."""
import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from conftest import alembic_config
from studio.arena.models import ARENA_TENANT_MODELS
from studio.db import app_engine, owner_engine, tenant_session
from studio.evals.models import EVALS_TENANT_MODELS

TENANT = {"eval_monitors", "eval_settings", "company_judges", "label_tasks", "label_items", "labels",
          "calibrations", "arena_pools", "arena_contenders", "arena_battles", "arena_votes", "arena_ratings"}


def seed(company_id: str) -> dict:
    """One row in every new tenant table for a company, written as the owner (bypasses RLS)."""
    with owner_engine().begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        org = q("select id from organisations where company_id = :c")
        user = q("select user_id from memberships where company_id = :c limit 1")
        project = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        v = str(uuid.uuid4())
        run = q("insert into eval_runs (company_id, project_id, prompt_key, rubric_version_id, eval_set_ref, mode, "
                "variants) values (:c, :p, 'keyframe.still', :v, 'library:x', 'variants', "
                "'[{\"key\": \"a\"}, {\"key\": \"b\"}]') returning id", p=project, v=v)
        q("insert into eval_results (company_id, run_id, case_id, variant) values (:c, :r, 'x', 'model-a')", r=run)
        mon = q("insert into eval_monitors (company_id, project_id, prompt_key, eval_set_ref, rubric_version_id, "
                "model, cadence, monthly_budget_usd) values (:c, :p, 'keyframe.still', 'library:x', :v, 'mock:image', "
                "'weekly', 10) returning id", p=project, v=v)
        q("update eval_runs set monitor_id = :m where id = :r", m=mon, r=run)
        q("insert into eval_settings (company_id) values (:c)")
        q("insert into company_judges (company_id, judge_model, judge_prompt_version, rubric_key, rubric_version_id, "
          "rubric_label) values (:c, 'm', '1', 'keyframe-basics', :v, '2')", v=v)
        task = q("insert into label_tasks (company_id, judge_ref, rubric_version_id) values (:c, 'x', :v) returning id",
                 v=v)
        item = q("insert into label_items (company_id, task_id, project_id, position, output_ref, judge_result) "
                 "values (:c, :t, :p, 1, '{}', '{}') returning id", t=task, p=project)
        q("insert into labels (company_id, item_id, labeller_id, overall) values (:c, :i, :u, true)", i=item, u=user)
        q("insert into calibrations (company_id, judge_ref, n, status) values (:c, 'x', 1, 'provisional')")
        pool = q("insert into arena_pools (company_id, project_id, subject_kind, subject_ref, title, source, "
                 "source_ref) values (:c, :p, 'prompt', 'keyframe.still', 't', 'eval_run', 'r') returning id",
                 p=project)
        a = q("insert into arena_contenders (company_id, pool_id, ref_kind, ref_id, display_name) "
              "values (:c, :p, 'prompt_version', 'a', 'v1') returning id", p=pool)
        b = q("insert into arena_contenders (company_id, pool_id, ref_kind, ref_id, display_name) "
              "values (:c, :p, 'prompt_version', 'b', 'v2') returning id", p=pool)
        battle = q("insert into arena_battles (company_id, pool_id, a_contender_id, b_contender_id, a_output, "
                   "b_output) values (:c, :p, :a, :b, '{}', '{}') returning id", p=pool, a=a, b=b)
        vote = q("insert into arena_votes (company_id, battle_id, voter_id, shown_left, choice) "
                 "values (:c, :b, :u, 'a', 'a') returning id", b=battle, u=user)
        q("insert into arena_ratings (company_id, pool_id, contender_id, rating, ci_low, ci_high) "
          "values (:c, :p, :a, 1000, 900, 1100)", p=pool, a=a)
    return {"vote": vote, "battle": battle, "label_item": item, "user": user, "run": run}


@pytest.fixture
def two(database, person, other):
    return person.company_id, other.company_id, seed(person.company_id), seed(other.company_id)


def test_models_cover_the_tenant_tables():
    assert {m.__tablename__ for m in EVALS_TENANT_MODELS + ARENA_TENANT_MODELS} == TENANT


def test_every_new_table_is_isolated(two):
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
            db.execute(text("insert into eval_settings (company_id) values (:b)"), {"b": b})


def test_an_arena_vote_cannot_be_changed_or_deleted(two):
    a, _, rows, _ = two
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("update arena_votes set choice = 'b' where id = :v"), {"v": rows["vote"]})
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("delete from arena_votes where id = :v"), {"v": rows["vote"]})
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("update labels set overall = false"))
    with pytest.raises(DBAPIError, match="duplicate key"):  # one vote per voter per battle
        with tenant_session(a) as db:
            db.execute(text("insert into arena_votes (company_id, battle_id, voter_id, shown_left, choice) "
                            "values (:c, :b, :u, 'a', 'b')"), {"c": a, "b": rows["battle"], "u": rows["user"]})


def test_both_bad_needs_a_reason(two):
    a, _, rows, _ = two
    with owner_engine().begin() as c:
        voter = c.execute(text("insert into users (email, name, password_hash) values (:e, 'V', 'x') returning id"),
                          {"e": f"v{uuid.uuid4().hex[:6]}@example.com"}).scalar()
    with pytest.raises(DBAPIError, match="check"):
        with tenant_session(a) as db:
            db.execute(text("insert into arena_votes (company_id, battle_id, voter_id, shown_left, choice) "
                            "values (:c, :b, :u, 'a', 'both_bad')"), {"c": a, "b": rows["battle"], "u": voter})


def test_eval_results_take_any_variant_key(two):
    a, _, rows, _ = two
    with tenant_session(a) as db:
        db.execute(text("insert into eval_results (company_id, run_id, case_id, variant) values (:c, :r, 'y', "
                        "'claude/v7')"), {"c": a, "r": rows["run"]})
        assert db.execute(text("select mode from eval_runs where id = :r"), {"r": rows["run"]}).scalar() == "variants"


def test_downgrade_and_upgrade(database):
    cfg = alembic_config()
    command.downgrade(cfg, "0012_1")
    with database.connect() as c:
        have = set(c.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars())
        cols = set(c.execute(text("select column_name from information_schema.columns "
                                  "where table_name = 'eval_runs'")).scalars())
    assert not (have & TENANT) and "mode" not in cols
    command.upgrade(cfg, "head")
    with database.connect() as c:
        have = set(c.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars())
    assert TENANT <= have


def test_cluster_view_is_tenant_scoped(two):
    a, b, rows_a, rows_b = two
    with owner_engine().begin() as c:
        for co, rows in ((a, rows_a), (b, rows_b)):
            c.execute(text("update arena_battles set a_output = '{\"prompt_key\": \"keyframe.still\"}', "
                           "b_output = '{\"prompt_key\": \"keyframe.still\"}' where id = :b"), {"b": rows["battle"]})
            voter = c.execute(text("insert into users (email, name, password_hash) values (:e, 'V', 'x') "
                                   "returning id"), {"e": f"v{uuid.uuid4().hex[:6]}@example.com"}).scalar()
            c.execute(text("insert into arena_votes (company_id, battle_id, voter_id, shown_left, choice, reason_code) "
                           "values (:c, :b, :u, 'a', 'both_bad', 'gaze')"), {"c": co, "b": rows["battle"], "u": voter})
    with tenant_session(a) as db:
        got = db.execute(text("select company_id::text, prompt_key, reason_code from arena_cluster_votes")).all()
    assert got == [(a, "keyframe.still", "gaze")]  # one row per distinct prompt key, only A's
