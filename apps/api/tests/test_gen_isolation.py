# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core 1.1: row-level security on every generation tenant table (the foundations isolation
test, extended to 0006_1 and 0006_2), the global tables read-only to the app role, the shots FK, and
project_usage defaults."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from studio.db import app_engine, owner_engine, tenant_session
from studio.generation.models import GEN_TENANT_MODELS


def seed(company_id: str) -> dict:
    """One row in every generation tenant table for a company, written as the owner (bypasses RLS)."""
    with owner_engine().begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        org = q("select id from organisations where company_id = :c")
        project = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        media = q("insert into assets (company_id, project_id, key, filename, content_type, size, sha256) "
                  "values (:c, :p, 'k', 'f.png', 'image/png', 1, 'x') returning id", p=project)
        shot = q("insert into shots (company_id, project_id, code) values (:c, :p, '1A') returning id", p=project)
        q("insert into provider_accounts (company_id, provider_id) values (:c, 'mock')")
        q("insert into model_settings (company_id, step, model_id) values (:c, 'keyframe_draft', 'mock:image')")
        q("insert into model_licences (company_id, model_id, research_only) values (:c, 'mock:image', true)")
        q("insert into comfy_workflows (company_id, name, label, kind, operation, graph, bindings) "
          "values (:c, 'house', 'House', 'image', 'image.generate', '{}', '{}')")
        quote = q("insert into quotes (company_id, project_id, purpose, request) "
                  "values (:c, :p, 'keyframe', '{}') returning id", p=project)
        run = q("insert into generation_runs (company_id, project_id, provider_id, model_id, operation) "
                "values (:c, :p, 'mock', 'mock:image', 'image.generate') returning id", p=project)
        kf = q("insert into keyframes (company_id, project_id, shot_id, model_id, provider_id, quote_id, run_id, "
               "media_id) values (:c, :p, :s, 'mock:image', 'mock', :q, :r, :m) returning id",
               p=project, s=shot, q=quote, r=run, m=media)
        q("insert into shot_references (company_id, shot_id, source_kind, keyframe_id, media_id) "
          "values (:c, :s, 'keyframe', :k, :m)", s=shot, k=kf, m=media)
        q("update shots set chosen_keyframe_id = :k where id = :s", k=kf, s=shot)
    return {"org": org, "project": project, "shot": shot, "keyframe": kf, "media": media}


@pytest.fixture
def two(database, person, other):
    return person.company_id, other.company_id, seed(person.company_id), seed(other.company_id)


def test_every_generation_table_is_isolated(two):
    a, b, _, _ = two
    names = {m.__tablename__ for m in GEN_TENANT_MODELS}
    assert {"keyframes", "shot_references", "quotes", "generation_runs", "provider_accounts"} <= names
    with tenant_session(a) as db:
        for t in sorted(names):
            got = set(db.execute(text(f"select distinct company_id::text from {t}")).scalars())
            assert got == {a}, t
    with app_engine().connect() as c:
        for t in sorted(names):
            assert c.execute(text(f"select count(*) from {t}")).scalar() == 0, t  # no company set: nothing


def test_cross_tenant_writes_rejected(two):
    a, b, _, rows_b = two
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(a) as db:
            db.execute(text("insert into keyframes (company_id, project_id, shot_id, model_id, provider_id) "
                            "values (:b, :p, :s, 'm', 'mock')"), {"b": b, "p": rows_b["project"], "s": rows_b["shot"]})
    with tenant_session(a) as db:
        assert db.execute(text("update keyframes set needs_look = true where id = :k"),
                          {"k": rows_b["keyframe"]}).rowcount == 0
        assert db.execute(text("delete from shot_references where shot_id = :s"), {"s": rows_b["shot"]}).rowcount == 0


def test_keyframe_cannot_point_at_another_companys_shot(two):
    a, _, rows_a, rows_b = two
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("insert into keyframes (company_id, project_id, shot_id, model_id, provider_id) "
                            "values (:a, :p, :s, 'm', 'mock')"), {"a": a, "p": rows_a["project"], "s": rows_b["shot"]})


def test_app_role_cannot_delete_keyframes_or_write_global_tables(two):
    a, _, rows_a, _ = two
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_session(a) as db:
            db.execute(text("delete from keyframes where id = :k"), {"k": rows_a["keyframe"]})
    for sql in ("insert into model_catalog (model_id, provider_id, label, kind) values ('x:y', 'x', 'X', 'image')",
                "delete from preset_entries"):
        with pytest.raises(DBAPIError, match="permission denied"):
            with tenant_session(a) as db:
                db.execute(text(sql))


def test_chosen_keyframe_fk_and_project_usage_default(two):
    a, _, rows_a, _ = two
    with pytest.raises(DBAPIError, match="shots_chosen_keyframe_fk"):
        with owner_engine().begin() as c:
            c.execute(text("update shots set chosen_keyframe_id = gen_random_uuid() where id = :s"),
                      {"s": rows_a["shot"]})
    with tenant_session(a) as db:
        assert db.execute(text("select intended_use from project_usage where project_id = :p"),
                          {"p": rows_a["project"]}).scalar() == "private"
