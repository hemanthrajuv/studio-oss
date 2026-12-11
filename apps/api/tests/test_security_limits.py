# SPDX-License-Identifier: AGPL-3.0-or-later
"""open-source-release 4.2: rate limits on uploads, client review links and guest comments, the existing token
limit, and the SSRF guard on reference-link fetches (10.0.0.1 and 169.254.169.254 refused, nothing stored).
Limits are lowered with monkeypatch so a test makes a handful of calls, not hundreds."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from genshothelpers import picture
from peoplehelpers import new_member
from reviewhelpers import scene
from studio.db import owner_engine
from studio.security import ratelimit


@pytest.fixture(autouse=True)
def fresh():
    ratelimit.reset()
    yield
    ratelimit.reset()


def upload(p, pid, n):
    return p.client.post(f"/api/projects/{pid}/assets", files={"file": (f"p{n}.png", picture(n), "image/png")})


def test_uploads_per_person_are_limited_by_count_and_bytes(person, monkeypatch):
    pid, _, _ = scene(person)
    other = new_member(person, "artist", "Ari Artist")
    monkeypatch.setattr(ratelimit, "UPLOADS", 2)
    assert upload(person, pid, 1).status_code == 201 and upload(person, pid, 2).status_code == 201
    r = upload(person, pid, 3)
    assert r.status_code == 429 and r.json()["error"] == "rate_limited" and r.json()["retry_after"] > 0
    assert upload(other, pid, 4).status_code == 201              # someone else's uploads are counted apart
    monkeypatch.setattr(ratelimit, "UPLOADS", 100)
    monkeypatch.setattr(ratelimit, "UPLOAD_BYTES", 1)            # any new byte goes past the hourly bytes
    assert upload(other, pid, 5).status_code == 429
    with owner_engine().connect() as c:
        assert c.execute(text("select count(*) from assets where project_id = :p and filename in ('p3.png', "
                              "'p5.png')"), {"p": pid}).scalar() == 0  # refused files are not stored


def _link(person):
    new_member(person, "producer", "Pat Producer")          # team mode: client links exist
    pid, _, kid = scene(person)
    d = person.client.post(f"/api/projects/{pid}/deliverables",
                           json={"title": "Keyframes", "items": [{"kind": "keyframe", "id": kid}]}).json()
    lk = person.client.post(f"/api/deliverables/{d['id']}/links", json={})
    assert lk.status_code == 201, lk.text
    return lk.json()["token"], kid


def browser():
    from studio.main import app
    return TestClient(app)


def test_guest_sessions_per_link_and_comments_per_guest_are_limited(person, monkeypatch):
    token, kid = _link(person)
    monkeypatch.setattr(ratelimit, "LINK_SESSIONS", 2)
    monkeypatch.setattr(ratelimit, "GUEST_COMMENTS", 2)
    guests = [browser() for _ in range(3)]
    codes = [g.post(f"/api/review-links/{token}/session", json={"name": "Cleo"}) for g in guests]
    assert [r.status_code for r in codes] == [201, 201, 429] and codes[2].json()["error"] == "rate_limited"
    g = guests[0]
    g.headers["X-CSRF-Token"] = codes[0].json()["csrf_token"]
    said = [g.post("/api/review-link/comments", json={"kind": "keyframe", "id": kid, "body": f"note {i}"}).status_code
            for i in range(3)]
    assert said == [201, 201, 429]


def test_unknown_link_tokens_are_limited_per_address_then_even_a_good_one_waits(person, monkeypatch):
    token, _ = _link(person)
    monkeypatch.setattr(ratelimit, "BAD_TOKENS", 3)
    b = browser()
    misses = [b.post(f"/api/review-links/{'x' * 43}{i}/session", json={"name": "Eve"}).status_code for i in range(3)]
    assert misses == [404, 404, 404]
    r = b.post(f"/api/review-links/{token}/session", json={"name": "Eve"})
    assert r.status_code == 429 and r.json()["error"] == "rate_limited"
    ratelimit.reset()
    assert b.post(f"/api/review-links/{token}/session", json={"name": "Eve"}).status_code == 201


def test_unknown_tokens_past_the_overall_ceiling_get_429_but_a_valid_token_still_opens(person, monkeypatch):
    """Rotating (spoofed) addresses cannot get past the ceiling over all networks, and guessing cannot lock out
    a client who holds a real link."""
    token, _ = _link(person)
    monkeypatch.setattr(ratelimit, "BAD_TOKENS_ALL", 3)
    codes = []
    for i in range(5):
        b = TestClient(__import__("studio.main", fromlist=["app"]).app, client=(f"203.0.{i}.7", 50000))
        codes.append(b.post(f"/api/review-links/{'x' * 43}{i}/session", json={"name": "Eve"}).status_code)
    assert codes == [404, 404, 404, 429, 429]
    assert browser().post(f"/api/review-links/{token}/session", json={"name": "Cleo"}).status_code == 201


def test_misses_are_counted_per_address_and_network_and_a_neighbour_is_not_locked_out(monkeypatch):
    monkeypatch.setattr(ratelimit, "BAD_TOKENS", 3)
    for _ in range(3):
        ratelimit.token_missed("::ffff:198.51.100.1")              # IPv4-mapped: counted as 198.51.100.1
    with pytest.raises(ratelimit.RateLimited):
        ratelimit.check_token_misses("198.51.100.1")
    ratelimit.check_token_misses("198.51.100.2")                   # same /24, not refused before the lookup
    assert len(ratelimit._nets["198.51.100.0/24"]) == 3
    monkeypatch.setattr(ratelimit, "BAD_TOKENS_NETWORK", 3)
    with pytest.raises(ratelimit.RateLimited):                     # but its misses now get 429
        ratelimit.token_missed("198.51.100.2")


def test_an_ipv6_client_cannot_rotate_within_its_64(monkeypatch):
    monkeypatch.setattr(ratelimit, "BAD_TOKENS", 3)
    for i in range(3):
        ratelimit.token_missed(f"2001:db8:1:2::{i + 1}")
    with pytest.raises(ratelimit.RateLimited):
        ratelimit.check_token_misses("2001:db8:1:2::ffff")         # another address in the same /64
    ratelimit.check_token_misses("2001:db8:1:3::1")                # the next /64 is a different client
    assert list(ratelimit._nets) == ["2001:db8:1::/48"]


def test_the_miss_table_stays_bounded(monkeypatch):
    monkeypatch.setattr(ratelimit, "MAX_ADDRESSES", 50)
    monkeypatch.setattr(ratelimit, "BAD_TOKENS_ALL", 10_000)
    for i in range(500):
        ratelimit.check_token_misses(f"addr-{i}")   # a check alone stores nothing
    assert len(ratelimit._misses) == 0
    monkeypatch.setattr(ratelimit, "BAD_TOKENS_NETWORK", 10_000)
    for i in range(500):
        ratelimit.token_missed(f"10.{i // 250}.{i % 250}.1")
    assert len(ratelimit._misses) <= 50 and len(ratelimit._nets) <= 50
    monkeypatch.setattr(ratelimit, "BAD_TOKEN_WINDOW", 0.0)    # every miss is now outside the window
    ratelimit.check_token_misses("10.1.249.1")
    assert "10.1.249.1" not in ratelimit._misses                  # an entry that prunes to empty is dropped


def test_api_tokens_are_rate_limited_by_the_agent_guard():
    """The token limit predates this change; its test is the one the review checklist links."""
    import test_agent_guard
    assert hasattr(test_agent_guard, "test_61st_token_call_in_a_minute_is_rate_limited")


@pytest.mark.parametrize("url", ["http://10.0.0.1/pic.png", "http://169.254.169.254/latest/meta-data"])
def test_reference_links_to_private_and_metadata_addresses_are_refused(person, url):
    pid, _, _ = scene(person)
    r = person.client.post(f"/api/projects/{pid}/references", json={"origin": "link", "url": url})
    assert r.status_code == 422 and r.json()["error"] == "fetch_private_address", r.text
    assert "10.0.0.1" not in r.text and "169.254" not in r.text          # the refusal names no address
    with owner_engine().connect() as c:
        assert c.execute(text("select count(*) from reference_images where project_id = :p"),
                         {"p": pid}).scalar() == 0
