# SPDX-License-Identifier: AGPL-3.0-or-later
"""Storage — one database and one object store, both chosen by config.

    storage.db()       -> Database     (sqlite today; any SQL engine by changing the URL)
    storage.objects()  -> ObjectStore  (a local folder today; S3 / R2 / MinIO by config)

Nothing else in the app imports a driver. To move to the cloud, change config.json
("storage") or the env vars STUDIO_DATABASE_URL / STUDIO_OBJECTS_BACKEND — no code changes.
"""
import os, pathlib, threading

from .db import Database, open_database
from .objects import ObjectStore, open_object_store
from . import migrations

ROOT = pathlib.Path(__file__).resolve().parents[2]
_lock = threading.Lock()
_db: Database | None = None
_objects: ObjectStore | None = None


def settings(cfg: dict) -> dict:
    """The effective storage settings: config.json, overridden by environment variables."""
    s = cfg.get("storage", {})
    d = dict(s.get("database", {}))
    o = dict(s.get("objects", {}))
    d["url"] = os.environ.get("STUDIO_DATABASE_URL") or d.get("url")
    for key, env in (("backend", "STUDIO_OBJECTS_BACKEND"), ("bucket", "STUDIO_OBJECTS_BUCKET"),
                     ("root", "STUDIO_OBJECTS_ROOT"), ("endpoint_url", "STUDIO_OBJECTS_ENDPOINT"),
                     ("region", "STUDIO_OBJECTS_REGION"), ("prefix", "STUDIO_OBJECTS_PREFIX")):
        if os.environ.get(env):
            o[key] = os.environ[env]
    return {"database": d, "objects": o}


def init(cfg: dict) -> None:
    """Open both stores and bring the schema up to date. Safe to call more than once."""
    global _db, _objects
    s = settings(cfg)
    with _lock:
        if _db is None:
            _db = open_database(s["database"]["url"], base=ROOT)
            migrations.apply(_db)
        if _objects is None:
            _objects = open_object_store(s["objects"], base=ROOT)


def db() -> Database:
    if _db is None:
        raise RuntimeError("storage.init(config) has not been called")
    return _db


def objects() -> ObjectStore:
    if _objects is None:
        raise RuntimeError("storage.init(config) has not been called")
    return _objects


def status() -> dict:
    return {"database": db().describe(), "objects": objects().describe(),
            "schema_version": migrations.current(db())}


def close() -> None:
    global _db, _objects
    with _lock:
        if _db is not None:
            _db.close()
        _db, _objects = None, None


__all__ = ["Database", "ObjectStore", "init", "db", "objects", "status", "close", "settings"]
