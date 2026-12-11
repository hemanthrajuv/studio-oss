# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core 2.2: provider keys encrypted at rest, masked on read, redacted from logs, rotatable."""
import logging
import uuid

import pytest
from sqlalchemy import text

from peoplehelpers import new_member
from studio.db import owner_session, tenant_session
from studio.generation.providers import credentials, registry
from studio.generation.providers.contract import TestResult

SECRET = "sk-live-" + uuid.uuid4().hex  # unique per run, so a hit anywhere is this test's key


class EchoProvider:
    """A provider whose test call fails with its own key in the error (as careless vendors do)."""
    id = "echo"
    label = "Echo"
    requires_account = True

    def models(self):
        return []

    async def estimate(self, req, acct): ...
    async def generate(self, req, acct, ctx): ...
    async def status(self, h, acct): ...

    async def test(self, acct):
        logging.getLogger("echo.vendor").error("auth failed for key %s", acct.secret)
        return TestResult(ok=False, message=f"401 Unauthorized: invalid api key {acct.secret}")


@pytest.fixture
def echo():
    registry.reset()
    entries = registry.entries()
    entries["echo"] = registry.ProviderEntry("echo", "test", None, "tests:EchoProvider", provider=EchoProvider())
    yield
    registry.reset()


def _all_text(*responses) -> str:
    return "\n".join(r.text for r in responses)


def test_key_is_masked_encrypted_and_never_logged(echo, person, caplog, database):
    caplog.set_level(logging.DEBUG)
    put = person.client.put("/api/providers/echo/account", json={"secret": SECRET, "config": {"region": "eu"}})
    assert put.status_code == 200, put.text
    acct = put.json()["account"]
    assert acct["secret_last4"] == SECRET[-4:] and acct["has_secret"] and acct["updated_at"]
    listed = person.client.get("/api/providers")
    tested = person.client.post("/api/providers/echo/test")
    assert tested.status_code == 200 and tested.json()["ok"] is False
    assert "401 Unauthorized" in tested.json()["message"]  # the provider's real error, minus the key
    again = person.client.get("/api/providers")
    assert again.json()[[p["id"] for p in again.json()].index("echo")]["account"]["last_test"]["ok"] is False

    body = _all_text(put, listed, tested, again)
    assert SECRET not in body and SECRET[:-4] not in body
    assert SECRET not in caplog.text and credentials.REDACTED in caplog.text

    with database.connect() as c:  # at rest: ciphertext only
        row = c.execute(text("select secret_ct, secret_last4, config::text from provider_accounts "
                             "where company_id = :c and provider_id = 'echo'"), {"c": person.company_id}).one()
    assert SECRET.encode() not in bytes(row.secret_ct) and SECRET not in row.config
    with database.connect() as c:  # and never in a job record
        assert c.execute(text("select count(*) from jobs where input::text like :s or coalesce(error,'') like :s"),
                         {"s": f"%{SECRET}%"}).scalar() == 0


def test_replace_keep_and_remove(echo, person):
    person.client.put("/api/providers/echo/account", json={"secret": SECRET})
    kept = person.client.put("/api/providers/echo/account", json={"config": {"region": "us"}})
    assert kept.json()["account"]["secret_last4"] == SECRET[-4:]  # no secret sent: the saved one stays
    replaced = person.client.put("/api/providers/echo/account", json={"secret": "sk-other-key-9876"})
    assert replaced.json()["account"]["secret_last4"] == "9876"
    assert person.client.delete("/api/providers/echo/account").status_code == 204
    assert person.client.get("/api/providers").json()[0]["account"]["configured"] in (False, True)
    gone = {p["id"]: p for p in person.client.get("/api/providers").json()}["echo"]["account"]
    assert gone["configured"] is False


def test_only_owners_manage_providers(echo, person):
    producer = new_member(person, "producer")
    assert producer.client.get("/api/providers").status_code == 403
    r = producer.client.put("/api/providers/echo/account", json={"secret": SECRET})
    assert r.status_code == 403 and r.json()["permission"] == "providers.manage"


def test_other_company_cannot_open_a_copied_row(echo, person, other):
    person.client.put("/api/providers/echo/account", json={"secret": SECRET})
    a, b = uuid.UUID(person.company_id), uuid.UUID(other.company_id)
    with tenant_session(a) as db:
        row = credentials.get_row(db, a, "echo")
        ct, nonce = bytes(row.secret_ct), bytes(row.secret_nonce)
    with pytest.raises(credentials.CannotDecrypt):
        credentials.open_sealed(ct, nonce, b, "echo")


def test_rotate_key_keeps_secrets_decryptable(echo, person, monkeypatch):
    from studio.config import get_settings
    person.client.put("/api/providers/echo/account", json={"secret": SECRET})
    cid = uuid.UUID(person.company_id)
    old_key = get_settings().secret_key
    new_key = "rotated-" + uuid.uuid4().hex
    with owner_session() as db, db.begin():
        assert credentials.rotate(db, old_key, new_key) >= 1
    monkeypatch.setattr(get_settings(), "secret_key", new_key)
    with tenant_session(cid) as db:
        assert credentials.account(db, cid, "echo").secret == SECRET
    monkeypatch.setattr(get_settings(), "secret_key", old_key)
    with tenant_session(cid) as db, pytest.raises(credentials.CannotDecrypt):
        credentials.account(db, cid, "echo")
    # the test endpoint says so clearly instead of failing
    r = person.client.post("/api/providers/echo/test")
    assert r.status_code == 200 and "cannot be decrypted" in r.json()["message"]
    with owner_session() as db, db.begin():  # put it back for later tests in this run
        credentials.rotate(db, new_key, old_key)


def test_rotate_key_command(monkeypatch, capsys):
    from studio.generation.providers.__main__ import main
    monkeypatch.delenv("STUDIO_OLD_SECRET_KEY", raising=False)
    assert main(["rotate-key"]) == 2
    from studio.config import get_settings
    monkeypatch.setenv("STUDIO_OLD_SECRET_KEY", get_settings().secret_key)
    assert main(["rotate-key"]) == 0  # same key: rows already open with it, nothing to change
    assert "re-encrypted 0" in capsys.readouterr().out
