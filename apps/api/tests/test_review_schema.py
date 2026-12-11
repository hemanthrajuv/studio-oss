# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval 1.1: the foundations isolation test extended to every review table, append-only
verdicts for the app role, and the token lookup functions."""
import hashlib

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from studio.db import app_engine, owner_engine, tenant_session
from studio.review.models import REVIEW_TENANT_MODELS


def seed(company_id: str) -> dict:
    """One row in every review table for a company, written as the owner (bypasses RLS)."""
    with owner_engine().begin() as c:
        def q(sql, **kw):
            r = c.execute(text(sql), {"c": company_id, **kw})
            return r.scalar() if r.returns_rows else None
        org = q("select id from organisations where company_id = :c")
        user = q("select user_id from memberships where company_id = :c limit 1")
        p = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        subject = q("select gen_random_uuid()")
        v = q("insert into review_verdicts (company_id, project_id, subject_kind, subject_id, verdict, reason_code, "
              "by_user_id) values (:c, :p, 'keyframe', :s, 'rejected', 'looks_at_lens', :u) returning id",
              p=p, s=subject, u=user)
        q("insert into review_flags (company_id, project_id, verdict_id, subject_kind, subject_id, reason_code) "
          "values (:c, :p, :v, 'keyframe', :s, 'looks_at_lens')", p=p, v=v, s=subject)
        q("insert into review_marks (company_id, project_id, subject_kind, subject_id, because_kind, because_id) "
          "values (:c, :p, 'take', gen_random_uuid(), 'keyframe', :s)", p=p, s=subject)
        q("insert into review_gate_rules (company_id, project_id, gate) values (:c, :p, 'keyframe_before_animate')",
          p=p)
        d = q("insert into client_deliverables (company_id, project_id, title) values (:c, :p, 'D') returning id", p=p)
        r = q("insert into client_rounds (company_id, project_id, deliverable_id, number) values (:c, :p, :d, 1) "
              "returning id", p=p, d=d)
        q("update client_deliverables set current_round_id = :r where id = :d", r=r, d=d)
        tok = hashlib.sha256(f"link-{company_id}".encode()).digest()
        link = q("insert into client_links (company_id, project_id, deliverable_id, token_hash, expires_at) "
                 "values (:c, :p, :d, :h, now() + interval '1 day') returning id", p=p, d=d, h=tok)
        sh = hashlib.sha256(f"session-{company_id}".encode()).digest()
        s = q("insert into client_link_sessions (company_id, project_id, link_id, display_name, session_hash) "
              "values (:c, :p, :l, 'Client', :h) returning id", p=p, l=link, h=sh)
        q("insert into review_comments (company_id, project_id, subject_kind, subject_id, body, author_link_session_id, "
          "client_round_id) values (:c, :p, 'keyframe', :s, 'hi', :ls, :r)", p=p, s=subject, ls=s, r=r)
        q("insert into auto_checks (company_id, project_id, subject_kind, subject_id, rubric_key, rubric_version) "
          "values (:c, :p, 'keyframe', :s, 'keyframe-basics', 1)", p=p, s=subject)
        q("insert into project_review_settings (company_id, project_id) values (:c, :p)", p=p)
    return {"project": p, "verdict": v, "link": link, "token_hash": tok, "session": s, "session_hash": sh}


@pytest.fixture
def two(database, person, other):
    return person.company_id, other.company_id, seed(person.company_id), seed(other.company_id)


def test_every_review_table_is_isolated(two):
    a, b, _, _ = two
    names = {m.__tablename__ for m in REVIEW_TENANT_MODELS}
    assert len(names) == 11
    with tenant_session(a) as db:
        for t in sorted(names):
            assert set(db.execute(text(f"select distinct company_id::text from {t}")).scalars()) == {a}, t
    with app_engine().connect() as c:
        for t in sorted(names):
            assert c.execute(text(f"select count(*) from {t}")).scalar() == 0, t


def test_cross_tenant_writes_rejected(two):
    a, b, _, rows_b = two
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(a) as db:
            db.execute(text("insert into review_gate_rules (company_id, project_id, gate) "
                            "values (:b, :p, 'keyframe_before_animate')"), {"b": b, "p": rows_b["project"]})
    with tenant_session(a) as db:
        assert db.execute(text("update client_links set revoked_at = now() where id = :l"),
                          {"l": rows_b["link"]}).rowcount == 0


def test_verdicts_are_append_only_for_the_app_role(two):
    a, _, rows_a, _ = two
    for sql in ("update review_verdicts set note = 'x' where id = :v", "delete from review_verdicts where id = :v"):
        with pytest.raises(DBAPIError, match="permission denied"):
            with tenant_session(a) as db:
                db.execute(text(sql), {"v": rows_a["verdict"]})


def test_other_needs_a_note_in_the_database(two):
    a, _, rows_a, _ = two
    with pytest.raises(DBAPIError, match="check"):
        with tenant_session(a) as db:
            db.execute(text("insert into review_verdicts (company_id, project_id, subject_kind, subject_id, verdict, "
                            "reason_code) values (:a, :p, 'take', gen_random_uuid(), 'rejected', 'other')"),
                       {"a": a, "p": rows_a["project"]})


def test_token_functions_find_the_row_without_a_company(two):
    a, b, rows_a, rows_b = two
    with app_engine().connect() as c:
        row = c.execute(text("select id, company_id from client_link_by_token_hash(:h)"),
                        {"h": rows_b["token_hash"]}).one()
        assert (str(row.id), str(row.company_id)) == (str(rows_b["link"]), b)
        row = c.execute(text("select id, company_id from client_link_session_by_hash(:h)"),
                        {"h": rows_a["session_hash"]}).one()
        assert (str(row.id), str(row.company_id)) == (str(rows_a["session"]), a)
        assert c.execute(text("select count(*) from client_link_by_token_hash(:h)"),
                         {"h": b"\x00" * 32}).scalar() == 0
