# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop 3.3: trace list with filters and totals, detail, payload and /jobs/{id}/trace."""
import uuid

from sqlalchemy import text

from peoplehelpers import new_member, uid
from studio.db import owner_engine
from studio.media.store import get_store


def _trace(company_id, project_id, *, status="done", kind="gen.run", cost="0.5", ms=1000, job_id=None,
           title="run"):
    with owner_engine().begin() as c:
        return str(c.execute(text(
            "insert into traces (company_id, project_id, job_id, kind, title, status, cost_usd, duration_ms) "
            "values (:c, :p, :j, :k, :t, :s, :cost, :ms) returning id"),
            {"c": company_id, "p": project_id, "j": job_id, "k": kind, "t": title, "s": status, "cost": cost,
             "ms": ms}).scalar())


def _span(company_id, trace_id, *, kind="step", name="step", parent=None, refs="{}", flag=False):
    with owner_engine().begin() as c:
        return str(c.execute(text(
            "insert into trace_spans (company_id, trace_id, parent_id, kind, name, refs, flag, input_excerpt) "
            "values (:c, :t, :p, :k, :n, cast(:r as jsonb), :f, 'start of it') returning id"),
            {"c": company_id, "t": trace_id, "p": parent, "k": kind, "n": name, "r": refs, "f": flag}).scalar())


def test_filters_and_totals(person):
    a, b = person.project("Film A"), person.project("Film B")
    cid = person.company_id
    _trace(cid, a["id"], status="failed", cost="1.25", ms=4000, title="a failed 1")
    _trace(cid, a["id"], status="failed", cost="0.75", ms=2000, kind="evals.run", title="a failed 2")
    _trace(cid, a["id"], status="done", title="a done")
    _trace(cid, b["id"], status="failed", title="b failed")

    r = person.client.get(f"/api/traces?project={a['id']}&status=failed")
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(t["title"] for t in body["traces"]) == ["a failed 1", "a failed 2"]
    assert body["totals"] == {"count": 2, "failed": 2, "cost_usd": "2.000000", "duration_ms": 6000}
    assert {t["project_title"] for t in body["traces"]} == {"Film A"}
    r = person.client.get(f"/api/traces?project={a['id']}&kind=evals.run").json()
    assert [t["title"] for t in r["traces"]] == ["a failed 2"]
    r = person.client.get(f"/api/traces?project={a['id']}").json()
    assert r["totals"]["count"] == 3 and r["totals"]["failed"] == 2
    # newest first
    assert r["traces"][0]["title"] == "a done"


def test_detail_spans_flags_and_job_trace(person):
    a = person.project()
    cid = person.company_id
    with owner_engine().begin() as c:
        job = c.execute(text("insert into jobs (company_id, project_id, kind, pool, state) "
                             "values (:c, :p, 'gen.run', 'gen', 'succeeded') returning id"),
                        {"c": cid, "p": a["id"]}).scalar()
    tid = _trace(cid, a["id"], job_id=job)
    root = _span(cid, tid, name="gen.run (attempt 1)")
    gen = _span(cid, tid, kind="generation", name="mock:video", parent=root, flag=True,
                refs='{"run_id": "r1", "payload_in": "traces/x/y/z-in.txt"}')
    _span(cid, tid, kind="human", name="rejected: looks_at_lens", refs='{"verdict": "rejected"}')

    d = person.client.get(f"/api/traces/{tid}").json()
    assert [s["kind"] for s in d["spans"]] == ["step", "generation", "human"]
    g = next(s for s in d["spans"] if s["id"] == gen)
    assert g["parent_id"] == root and g["flag"] is True and g["has_payload"] == {"in": True, "out": False}
    assert "payload_in" not in g["refs"] and g["refs"]["run_id"] == "r1"
    assert d["flagged"] == 1 and d["more_spans"] == 0
    assert person.client.get(f"/api/jobs/{job}/trace").json()["id"] == tid
    assert person.client.get(f"/api/jobs/{uuid.uuid4()}/trace").status_code == 404


def test_payload_loads_only_this_traces_keys(person):
    a = person.project()
    cid = person.company_id
    tid = _trace(cid, a["id"])
    key = f"traces/{cid}/{tid}/{uuid.uuid4()}-in.txt"
    get_store().put(key, ("A lighthouse at dawn. " * 600).encode(), "text/plain")
    sid = _span(cid, tid, refs=f'{{"payload_in": "{key}"}}')
    r = person.client.get(f"/api/traces/{tid}/spans/{sid}/payload?part=in")
    assert r.status_code == 200 and r.text.startswith("A lighthouse at dawn.") and len(r.text) > 8192
    assert r.headers["content-type"].startswith("text/plain")
    assert person.client.get(f"/api/traces/{tid}/spans/{sid}/payload?part=out").status_code == 404
    # a key that points outside this trace is never followed
    other = _trace(cid, a["id"])
    sneaky = _span(cid, other, refs=f'{{"payload_in": "{key}"}}')
    assert person.client.get(f"/api/traces/{other}/spans/{sneaky}/payload").status_code == 404
    # a span of one trace is not reachable under another
    assert person.client.get(f"/api/traces/{other}/spans/{sid}/payload").status_code == 404


def test_other_tenant_404_and_client_403(person, other):
    a = person.project()
    tid = _trace(person.company_id, a["id"])
    assert person.client.get(f"/api/traces/{tid}").status_code == 200
    assert other.client.get(f"/api/traces/{tid}").status_code == 404
    assert tid not in {t["id"] for t in other.client.get("/api/traces").json()["traces"]}

    client = new_member(person, "client", "Cleo Client")
    assert person.client.post(f"/api/projects/{a['id']}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code == 201
    assert client.client.get(f"/api/traces/{tid}").status_code == 403
    assert client.client.get("/api/traces").status_code == 403
