# SPDX-License-Identifier: AGPL-3.0-or-later
"""The versioned-document engine (migration 0004 part 1 and studio/writing/docs.py).

Rules ported from prototype/server/films.py: append-only versions, based_on, approval history,
notes done by the next version, one round counter for script drafts and critiques, revision colours,
and the derived status."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from studio.db import tenant_session
from studio.writing import docs
from studio.writing.models import WritingSettings


@pytest.fixture
def film(person):
    """(company_id, project_id) of a project whose writing has been started."""
    p = person.project("The Count")
    company, project = uuid.UUID(person.company_id), uuid.UUID(p["id"])
    with tenant_session(company) as db:
        db.add(WritingSettings(project_id=project, company_id=company, entry="idea", idea_text="An idea"))
        docs.ensure_writing_items(db, company, project)
    return company, project, uuid.UUID(person.me["user"]["id"])


def test_colours_follow_the_wga_order():
    assert [docs.colour(n) for n in (1, 2, 9, 10, 11)] == ["white", "blue", "cherry", "white", "blue"]


def test_version_body_cannot_be_updated_by_the_app_role(film):
    company, project, user = film
    with tenant_session(company) as db:
        v = docs.add_version(db, docs.item(db, project, "premise"), "# Premise v1", role="draft",
                             by_user_id=user)
        vid = v.id
    with pytest.raises(ProgrammingError, match="permission denied"):
        with tenant_session(company) as db:
            db.execute(text("UPDATE work_versions SET body = 'rewritten' WHERE id = :v"), {"v": vid})
    with pytest.raises(ProgrammingError, match="permission denied"):
        with tenant_session(company) as db:
            db.execute(text("DELETE FROM work_versions WHERE id = :v"), {"v": vid})
    with tenant_session(company) as db:  # the name is the one writable column
        docs.rename(db, docs.version(db, vid), "  Mira's draft ")
    with tenant_session(company) as db:
        v = docs.version(db, vid)
        assert v.name == "Mira's draft" and v.body == "# Premise v1\n"


def test_versions_are_numbered_and_never_overwritten(film):
    company, project, user = film
    with tenant_session(company) as db:
        prem = docs.item(db, project, "premise")
        a = docs.add_version(db, prem, "one", role="draft", by_model=True)
        b = docs.add_version(db, prem, "two", role="hand", by_user_id=user)
        assert (a.n, b.n) == (1, 2)
        assert a.round is None and a.colour is None  # premise has no rounds or colours
        assert [v.body for v in docs.versions(db, prem.id)] == ["one\n", "two\n"]
        with pytest.raises(docs.Invalid):
            docs.add_version(db, prem, "   ", role="hand")
        with pytest.raises(docs.Invalid):
            docs.add_version(db, prem, "x", role="nonsense")


def test_rounds_are_shared_across_drafts_and_critiques(film):
    company, project, _ = film
    with tenant_session(company) as db:
        script = docs.item(db, project, "script")
        d1 = docs.add_version(db, script, "INT. A - DAY", role="draft", by_model=True)
        critique_round = docs.next_round(db, project)  # what writing.critique takes
        d2 = docs.add_version(db, script, "INT. B - DAY", role="revision", by_model=True)
        assert (d1.round, critique_round, d2.round) == (1, 2, 3)
        assert (d1.n, d2.n) == (1, 2) and (d1.colour, d2.colour) == ("white", "blue")


def test_tenth_script_version_is_white(film):
    company, project, _ = film
    with tenant_session(company) as db:
        script = docs.item(db, project, "script")
        vs = [docs.add_version(db, script, f"v{i}", role="hand") for i in range(1, 11)]
        assert vs[8].colour == "cherry" and vs[9].colour == "white" and vs[9].n == 10


def test_approval_history_and_approved_only_when_latest(film):
    company, project, user = film
    with tenant_session(company) as db:
        prem = docs.item(db, project, "premise")
        assert docs.status(db, prem) == "empty"
        v1 = docs.add_version(db, prem, "one", role="draft")
        assert docs.status(db, prem) == "review"
        docs.approve(db, prem, v1, user)
        assert docs.status(db, prem) == "approved"
        v2 = docs.add_version(db, prem, "two", role="hand")
        assert docs.status(db, prem) == "review"  # approved is no longer the latest
        docs.approve(db, prem, v2, user)
        hist = docs.approval_history(db, prem.id)
        assert [h.version_id for h in hist] == [v1.id, v2.id]
        assert hist[0].ended_at is not None and hist[1].ended_at is None
        docs.unapprove(db, prem, user)
        assert prem.approved_version_id is None and docs.current_approval(db, prem.id) is None
        assert len(docs.approval_history(db, prem.id)) == 2
        assert docs.status(db, prem, running={str(prem.id)}) == "working"


def test_stale_when_upstream_reapproved(film):
    company, project, user = film
    with tenant_session(company) as db:
        prem, script = docs.item(db, project, "premise"), docs.item(db, project, "script")
        pasted = docs.add_version(db, script, "pasted before any premise", role="pasted", by_user_id=user)
        assert pasted.based_on == {str(prem.id): None}
        p1 = docs.add_version(db, prem, "premise one", role="draft")
        docs.approve(db, prem, p1, user)
        assert docs.status(db, script) == "review"  # made before any approval: not stale (films.py)
        d = docs.add_version(db, script, "draft from p1", role="draft", by_model=True)
        assert d.based_on == {str(prem.id): str(p1.id)}
        docs.approve(db, script, d, user)
        assert docs.status(db, script) == "approved"
        p2 = docs.add_version(db, prem, "premise two", role="hand")
        assert docs.status(db, script) == "approved"  # a new premise alone changes nothing
        docs.approve(db, prem, p2, user)
        assert docs.status(db, script) == "needs_a_look"
        assert docs.needs_a_look_reason(db, script) == "Written from premise v1; premise v2 is approved now."
        docs.add_version(db, script, "draft from p2", role="revision", by_model=True)
        assert docs.status(db, script) == "review"  # a new draft clears the flag


def test_notes_pinned_and_marked_done_by_the_next_version(film):
    company, project, user = film
    with tenant_session(company) as db:
        prem = docs.item(db, project, "premise")
        v2 = docs.add_version(db, prem, "v1", role="draft")
        n1 = docs.add_note(db, v2, "the ache is about grief, not guilt", user)
        n2 = docs.add_note(db, v2, "shorter logline", user, quote="X must do Y", line_from=3, line_to=3)
        with pytest.raises(docs.Invalid):
            docs.add_note(db, v2, "  ", user)
        assert [n.id for n in docs.open_notes(db, v2.id)] == [n1.id, n2.id]
        v3 = docs.add_version(db, prem, "v2", role="revision", notes_done=[n.id for n in docs.open_notes(db, v2.id)])
        db.refresh(n1)
        assert n1.done_by_version_id == v3.id and n1.done_at is not None
        assert docs.open_notes(db, v2.id) == []
        n3 = docs.add_note(db, v3, "by hand", user)
        docs.mark_notes_done(db, [n3.id], None)
        db.refresh(n3)
        assert n3.done_at is not None and n3.done_by_version_id is None


def test_versions_are_isolated_by_company(film, other):
    company, project, _ = film
    with tenant_session(company) as db:
        vid = docs.add_version(db, docs.item(db, project, "premise"), "secret", role="draft").id
    with tenant_session(uuid.UUID(other.company_id)) as db:
        with pytest.raises(docs.NotFound):
            docs.version(db, vid)


def test_prompt_snapshots_are_deduplicated(film):
    from studio.writing import snapshots
    company, _, _ = film
    with tenant_session(company) as db:
        a = snapshots.store(db, company, "system text", "task text")
        b = snapshots.store(db, company, "system text", "task text")
        c = snapshots.store(db, company, "system text", "another task")
        assert a == b != c
        n = db.scalar(text("SELECT count(*) FROM prompt_snapshots WHERE sha256 = :s"),
                      {"s": snapshots.digest("system text", "task text")})
        assert n == 1
