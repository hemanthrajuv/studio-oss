# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security 4.1-4.3: egress profiles, audited refusals, the static client check, model-side web tools
limited to listed sites, and the exfiltration check on model-proposed URLs."""
import uuid

import pytest
from sqlalchemy import text

from studio.db import tenant_session
from studio.llm import anthropic_api, claude_cli, gateway
from studio.llm.base import Request, Result
from studio.llm.fake import FAKE
from studio.net import egress, safe_fetch
from studio.net.safe_fetch import FetchRefused
from test_references import api, cards_by_key, env, port, runs, wait_job, with_breakdown  # noqa: F401
from test_safe_fetch import PUBLIC, resolver, server  # noqa: F401

SCRIPT = "INT. PIT HEAD - NIGHT\nMIRA counts the cages as they rise, one by one, and writes each down."


def _calls(company, decision="fetch_refused"):
    with tenant_session(company) as db:
        return db.execute(text("select agent, via, decision, tool, args, reason from agent_calls where decision = :d "
                               "order by at"), {"d": decision}).mappings().all()


# ---- 4.1 profiles and audited refusals ------------------------------------------------------------

def test_profiles():
    assert set(egress.PROFILES) == {"reference-image", "research-web", "provider-api"}
    ref = egress.profile("reference-image")
    assert ref.max_bytes == 20 * 1024 * 1024 and ref.timeout_s == 10.0 and "image/png" in ref.content_types
    with pytest.raises(ValueError):
        egress.profile("anywhere")
    with pytest.raises(ValueError, match="not fetched by Studio"):
        safe_fetch.fetch("https://example.org/a.png", "research-web")


def test_metadata_address_is_refused_and_audited(person):
    who = {"company_id": person.company_id, "agent": "references.research", "via": "job"}
    with pytest.raises(FetchRefused) as e:
        safe_fetch.fetch("http://169.254.169.254/latest/meta-data", "reference-image", audit=who)
    assert e.value.reason == "private_address"
    [row] = _calls(person.company_id)
    assert (row["agent"], row["via"], row["tool"]) == ("references.research", "job", "fetch")
    assert row["args"] == {"url": "http://169.254.169.254/latest/meta-data", "profile": "reference-image",
                           "reason": "private_address"}


def test_redirect_to_a_private_address_is_refused_and_audited(person, server):  # noqa: F811
    dial = lambda ip, p: ("127.0.0.1", p) if ip == PUBLIC else (ip, p)  # noqa: E731
    who = {"company_id": person.company_id, "agent": "references.research", "via": "job"}
    with pytest.raises(FetchRefused) as e:
        safe_fetch.fetch(f"http://pictures.example:{server}/to-private", audit=who, resolver=resolver, dial=dial)
    assert e.value.reason == "private_address"
    [row] = _calls(person.company_id)
    assert row["args"]["reason"] == "private_address" and row["args"]["url"] == "http://10.0.0.1/pic.png"
    ok = safe_fetch.fetch(f"http://pictures.example:{server}/pic.png", audit=who, resolver=resolver, dial=dial)
    assert ok.content_type == "image/png" and len(_calls(person.company_id)) == 1


def test_no_http_client_outside_studio_net_and_the_provider_clients():
    assert egress.direct_clients() == []


@pytest.mark.parametrize("source", ["import httpx\n", "from requests import get\n", "from urllib import request\n",
                                    "import http.client as hc\n", "def f():\n    import httpx\n"])
def test_the_static_check_fails_on_a_fixture_module_importing_a_client(tmp_path, source):
    (tmp_path / "studio_feature").mkdir()
    (tmp_path / "studio_feature" / "leak.py").write_text(source)
    (tmp_path / "net").mkdir()
    (tmp_path / "net" / "ok.py").write_text("import http.client\n")
    found = egress.direct_clients(tmp_path)
    assert len(found) == 1 and found[0].startswith("studio_feature/leak.py:"), found


# ---- 4.2 model-side web tools ---------------------------------------------------------------------

def _req(web="search+fetch", domains=("archive.org", "museum.example.org")):
    return Request(feature="references.research", system="s", prompt="p", model="claude-opus-5-5", web=web,
                   web_domains=tuple(domains))


def test_claude_cli_grants_web_fetch_only_for_listed_domains():
    args = claude_cli.build_command(_req(), binary="claude")
    tools = args[args.index("--tools") + 1].split(",")
    allowed = args[args.index("--allowedTools") + 1].split(",")
    assert tools == ["WebSearch", "WebFetch"]
    assert allowed == ["WebSearch", "WebFetch(domain:archive.org)", "WebFetch(domain:museum.example.org)"]
    assert "WebFetch" not in allowed  # never an unrestricted fetch
    search_only = claude_cli.build_command(_req(web="search"), binary="claude")
    assert search_only[search_only.index("--allowedTools") + 1] == "WebSearch"


def test_claude_cli_without_web_has_no_web_tools():
    args = claude_cli.build_command(_req(web="none", domains=()), binary="claude")
    assert args[args.index("--tools") + 1] == "" and "--allowedTools" not in args
    assert not any("Web" in a for a in args)


def test_anthropic_request_passes_allowed_domains():
    params = anthropic_api.build_params(_req())
    assert params["tools"] == [
        {"type": "web_search_20260318", "name": "web_search", "allowed_domains": ["archive.org", "museum.example.org"]},
        {"type": "web_fetch_20260318", "name": "web_fetch", "allowed_domains": ["archive.org", "museum.example.org"]}]
    assert "tools" not in anthropic_api.build_params(_req(web="none", domains=()))


class _Capture:
    name = "capture"

    def __init__(self):
        self.reqs = []

    def complete(self, req, stream):
        self.reqs.append(req)
        return Result(text="ok", model=req.model)


@pytest.fixture
def capture(monkeypatch):
    c = _Capture()
    monkeypatch.setattr(gateway, "get_adapter", lambda: c)
    return c


def test_only_an_agent_with_a_web_policy_gets_web_tools(person, capture):
    for feature, agent in (("references.research", "references.research"), ("writing.critique", "critique")):
        gateway.complete(feature=feature, agent=agent, system="s", prompt="p", model="claude-opus-5-5",
                         company_id=person.company_id, web=True, allowed_domains=["Archive.org", " museum.example.org"])
    research, critique = capture.reqs
    assert (research.web, research.web_domains) == ("search+fetch", ("archive.org", "museum.example.org"))
    assert (critique.web, critique.web_domains) == ("none", ())
    assert "tools" not in anthropic_api.build_params(critique)


def test_no_listed_site_means_no_web_tools(person, capture):
    gateway.complete(feature="references.research", system="s", prompt="p", model="m", company_id=person.company_id,
                     web=True, allowed_domains=[])
    assert capture.reqs[0].web == "none"


def test_research_domains_are_the_instance_list_plus_the_workspace(person, monkeypatch):
    monkeypatch.setenv("STUDIO_RESEARCH_DOMAINS", "archive.org")
    assert egress.research_domains() == ("archive.org",)
    r = person.client.put("/api/agents/settings", json={"research_domains": ["museum.example.org"]})
    assert r.status_code == 200, r.text
    assert egress.research_domains(person.company_id) == ("archive.org", "museum.example.org")


def test_the_research_job_asks_for_web_tools_on_its_sites(person, env):  # noqa: F811
    project = with_breakdown(person)
    lamp = cards_by_key(person, project)["prop:safety-lamp"]
    r = person.client.post(api(project, "/research"), json={"asset_id": lamp["asset_id"]})
    wait_job(person, r.json()["job"]["id"])
    call = FAKE.calls[-1]
    assert (call.web, call.web_domains) == ("search+fetch", ("inside.example", "pictures.example"))


# ---- 4.3 exfiltration check -----------------------------------------------------------------------

def test_a_url_carrying_a_script_line_is_flagged_and_an_image_url_passes():
    line = "MIRA counts the cages as they rise, one by one"
    leak = "https://pictures.example/a.png?q=" + line.replace(" ", "+")
    assert "content the model was given" in egress.exfiltration(leak, [SCRIPT])
    assert egress.exfiltration("https://pictures.example/" + "%20".join(line.split()) + ".png", [SCRIPT])
    assert egress.exfiltration("https://upload.wikimedia.org/wikipedia/commons/3/3f/Davy_lamp.jpg?width=640",
                               [SCRIPT]) is None
    assert egress.exfiltration("https://pictures.example/a.png?" + "x" * 257) is not None
    assert egress.exfiltration("https://pictures.example/a.png?" + "x" * 256) is None
    key = "sk-ant-api03-" + "A1b2C3d4" * 6
    assert egress.exfiltration(f"https://pictures.example/a.png?k={key}") == "the link carries a secret"


def test_the_research_job_refuses_an_exfiltrating_picture_url(person, env):  # noqa: F811
    project = with_breakdown(person)
    lamp = cards_by_key(person, project)["prop:safety-lamp"]
    good = f"http://pictures.example:{env}/ok.png"
    FAKE.reply("references.research", data={"pictures": [{"image_url": good, "page_url": "", "title": "b",
                                                            "take": "b"}], "facts": []})
    steer = "Find the brass Davy lamps used at the Wigan pit in the winter of nineteen fifty-two"
    r = person.client.post(api(project, "/research"), json={"asset_id": lamp["asset_id"], "steer": steer})
    wait_job(person, r.json()["job"]["id"])
    assert steer in FAKE.calls[-1].prompt
    chunk = steer[10:50]  # the steer the model was given, as untrusted, comes back in the picture link
    leak = f"http://pictures.example:{env}/x.png?d=" + chunk.replace(" ", "+")
    FAKE.reply("references.research", data={"pictures": [
        {"image_url": leak, "page_url": "", "title": "a", "take": "a"},
        {"image_url": good, "page_url": "", "title": "b", "take": "b"}], "facts": []})
    r = person.client.post(api(project, "/research"), json={"asset_id": lamp["asset_id"], "steer": steer})
    wait_job(person, r.json()["job"]["id"])
    run = runs(person, project, lamp["asset_id"])[0]
    assert run["proposed"] == 1
    assert run["refused"] == [{"url": leak, "reason": "possible_exfiltration",
                               "message": "the link looks like it carries the project's text or a secret out"}]
    [row] = [c for c in _calls(person.company_id) if c["args"]["reason"] == "possible_exfiltration"]
    assert row["agent"] == "references.research" and row["via"] == "job" and row["args"]["url"] == leak
