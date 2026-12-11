# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for quote tests: make quotes for mock runs through the service, set budgets, record spend."""
import dataclasses
import uuid
from decimal import Decimal

from sqlalchemy import text

from studio.db import owner_engine, tenant_session
from studio.generation import quotes
from studio.generation.models import Quote
from studio.generation.providers.contract import GenRequest


@dataclasses.dataclass
class FakeAuth:
    company_id: uuid.UUID
    user_id: uuid.UUID
    via: str = "session"


def auth_of(person) -> FakeAuth:
    return FakeAuth(uuid.UUID(person.company_id), uuid.UUID(person.me["user"]["id"]))


def mock_runs(n: int, price: float = 0.0, model: str = "mock:image", prompt: str = "a lamp room") -> list:
    params = {"mock_price_usd": price} if price else {}
    return [quotes.RunSpec(GenRequest(model_id=model, operation="image.generate", prompt=prompt, seed=1000 + i,
                                      width=64, height=64, params=params)) for i in range(n)]


def make_quote(person, pid: str, n: int = 1, price: float = 0.0, **kw) -> str:
    with tenant_session(person.company_id) as db:
        q = quotes.create(db, auth_of(person), uuid.UUID(pid), purpose=kw.pop("purpose", "test"),
                          runs=mock_runs(n, price), **kw)
        return str(q.id)


def quote_row(person, qid) -> Quote:
    with tenant_session(person.company_id) as db:
        q = db.get(Quote, uuid.UUID(str(qid)))
        db.expunge(q)
        return q


def set_budget(person, pid: str, usd=None, gpu_hours=None):
    r = person.client.put(f"/api/projects/{pid}/budget",
                          json={"stage_id": None, "credits_usd": usd, "gpu_hours": gpu_hours})
    assert r.status_code == 200, r.text


def spend(person, pid: str, usd: float, gpu_seconds: float = 0):
    from studio import usage
    with tenant_session(person.company_id) as db:
        usage.record(db, company_id=person.company_id, source="generation", provider="mock", model="mock:image",
                     ref_kind="test_spend", ref_id=uuid.uuid4().hex, cost_usd=Decimal(str(usd)),
                     gpu_seconds=gpu_seconds, project_id=pid, stage_kind="generation")


def age_quote(qid, minutes: int = 16):
    with owner_engine().begin() as c:
        c.execute(text("update quotes set expires_at = now() - make_interval(mins => :m) where id = :q"),
                  {"m": minutes, "q": str(qid)})


def jobs_of_quote(person, qid) -> list:
    with tenant_session(person.company_id) as db:
        return list(db.execute(text("select id, state, input from jobs where input->>'quote_id' = :q"),
                               {"q": str(qid)}))
