# SPDX-License-Identifier: AGPL-3.0-or-later
"""takes-and-edits 1.1: row-level security on every new tenant table (the isolation test extended to
0007_1), the app role's grants, and the new foreign keys and columns."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from studio.db import app_engine, owner_engine, tenant_session
from studio.takes.models import TAKES_TENANT_MODELS


def seed(company_id: str) -> dict:
    """One row in every takes-and-edits tenant table for a company, written as the owner (bypasses RLS)."""
    with owner_engine().begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        org = q("select id from organisations where company_id = :c")
        project = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        media = q("insert into assets (company_id, project_id, key, filename, content_type, size, sha256) "
                  "values (:c, :p, 'k', 'f.mp4', 'video/mp4', 1, 'x') returning id", p=project)
        shot = q("insert into shots (company_id, project_id, code) values (:c, :p, '12B') returning id", p=project)
        kf = q("insert into keyframes (company_id, project_id, shot_id, model_id, provider_id) "
               "values (:c, :p, :s, 'mock:image', 'mock') returning id", p=project, s=shot)
        char = q("insert into library_assets (company_id, project_id, kind, name) "
                 "values (:c, :p, 'character', 'Mara') returning id", p=project)
        pair = q("insert into take_pairs (company_id, project_id, shot_id, keyframe_id, pair_type) "
                 "values (:c, :p, :s, :k, 'selects') returning id", p=project, s=shot, k=kf)
        take = q("insert into takes (company_id, project_id, shot_id, pair_id, slot, keyframe_id, media_id, "
                 "model_id, provider_id) values (:c, :p, :s, :pr, 'A', :k, :m, 'mock:video', 'mock') returning id",
                 p=project, s=shot, pr=pair, k=kf, m=media)
        derived = q("insert into takes (company_id, project_id, shot_id, relation, parent_take_id, keyframe_id, "
                    "model_id, provider_id, ops) values (:c, :p, :s, 'retrim', :t, :k, 'ffmpeg', 'local-ffmpeg', "
                    "'{\"in_s\": 0.8, \"out_s\": 3.2}') returning id", p=project, s=shot, t=take, k=kf)
        q("insert into take_selects (company_id, pair_id, idx, take_id, in_s, out_s) values (:c, :pr, 0, :t, 0, 1.5)",
          pr=pair, t=take)
        be = q("insert into batch_edits (company_id, project_id, instruction, model_id, item_count) "
               "values (:c, :p, 'logo on the jacket', 'mock:image', 2) returning id", p=project)
        voice = q("insert into voices (company_id, project_id, character_asset_id, description) "
                  "values (:c, :p, :a, 'low and dry') returning id", p=project, a=char)
        line = q("insert into voice_lines (company_id, project_id, character_asset_id, text) "
                 "values (:c, :p, :a, 'Not tonight.') returning id", p=project, a=char)
        q("insert into audio_clips (company_id, project_id, kind, voice_id, line_id, model_id, provider_id) "
          "values (:c, :p, 'voice', :v, :l, 'mock:audio', 'mock')", p=project, v=voice, l=line)
        q("insert into blocking_runs (company_id, project_id, shot_id, n, script) values (:c, :p, :s, 1, 'import bpy')",
          p=project, s=shot)
        q("insert into vendor_prices (company_id, provider_id, model_id, unit, unit_price) "
          "values (:c, 'fal', 'fal-ai/x', 'second', 0.05)")
        q("update shots set chosen_take_id = :t, saved_by = '[\"retrim\"]', insert_for_take_id = :t where id = :s",
          t=derived, s=shot)
        q("update keyframes set source_take_id = :t, batch_edit_id = :b where id = :k", t=take, b=be, k=kf)
    return {"project": project, "shot": shot, "keyframe": kf, "take": take, "derived": derived, "pair": pair}


@pytest.fixture
def two(database, person, other):
    return person.company_id, other.company_id, seed(person.company_id), seed(other.company_id)


def test_every_takes_table_is_isolated(two):
    a, b, _, _ = two
    names = {m.__tablename__ for m in TAKES_TENANT_MODELS}
    assert names == {"take_pairs", "takes", "take_selects", "batch_edits", "voices", "voice_lines",
                     "audio_clips", "blocking_runs", "vendor_prices"}
    with tenant_session(a) as db:
        for t in sorted(names):
            got = set(db.execute(text(f"select distinct company_id::text from {t}")).scalars())
            assert got == {a}, t
    with app_engine().connect() as c:
        for t in sorted(names):
            assert c.execute(text(f"select count(*) from {t}")).scalar() == 0, t  # no company set: nothing


def test_cross_tenant_writes_rejected(two):
    a, b, _, rows_b = two
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("insert into blocking_runs (company_id, project_id, shot_id, n) values (:b, :p, :s, 9)"),
                       {"b": b, "p": rows_b["project"], "s": rows_b["shot"]})
            db.flush()
    with tenant_session(a) as db:
        n = db.execute(text("update takes set error = 'x' where id = :t"), {"t": rows_b["take"]}).rowcount
        assert n == 0


def test_take_cannot_point_at_another_companys_shot(two):
    a, b, rows_a, rows_b = two
    with pytest.raises(DBAPIError):
        with owner_engine().begin() as c:
            c.execute(text("insert into takes (company_id, project_id, shot_id, model_id, provider_id, relation) "
                           "values (:a, :p, :s, 'm', 'p', 'reroll')"),
                      {"a": a, "p": rows_a["project"], "s": rows_b["shot"]})


def test_app_role_cannot_delete_takes_but_may_clear_selects(two):
    a, _, rows_a, _ = two
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("delete from takes where id = :t"), {"t": rows_a["derived"]})
    with tenant_session(a) as db:
        assert db.execute(text("delete from take_selects where pair_id = :p"), {"p": rows_a["pair"]}).rowcount == 1


def test_derived_takes_need_a_parent_and_pair_takes_a_slot(two):
    a, _, rows_a, _ = two
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("insert into takes (company_id, project_id, shot_id, relation, model_id, provider_id) "
                            "values (:a, :p, :s, 'flip', 'ffmpeg', 'local-ffmpeg')"),
                       {"a": a, "p": rows_a["project"], "s": rows_a["shot"]})
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("insert into takes (company_id, project_id, shot_id, relation, model_id, provider_id) "
                            "values (:a, :p, :s, 'pair', 'm', 'p')"),
                       {"a": a, "p": rows_a["project"], "s": rows_a["shot"]})


def test_new_columns_and_chosen_take_fk(two):
    a, _, rows_a, _ = two
    with tenant_session(a) as db:
        row = db.execute(text("select chosen_take_id, saved_by, reroll_count, insert_for_take_id from shots "
                              "where id = :s"), {"s": rows_a["shot"]}).one()
        assert row.chosen_take_id == rows_a["derived"] and row.saved_by == ["retrim"] and row.reroll_count == 0
        assert db.execute(text("select one_sided_features from character_locks limit 0")).all() == []
        with pytest.raises(DBAPIError):
            db.execute(text("update shots set chosen_take_id = gen_random_uuid() where id = :s"), {"s": rows_a["shot"]})
