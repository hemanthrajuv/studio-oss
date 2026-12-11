# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 1.2: row-level security on every new tenant table (migration 0014_1), the app role's
grants (timeline versions are append-only), `takes.relation` accepts `upscale`, and the role map."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from studio.db import app_engine, owner_engine, tenant_session
from studio.edit import perms  # noqa: F401 - registers the permissions
from studio.edit.models import EDIT_TENANT_MODELS
from studio.people.permissions import PERMISSIONS, Role, allows


def seed(company_id: str) -> dict:
    """One row in every edit-and-delivery tenant table for a company, written as the owner (bypasses RLS)."""
    with owner_engine().begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        org = q("select id from organisations where company_id = :c")
        project = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        media = q("insert into assets (company_id, project_id, key, filename, content_type, size, sha256) "
                  "values (:c, :p, 'k', 'f.mp4', 'video/mp4', 1, 'x') returning id", p=project)
        shot = q("insert into shots (company_id, project_id, code) values (:c, :p, '12C') returning id", p=project)
        take = q("insert into takes (company_id, project_id, shot_id, relation, media_id, model_id, provider_id) "
                 "values (:c, :p, :s, 'reroll', :m, 'mock:video', 'mock') returning id", p=project, s=shot, m=media)
        up = q("insert into takes (company_id, project_id, shot_id, relation, parent_take_id, model_id, provider_id) "
               "values (:c, :p, :s, 'upscale', :t, 'mock:video', 'mock') returning id", p=project, s=shot, t=take)
        tl = q("insert into timelines (company_id, project_id) values (:c, :p) returning id", p=project)
        tv = q("insert into timeline_versions (company_id, timeline_id, version, doc) "
               "values (:c, :t, 1, '{}') returning id", t=tl)
        q("insert into media_proxies (company_id, asset_id, kind, asset_ref, fps, duration_frames) "
          "values (:c, :m, 'proxy540', :m, 24, 72)", m=media)
        r = q("insert into renders (company_id, project_id, timeline_id, timeline_version_id, version, purpose) "
              "values (:c, :p, :t, :v, 1, 'master') returning id", p=project, t=tl, v=tv)
        q("insert into delivery_presets (company_id, key, name, settings) values (:c, 'client_x', 'Client X 4:5', '{}')")
        d = q("insert into deliveries (company_id, project_id, timeline_id, timeline_version_id, version) "
              "values (:c, :p, :t, :v, 1) returning id", p=project, t=tl, v=tv)
        q("insert into delivery_outputs (company_id, delivery_id, preset_key, preset, render_id) "
          "values (:c, :d, 'youtube_1080', '{}', :r)", d=d, r=r)
        q("insert into delivery_check_items (company_id, delivery_id, key, kind) values (:c, :d, 'credits_checked', 'manual')",
          d=d)
        q("insert into clip_upscales (company_id, project_id, timeline_id, timeline_clip_id, take_id, take_version, "
          "provider, model, factor, result_take_id) values (:c, :p, :t, 'c1', :k, 1, 'mock', 'mock:video', 2, :u)",
          p=project, t=tl, k=take, u=up)
    return {"project": project, "timeline": tl, "version": tv}


@pytest.fixture
def two(database, person, other):
    return person.company_id, other.company_id, seed(person.company_id), seed(other.company_id)


def test_every_edit_table_is_isolated(two):
    a, b, _, _ = two
    names = {m.__tablename__ for m in EDIT_TENANT_MODELS}
    assert names == {"timelines", "timeline_versions", "media_proxies", "renders", "delivery_presets", "deliveries",
                     "delivery_outputs", "delivery_check_items", "clip_upscales"}
    with tenant_session(a) as db:
        for table in sorted(names):
            got = set(db.execute(text(f"select distinct company_id::text from {table}")).scalars())
            assert got == {a}, table
    with app_engine().connect() as c:
        for table in sorted(names):
            assert c.execute(text(f"select count(*) from {table}")).scalar() == 0, table


def test_cross_tenant_insert_is_refused(two):
    a, b, _, rows_b = two
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("insert into timelines (company_id, project_id, name) values (:b, :p, 'x')"),
                       {"b": b, "p": rows_b["project"]})


def test_timeline_versions_are_append_only(two):
    a, _, rows, _ = two
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("update timeline_versions set note = 'x' where id = :v"), {"v": rows["version"]})
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("delete from timeline_versions where id = :v"), {"v": rows["version"]})


def test_upscale_take_needs_its_original(two):
    a, _, rows, _ = two
    with pytest.raises(DBAPIError):
        with tenant_session(a) as db:
            db.execute(text("insert into takes (company_id, project_id, shot_id, relation, model_id, provider_id) "
                            "select company_id, project_id, shot_id, 'upscale', 'm', 'p' from takes limit 1"))


def test_role_map():
    O, P, D, A, E, R, C = (Role(r) for r in ("owner", "producer", "director", "artist", "editor", "reviewer",  # noqa: E741
                                              "client"))
    assert PERMISSIONS["timeline.edit"] == {O, P, D, E}
    assert PERMISSIONS["delivery.manage"] == {O, P, E}
    assert PERMISSIONS["delivery.presets"] == {O, P}
    assert not allows(R, "timeline.edit") and not allows(A, "delivery.manage") and not allows(C, "delivery.presets")
