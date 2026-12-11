# SPDX-License-Identifier: AGPL-3.0-or-later
"""The model catalogue: every model the loaded providers offer, and whether a company can use it.

`sync()` rebuilds the global `model_catalog` table from the registry (owner role; the app role may only
read it). It runs at start-up and again whenever the registry is reloaded. Availability is decided per
company: the provider loaded, and its account is saved when the provider needs one.
"""
from __future__ import annotations

import dataclasses
import logging
import threading
import uuid

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session as DB

from studio.generation.providers import registry
from studio.generation.providers.contract import ModelSpec

log = logging.getLogger("studio.providers")
_synced_lock = threading.Lock()
_synced: tuple | None = None


@dataclasses.dataclass
class CatalogModel:
    spec: ModelSpec
    provider_id: str
    provider_label: str
    requires_account: bool
    available: bool = False
    reason: str | None = None  # why not available


def all_specs() -> list[tuple[registry.ProviderEntry, ModelSpec]]:
    out = []
    for e in registry.entries().values():
        for m in e.models():
            out.append((e, m))
    return out


def sync(force: bool = False) -> int:
    """Rebuild model_catalog from the loaded providers. Returns the number of models written.
    Never raises: a database that is not there yet (before migrations) is logged and skipped."""
    global _synced
    from studio.db import owner_engine
    from studio.generation.models import ModelCatalog
    specs = all_specs()
    fingerprint = tuple(sorted(m.model_dump_json() for _, m in specs))
    with _synced_lock:
        if not force and _synced == fingerprint:
            return len(specs)
        try:
            with owner_engine().begin() as c:
                exists = c.execute(text("select to_regclass('public.model_catalog')")).scalar()
                if exists is None:
                    return 0
                ids = [m.model_id for _, m in specs]
                c.execute(delete(ModelCatalog).where(ModelCatalog.model_id.not_in(ids)) if ids
                          else delete(ModelCatalog))
                for e, m in specs:
                    row = dict(model_id=m.model_id, provider_id=e.id, label=m.label, kind=m.kind,
                               operations=m.operations, max_refs=m.max_refs, supports_seed=m.supports_seed,
                               supports_cancel=m.supports_cancel, price_basis=m.price_basis, notes=m.notes,
                               requires_account=bool(getattr(e.provider, "requires_account", True)))
                    stmt = insert(ModelCatalog).values(**row)
                    c.execute(stmt.on_conflict_do_update(
                        index_elements=[ModelCatalog.model_id],
                        set_={**{k: v for k, v in row.items() if k != "model_id"}, "updated_at": text("now()")}))
        except Exception as e:  # noqa: BLE001 - start-up must survive a missing or unreachable database
            log.warning("model catalogue not rebuilt: %s", str(e).splitlines()[0][:300])
            return 0
        _synced = fingerprint
    return len(specs)


def configured_providers(db: DB, company_id: uuid.UUID) -> set[str]:
    from studio.generation.models import ProviderAccount
    return set(db.scalars(select(ProviderAccount.provider_id).where(ProviderAccount.company_id == company_id)))


def for_company(db: DB, company_id: uuid.UUID) -> list[CatalogModel]:
    """Every model with its availability for this company (the company must be set on `db`)."""
    configured = configured_providers(db, company_id)
    out: list[CatalogModel] = []
    for e in registry.entries().values():
        extra = []
        hook = getattr(e.provider, "company_models", None)
        if callable(hook):
            try:
                extra = list(hook(db, company_id))
            except Exception as ex:  # noqa: BLE001
                log.warning("provider %s company_models failed: %s", e.id, ex)
        for m in e.models() + extra:
            needs = bool(getattr(e.provider, "requires_account", True))
            cm = CatalogModel(m, e.id, e.label, needs)
            if not e.loaded:
                cm.reason = f"Provider {e.id} failed to load: {e.error}"
            elif needs and e.id not in configured:
                hint = getattr(e.provider, "account_hint", None)  # e.g. a hosted vendor: "add your key"
                cm.reason = (f"Provider {e.label} is not configured: {hint}." if hint else
                             f"Provider {e.label} is not configured: add its account in Settings → Providers.")
            else:
                cm.available = True
            out.append(cm)
    return out


def find(db: DB, company_id: uuid.UUID, model_id: str) -> CatalogModel | None:
    for cm in for_company(db, company_id):
        if cm.spec.model_id == model_id:
            return cm
    return None
