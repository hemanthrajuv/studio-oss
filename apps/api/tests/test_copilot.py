# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp group 4: the copilot backend (threads, the copilot.reply job, proposals, confirm, dismiss).

The model is the fake adapter (STUDIO_ENV=test): FAKE.reply("copilot", data=...) gives the schema output
the job sees on every step. Everything the copilot reads or does goes through the dispatcher, as the person."""
import copy
import uuid

import pytest
from sqlalchemy import text

from genquotehelpers import age_quote, jobs_of_quote
from genshothelpers import pass_gate_d, scene_12b, set_models
from jobhelpers import clear_queue, events, job_row, wait_for
from peoplehelpers import new_member
from reviewhelpers import keyframe as review_keyframe
from reviewhelpers import shot as review_shot
from studio.db import owner_engine
from studio.generation import presets
from studio.generation.providers import registry
from studio.jobs.worker import Worker
from studio.llm.fake import FAKE
from test_tasks import stage, task
from videotakehelpers import gate, keyframe, set_shot, set_video_models

CONVERSATION = {"copilot_threads", "copilot_messages"}
# what running a reply job writes besides the conversation: the job, its events, the model call and the audit
BOOKKEEPING = {"jobs", "job_events", "agent_calls", "model_calls", "usage_events", "trace_spans", "traces", "sessions"}


def answer(say="", read_calls=(), proposals=(), citations=()):
    return {"say": say, "read_calls": list(read_calls), "proposals": list(proposals), "citations": list(citations)}


def ask(person, text_, data, page=None, thread=None):
    """Ask in a thread (new unless given) and run the reply job; returns (thread_id, job result, thread)."""
    FAKE.reset()
    FAKE.reply("copilot", data=copy.deepcopy(data))
    if thread is None:
        r = person.client.post("/api/copilot/threads", json={"project_id": (page or {}).get("project_id")})
        assert r.status_code == 201, r.text
        thread = r.json()["id"]
    r = person.client.post(f"/api/copilot/threads/{thread}/messages", json={"text": text_, "page": page or {}})
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    with Worker(["llm"], poll=0.05):
        wait_for(lambda: job_row(person, job_id).state in ("succeeded", "failed"), timeout=30)
    row = job_row(person, job_id)
    assert row.state == "succeeded", row.error
    got = person.client.get(f"/api/copilot/threads/{thread}")
    assert got.status_code == 200, got.text
    return thread, row, got.json()


def prompt_text(req) -> str:
    parts = req.prompt if isinstance(req.prompt, list) else [req.prompt]
    return "\n".join(p if isinstance(p, str) else p.text for p in parts)


def counts() -> dict[str, int]:
    with owner_engine().connect() as c:
        names = c.execute(text("select tablename from pg_tables where schemaname = 'public' "
                               "and tablename <> 'alembic_version'")).scalars().all()
        return {n: c.execute(text(f'select count(*) from "{n}"')).scalar() for n in names}


def changed_since(before: dict[str, int]) -> set[str]:
    after = counts()
    return {n for n in after if after[n] != before.get(n)}


@pytest.fixture(autouse=True)
def _clean():
    clear_queue()
    FAKE.reset()
    yield
    FAKE.reset()


# --- 4.1 ------------------------------------------------------------------------------------------

def test_whats_next_on_the_board_reads_the_desk(person):
    p = person.project("THE COUNT")
    page = {"route": "board", "project_id": p["id"]}
    _, row, thread = ask(person, "what's next?", answer(say="Next on THE COUNT: write the premise."), page)
    desk = person.client.get(f"/api/projects/{p['id']}/desk").json()
    assert "project_desk" in row.result["reads"]
    seen = prompt_text(FAKE.calls[-1])
    assert "THE COUNT" in seen and desk["stage"]["name"] in seen
    if desk["next"]:
        assert desk["next"]["text"] in seen
    assert "[untrusted" in seen.lower() or "untrusted" in seen.lower()  # page data arrives as untrusted parts
    assert [m["role"] for m in thread["messages"]] == ["user", "assistant"]
    assert thread["messages"][1]["text"] == "Next on THE COUNT: write the premise."
    assert thread["model"] and row.result["model"] == thread["model"]
    texts = [pl["chunk"] for k, pl in events(person, row.id) if k == "text"]
    assert texts == ["Next on THE COUNT: write the premise."]


def test_question_only_turn_changes_nothing_outside_the_conversation(person):
    p = person.project("Lighthouse")
    page = {"route": "project", "project_id": p["id"]}
    before = counts()
    _, row, thread = ask(person, "why was this take rejected?",
                         answer(say="It was rejected for the gaze.", read_calls=[
                             {"tool": "get_project", "args": {"project_id": p["id"]}},
                             {"tool": "list_tasks", "args": {"project_id": p["id"]}}]), page)
    assert set(row.result["reads"]) >= {"project_desk", "get_project", "list_tasks"}
    assert thread["actions"] == []
    extra = changed_since(before) - CONVERSATION - BOOKKEEPING
    assert not extra, f"a question-only turn wrote to {sorted(extra)}"


def test_reads_never_write_even_if_the_model_asks_for_a_write_tool(person):
    p = person.project("Sneaky")
    _, row, thread = ask(person, "rename it", answer(say="Done", read_calls=[
        {"tool": "create_project", "args": {"title": "Made by a read"}}]), {"project_id": p["id"]})
    with owner_engine().connect() as c:  # answered "not a read tool" without being dispatched
        assert c.execute(text("select count(*) from agent_calls where tool = 'create_project' and job_id = :j"),
                         {"j": row.id}).scalar() == 0
    assert all(x["title"] != "Made by a read" for x in person.client.get("/api/projects").json())


def test_threads_are_the_authors_own(person):
    _, _, thread = ask(person, "hello", answer(say="Hi"))
    producer = new_member(person, "producer", "Pat")
    assert producer.client.get(f"/api/copilot/threads/{thread['id']}").status_code == 404
    r = producer.client.post(f"/api/copilot/threads/{thread['id']}/messages", json={"text": "x"})
    assert r.status_code == 404


# --- 4.2 ------------------------------------------------------------------------------------------

def test_proposal_is_stored_with_its_summary_and_does_nothing_yet(person):
    p = person.project("Board")
    t = task(person, p)
    target = stage(person, p["id"], "review")
    _, _, thread = ask(person, "move it to review", answer(say="I can move it.", proposals=[
        {"tool": "move_task", "args": {"task_id": t["id"], "stage_id": target["id"]}}]), {"project_id": p["id"]})
    [a] = thread["actions"]
    assert a["status"] == "proposed" and a["tool"] == "move_task" and a["kind"] == "write"
    assert a["summary"] == f"Move task “{t['title']}” to stage {target['name']}"  # names, not ids
    tasks = person.client.get(f"/api/projects/{p['id']}/tasks").json()
    assert next(x for x in tasks if x["id"] == t["id"])["stage_id"] != target["id"]
    with owner_engine().connect() as c:
        assert c.execute(text("select decision from agent_calls where proposal_id = :a"),
                         {"a": a["id"]}).scalar() == "proposed"


@pytest.fixture
def shot(person):
    registry.reset()
    presets.sync()
    set_models(person, draft_params={"mock_price_usd": 0.25}, final_params={"mock_price_usd": 0.5})
    set_video_models(person)
    sc = scene_12b(person)
    pass_gate_d(person, sc.project_id)
    yield sc
    registry.reset()


def test_spend_proposal_carries_the_quote(person, shot):
    page = {"route": "shot", "project_id": shot.project_id, "subject_refs": {"shot_id": shot.shot_id}}
    _, row, thread = ask(person, "render two drafts", answer(say="Here is the quote.", proposals=[
        {"tool": "generate_keyframes", "args": {"shot_id": shot.shot_id, "count": 2}}]), page)
    assert {"get_shot", "list_keyframes"} <= set(row.result["reads"])
    [a] = thread["actions"]
    assert a["tool"] == "approve_quote" and a["kind"] == "spend" and a["status"] == "proposed", (a["status"], a["result_status"], a["result"])
    assert a["quote_id"] and a["quote"]["id"] == a["quote_id"] and a["args"] == {"quote_id": a["quote_id"]}
    assert f"— quote {float(a['quote']['total_usd']):.2f} USD" in a["summary"]
    assert a["summary"].startswith("Render draft keyframes for shot 12B"), a["summary"]
    assert jobs_of_quote(person, a["quote_id"]) == []  # nothing runs before the yes


def test_fabricated_citation_is_dropped(person):
    pack, real = "test-cm1", f"gaze-{uuid.uuid4().hex[:8]}"
    with owner_engine().begin() as c:
        c.execute(text("insert into packs_installed (name, version, licence, path, status) "
                       "values (:p, '1', 'CC-BY', 'test', 'ok') on conflict do nothing"), {"p": pack})
        c.execute(text("insert into pack_entries (pack, pack_version, entry_id, kind, title, licence, search_text) "
                       "values (:p, '1', :e, 'rule', 'Name the gaze target', 'CC-BY', 'gaze')"),
                  {"p": pack, "e": real})
    try:
        _, _, thread = ask(person, "why name the gaze target?", answer(say="Because of the pack.", citations=[
            {"pack": pack, "entry_id": real}, {"pack": pack, "entry_id": "made-up"},
            {"pack": "nope", "entry_id": real}]))
        cites = thread["messages"][-1]["citations"]
        assert [(c_["pack"], c_["entry_id"]) for c_ in cites] == [(pack, real)]
        assert cites[0]["href"] == f"/packs/{pack}/{real}" and cites[0]["title"] == "Name the gaze target"
    finally:
        with owner_engine().begin() as c:
            c.execute(text("delete from pack_entries where pack = :p"), {"p": pack})
            c.execute(text("delete from packs_installed where name = :p"), {"p": pack})


# --- 4.3 ------------------------------------------------------------------------------------------

def propose(person, proposals, page=None):
    _, _, thread = ask(person, "please do it", answer(say="Confirm below.", proposals=proposals), page)
    return thread["actions"]


def test_confirm_moves_the_task_like_the_board_button(person):
    p = person.project("Board")
    t = task(person, p)
    target = stage(person, p["id"], "review")
    [a] = propose(person, [{"tool": "move_task", "args": {"task_id": t["id"], "stage_id": target["id"]}}],
                  {"project_id": p["id"]})
    r = person.client.post(f"/api/copilot/actions/{a['id']}/confirm")
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "done" and done["result_status"] == 200 and done["confirmed_at"]
    assert done["result"]["stage_id"] == target["id"]
    acts = person.client.get(f"/api/projects/{p['id']}/activity").json()["items"]
    assert any(e["via"] == "copilot" and "(via copilot)" in e["summary"] for e in acts), acts
    again = person.client.post(f"/api/copilot/actions/{a['id']}/confirm")
    assert again.status_code == 409 and again.json()["error"] == "not_open"
    with owner_engine().connect() as c:
        assert c.execute(text("select decision from agent_calls where proposal_id = :a and decision = 'confirmed'"),
                         {"a": a["id"]}).scalar() == "confirmed"


def test_artist_approve_is_refused_naming_the_permission(person):
    artist = new_member(person, "artist", "Ari")
    pid = person.project("Review")["id"]
    kid = review_keyframe(person, pid, review_shot(person, pid))
    direct = artist.client.post(f"/api/review/keyframe/{kid}/verdict", json={"verdict": "approved"})
    [a] = propose(artist, [{"tool": "review_verdict", "args": {"kind": "keyframe", "subject_id": kid,
                                                               "verdict": "approved"}}], {"project_id": pid})
    r = artist.client.post(f"/api/copilot/actions/{a['id']}/confirm")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "refused" and out["result_status"] == direct.status_code == 403
    assert out["result"] == direct.json() and out["result"]["permission"]


def test_gate_closed_refusal_shows_the_waiting_approver(person, shot):
    gate(person, shot.project_id, True)
    set_shot(person, shot.shot_id, motion_prompt="Nell raises the lamp", pair_type="cut_inside", seconds=4)
    keyframe(person, shot.project_id, shot.shot_id)  # chosen, not signed
    direct = person.client.post(f"/api/shots/{shot.shot_id}/pairs/quote", json={})
    assert direct.status_code == 409
    [a] = propose(person, [{"tool": "animate_shot", "args": {"shot_id": shot.shot_id}}],
                  {"project_id": shot.project_id})
    assert a["status"] == "refused" and a["result_status"] == 409
    assert a["result"] == direct.json() and a["result"]["error"] == "gate_blocked" and a["result"]["approver"]
    r = person.client.post(f"/api/copilot/actions/{a['id']}/confirm")
    assert r.status_code == 409 and r.json()["error"] == "not_open"


def test_changed_quote_asks_for_reconfirmation(person, shot):
    [a] = propose(person, [{"tool": "generate_keyframes", "args": {"shot_id": shot.shot_id, "count": 1}}],
                  {"project_id": shot.project_id})
    old = a["quote_id"]
    age_quote(old)
    r = person.client.post(f"/api/copilot/actions/{a['id']}/confirm")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "needs_reconfirm" and out["quote_id"] and out["quote_id"] != old, (out, old)
    assert out["args"] == {"quote_id": out["quote_id"]} and out["quote"]["id"] == out["quote_id"]
    assert jobs_of_quote(person, old) == [] and jobs_of_quote(person, out["quote_id"]) == []
    r2 = person.client.post(f"/api/copilot/actions/{a['id']}/confirm")  # the yes to the new quote
    assert r2.status_code == 200, r2.text
    assert r2.json()["status"] == "done", r2.json()
    assert jobs_of_quote(person, out["quote_id"])


def test_dismiss_changes_nothing(person):
    p = person.project("Board")
    t = task(person, p)
    target = stage(person, p["id"], "review")
    [a] = propose(person, [{"tool": "move_task", "args": {"task_id": t["id"], "stage_id": target["id"]}}],
                  {"project_id": p["id"]})
    r = person.client.post(f"/api/copilot/actions/{a['id']}/dismiss")
    assert r.status_code == 200 and r.json()["status"] == "dismissed"
    assert person.client.post(f"/api/copilot/actions/{a['id']}/confirm").status_code == 409
    tasks = person.client.get(f"/api/projects/{p['id']}/tasks").json()
    assert next(x for x in tasks if x["id"] == t["id"])["stage_id"] != target["id"]


def test_expired_and_foreign_actions(person):
    p = person.project("Board")
    t = task(person, p)
    target = stage(person, p["id"], "review")
    a1, a2 = propose(person, [
        {"tool": "move_task", "args": {"task_id": t["id"], "stage_id": target["id"]}},
        {"tool": "move_task", "args": {"task_id": t["id"], "stage_id": target["id"]}}], {"project_id": p["id"]})
    producer = new_member(person, "producer", "Pat")
    assert producer.client.post(f"/api/copilot/actions/{a1['id']}/confirm").status_code == 404
    assert producer.client.post(f"/api/copilot/actions/{a1['id']}/dismiss").status_code == 404
    with owner_engine().begin() as c:
        c.execute(text("update copilot_actions set expires_at = now() - interval '1 second' where id = :a"),
                  {"a": a2["id"]})
    r = person.client.post(f"/api/copilot/actions/{a2['id']}/confirm")
    assert r.status_code == 409 and r.json()["error"] == "action_expired"


@pytest.mark.xfail(strict=True, reason="BLOCKED (outside cm1's paths): generation-core's quotes.create runs a free "
                   "quote at once, also when an agent asked for it; needs `and not agent_asked(auth)` there")
def test_free_quote_asked_by_the_copilot_waits_for_the_yes(person, shot):
    set_models(person)  # the mock model at its default price: free
    [a] = propose(person, [{"tool": "generate_keyframes", "args": {"shot_id": shot.shot_id, "count": 1}}],
                  {"project_id": shot.project_id})
    assert a["quote_id"] and jobs_of_quote(person, a["quote_id"]) == []


def test_card_never_names_what_the_person_cannot_see(person, other):
    """A label is read as the person: an id from another workspace stays a bare id."""
    theirs = other.project("Their secret film")
    mine = person.project("My film")
    [a, b] = propose(person, [{"tool": "start_writing", "args": {"project_id": theirs["id"], "entry": "idea"}},
                              {"tool": "start_writing", "args": {"project_id": mine["id"], "entry": "idea"}}])
    assert "Their secret film" not in a["summary"] and theirs["id"] in a["summary"]
    assert b["summary"] == "Start writing project “My film” from the idea"
