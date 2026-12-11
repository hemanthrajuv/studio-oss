# SPDX-License-Identifier: AGPL-3.0-or-later
"""GET /api/ready: can this API serve? Database, object store (write, read, delete a probe) and schema.
Unauthenticated and free of tenant data; 503 names what is not usable. /api/health is liveness only."""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

router = APIRouter(tags=["system"])


class Ready(BaseModel):
    status: Literal["ready", "not ready"]
    checks: dict[str, str]


def _short(e: Exception) -> str:
    return f"{type(e).__name__}: {str(e).splitlines()[0][:200]}" if str(e) else type(e).__name__


def probe_objects() -> str:
    """Write, read back and delete a probe object: "ok", or what failed."""
    from studio.media.store import get_store
    try:
        store, key = get_store(), f"__ready__/{uuid.uuid4().hex}"
        store.put(key, b"ready", "text/plain")
        try:
            if store.get(key) != b"ready":
                raise RuntimeError("read back different bytes")
        finally:
            store.delete(key)
        return "ok"
    except Exception as e:  # noqa: BLE001 - any backend failure means not ready
        return f"unusable: {_short(e)}"


@router.get("/ready", response_model=Ready, responses={503: {"model": Ready}}, operation_id="ready")
def ready():
    from studio.db import DatabaseUnreachable, app_engine, check_database
    from studio.ops import schema

    checks: dict[str, str] = {}
    db_ok = False
    try:
        check_database(app_engine())
        checks["database"] = "ok"
        db_ok = True
    except (DatabaseUnreachable, RuntimeError) as e:
        checks["database"] = f"unreachable: {str(e).splitlines()[0][:200]}"
    checks["objects"] = probe_objects()
    if db_ok:
        try:
            at_head, words = schema.status()
            checks["schema"] = "ok" if at_head else words
        except Exception as e:  # noqa: BLE001
            checks["schema"] = f"unknown: {_short(e)}"
    else:
        checks["schema"] = "unknown: the database is unreachable"
    ok = all(v == "ok" for v in checks.values())
    body = {"status": "ready" if ok else "not ready", "checks": checks}
    return body if ok else JSONResponse(body, status_code=503)
