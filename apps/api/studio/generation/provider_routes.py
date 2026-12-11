# SPDX-License-Identifier: AGPL-3.0-or-later
"""Provider settings: which providers are installed, the company's accounts (masked), and a test call.

Secrets go in through PUT and never come back out: responses carry only the last four characters and
when the key was saved. These are workspace settings, not project content, so they are not written to a
project's activity log.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from studio.deps import Auth, DBDep, not_found, require
from studio.generation import perms
from studio.generation.providers import credentials, netguard, registry
from studio.generation.providers.contract import Account, ProviderError

router = APIRouter(tags=["providers"])
log = logging.getLogger("studio.providers")

Manage = Annotated[Auth, Depends(require(perms.PROVIDERS_MANAGE, project_param=None))]


class AccountOut(BaseModel):
    configured: bool
    config: dict[str, Any] = {}
    has_secret: bool = False
    secret_last4: str | None = None
    updated_at: dt.datetime | None = None
    updated_by: str | None = None
    last_test: dict[str, Any] | None = None


class ModelBrief(BaseModel):
    model_id: str
    label: str
    kind: str
    operations: list[str]


class ProviderOut(BaseModel):
    id: str
    label: str
    origin: str
    version: str | None
    loaded: bool
    error: str | None
    requires_account: bool
    supports_cancel: bool
    models: list[ModelBrief]
    account: AccountOut


class AccountIn(BaseModel):
    config: dict[str, Any] | None = Field(None, description="Non-secret settings, e.g. a ComfyUI base URL.")
    secret: str | None = Field(None, description="The API key. Leave out to keep the saved one.")


class TestOut(BaseModel):
    ok: bool
    message: str
    at: dt.datetime


def _account_out(row) -> AccountOut:
    if row is None:
        return AccountOut(configured=False)
    return AccountOut(configured=True, config=row.config or {}, has_secret=row.secret_ct is not None,
                      secret_last4=row.secret_last4, updated_at=row.updated_at,
                      updated_by=str(row.updated_by) if row.updated_by else None, last_test=row.last_test)


def _entry(provider_id: str) -> registry.ProviderEntry:
    e = registry.entries().get(provider_id)
    if e is None:
        raise not_found("No such provider.")
    return e


def _provider_out(db, auth: Auth, e: registry.ProviderEntry) -> ProviderOut:
    from studio.generation.providers.contract import supports_cancel
    return ProviderOut(
        id=e.id, label=e.label, origin=e.origin, version=e.version, loaded=e.loaded, error=e.error,
        requires_account=bool(getattr(e.provider, "requires_account", True)),
        supports_cancel=e.loaded and supports_cancel(e.provider),
        models=[ModelBrief(model_id=m.model_id, label=m.label, kind=m.kind, operations=m.operations)
                for m in e.models()],
        account=_account_out(credentials.get_row(db, auth.company_id, e.id)))


@router.get("/providers", response_model=list[ProviderOut])
def list_providers(auth: Manage, db: DBDep) -> list[ProviderOut]:
    """Installed providers, loaded or not (with the load error), and this workspace's accounts."""
    return [_provider_out(db, auth, e) for e in registry.entries().values()]


@router.put("/providers/{provider_id}/account", response_model=ProviderOut)
def save_account(provider_id: str, body: AccountIn, auth: Manage, db: DBDep) -> ProviderOut:
    """Save or replace the workspace's account. The key is encrypted; only its last four come back."""
    e = _entry(provider_id)
    config = body.config
    hook = getattr(e.provider, "validate_config", None)
    if config is not None and callable(hook):
        try:
            config = hook(config)
        except netguard.UnsafeURL as ex:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                {"error": "unsafe_url", "code": ex.code, "message": str(ex)}) from None
        except ValueError as ex:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                {"error": "invalid_config", "message": str(ex)[:300]}) from None
    elif config is None and callable(hook) and credentials.get_row(db, auth.company_id, e.id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            {"error": "invalid_config", "message": "This provider needs its settings (e.g. base_url)."})
    credentials.save(db, auth.company_id, e.id, config=config, secret=body.secret, user_id=auth.user.id)
    from studio.generation import catalog
    catalog.sync()
    return _provider_out(db, auth, e)


@router.delete("/providers/{provider_id}/account", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(provider_id: str, auth: Manage, db: DBDep) -> Response:
    e = _entry(provider_id)
    if not credentials.delete(db, auth.company_id, e.id):
        raise not_found("No account is saved for this provider.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/providers/{provider_id}/test", response_model=TestOut)
def test_account(provider_id: str, auth: Manage, db: DBDep) -> TestOut:
    """Call the provider with the saved account: 'connected' or the provider's own error."""
    e = _entry(provider_id)
    now = dt.datetime.now(dt.UTC)
    if not e.loaded:
        return TestOut(ok=False, message=f"The provider failed to load: {e.error}", at=now)
    try:
        acct = credentials.account(db, auth.company_id, e.id)
    except credentials.CannotDecrypt as ex:
        acct, result = None, (False, str(ex))
    else:
        result = None
    if result is None:
        if acct is None and getattr(e.provider, "requires_account", True):
            result = (False, "No account is saved for this provider.")
        else:
            acct = acct or Account(provider_id=e.id, company_id=str(auth.company_id))
            try:
                r = asyncio.run(e.provider.test(acct))
                result = (r.ok, r.message[:500])
            except ProviderError as ex:  # written by the provider for people: no upstream bodies
                result = (False, str(ex)[:500])
            except Exception as ex:  # noqa: BLE001 - details stay in the server log
                log.warning("provider %s test raised %s: %s", e.id, type(ex).__name__, ex)
                result = (False, "The test call failed; the details are in the server log.")
    ok, message = result[0], credentials.redact(result[1])
    row = credentials.get_row(db, auth.company_id, e.id)
    if row is not None:
        row.last_test = {"ok": ok, "message": message, "at": now.isoformat()}
        db.flush()
    log.info("provider %s test for company %s: %s", e.id, auth.company_id, message)
    return TestOut(ok=ok, message=message, at=now)
