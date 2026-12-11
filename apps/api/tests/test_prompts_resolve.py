# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 4.1: prompts.resolve() and recording the version on model calls and outputs."""
import hashlib
import uuid

import pytest
from sqlalchemy import text

from libraryhelpers import prompt_version
from studio import library, prompts
from studio.db import owner_engine, tenant_session
from studio.library import LibraryKeyMissing, schema, tool
from studio.library.schema import jtext
from studio.llm import gateway
from studio.llm.fake import FAKE
from studio.prompts import registry


@pytest.fixture
def lib(tmp_path, monkeypatch):
    rows = schema.empty()
    rows["prompts"] = [{"key": "cards.shot", "title": "Shot card", "scenario_key": "closeup",
                        "model_families": jtext(["flux"]), "source_entry_id": None}]
    rows["prompt_versions"] = [prompt_version("cards.shot", n, f"Version {n} of a card for {{{{subject}}}}.",
                                              status="live" if n == 5 else "retired") for n in range(1, 6)]
    d = tmp_path / "library"
    tool.save(rows, d)
    monkeypatch.setenv("STUDIO_LIBRARY_PATH", str(tool.sqlite_path(d)))
    library.clear_cache()
    yield tool.sqlite_path(d)
    library.clear_cache()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_resolve_returns_live_and_seeds_the_company(lib, person):
    before = sha(lib)
    with tenant_session(person.company_id) as db:
        p = prompts.resolve(db, person.company_id, "cards.shot")
    assert (p.label, p.origin) == ("5", "library") and p.text.startswith("Version 5")
    assert p.render(subject="Nell") == "Version 5 of a card for Nell."
    with pytest.raises(KeyError, match="needs subject"):
        p.render()
    with tenant_session(person.company_id) as db:
        assert prompts.resolve(db, person.company_id, "cards.shot").version_id == p.version_id
        kinds = db.execute(text("select kind, to_version_id from prompt_promotions where prompt_key = 'cards.shot'")).all()
    assert kinds == [("seed", p.version_id)]  # one seed, however often it is resolved
    assert sha(lib) == before


def test_pinned_version_is_honoured(lib, person):
    with tenant_session(person.company_id) as db:
        v3 = prompts.resolve(db, person.company_id, "cards.shot", pin="3")
        assert v3.label == "3" and v3.text.startswith("Version 3")
        assert prompts.resolve(db, person.company_id, "cards.shot", pin=v3.version_id).label == "3"
        with pytest.raises(prompts.PromptVersionNotFound):
            prompts.resolve(db, person.company_id, "cards.shot", pin="9")


def test_missing_key_is_a_clear_error(lib, person):
    with tenant_session(person.company_id) as db:
        with pytest.raises(LibraryKeyMissing, match="prompt 'cards.nope' is not in the library file"):
            prompts.resolve(db, person.company_id, "cards.nope")


def test_code_default_text_is_never_used(lib, person):
    registry.default("cards.shot", text="CODE TEXT {{subject}}", module="tests")
    try:
        with tenant_session(person.company_id) as db:
            assert "CODE TEXT" not in prompts.resolve(db, person.company_id, "cards.shot").text
    finally:
        registry.unregister("cards.shot")


def _keyframe(company_id):
    with owner_engine().begin() as c:
        def q(sql, **kw):
            return c.execute(text(sql), {"c": company_id, **kw}).scalar()
        org = q("select id from organisations where company_id = :c")
        project = q("insert into projects (company_id, org_id, title) values (:c, :o, 'p') returning id", o=org)
        shot = q("insert into shots (company_id, project_id, code) values (:c, :p, '1A') returning id", p=project)
        return q("insert into keyframes (company_id, project_id, shot_id, model_id, provider_id) "
                 "values (:c, :p, :s, 'mock:image', 'mock') returning id", p=project, s=shot)


def test_lineage_keeps_v5_after_v6_goes_live(lib, person):
    FAKE.reset()
    with tenant_session(person.company_id) as db:
        v5 = prompts.resolve(db, person.company_id, "cards.shot")
    gateway.complete(feature="cards.shot", system="s", prompt=v5.render(subject="Nell"), model="fake",
                     company_id=person.company_id, prompt_version_id=v5.version_id,
                     agent="demo")  # a test feature; agent-security needs a policy
    kf = _keyframe(person.company_id)
    with tenant_session(person.company_id) as db:
        prompts.stamp(db, "keyframe", kf, v5)
        # v6: the company's own version made live (the promote endpoint, 4.3, does this with evidence)
        v6 = db.execute(text("insert into company_prompt_versions (company_id, prompt_key, base_version_id, label, "
                             "text, source) values (:c, 'cards.shot', :b, '5.1', 'Six for {{subject}}.', 'person') "
                             "returning id"), {"c": person.company_id, "b": str(v5.version_id)}).scalar()
        db.execute(text("update company_prompts set live_version_id = :v, live_origin = 'company' "
                        "where prompt_key = 'cards.shot'"), {"v": v6})
    with tenant_session(person.company_id) as db:
        now = prompts.resolve(db, person.company_id, "cards.shot")
        assert (now.label, now.origin, now.version_id) == ("5.1", "company", v6)
        call = db.execute(text("select prompt_version_id from model_calls where feature = 'cards.shot'")).scalar()
        kept = db.execute(text("select prompt_version_id from keyframes where id = :k"), {"k": kf}).scalar()
    assert call == v5.version_id and kept == v5.version_id
    assert v5.lineage()["prompt_version"] == "5"
    FAKE.reset()


def test_repo_library_prompt_resolves(person):
    library.clear_cache()
    with tenant_session(person.company_id) as db:
        p = prompts.resolve(db, person.company_id, "keyframe.still")
    assert p.origin == "library" and p.label == "1" and "{{subject}}" in p.text
    assert uuid.UUID(str(p.version_id))
