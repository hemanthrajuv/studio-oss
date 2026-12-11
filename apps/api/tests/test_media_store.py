# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contract tests for the object store adapters, ported from prototype/server/tests/test_storage.py.

Every backend must pass the same tests. The local backend always runs; to check an S3-compatible
store, set STUDIO_TEST_OBJECTS_BACKEND=s3 (plus STUDIO_TEST_OBJECTS_BUCKET / _ENDPOINT and the
standard AWS credentials) pointing at a scratch bucket.
"""
import io
import os
import pathlib

import pytest

from studio.media.store import ObjectStore, check_key, open_object_store

BACKENDS = ["local"] + (["s3"] if os.environ.get("STUDIO_TEST_OBJECTS_BACKEND") == "s3" else [])


@pytest.fixture(params=BACKENDS)
def store(request, tmp_path) -> ObjectStore:
    cfg = {"backend": request.param, "root": "objects",
           "bucket": os.environ.get("STUDIO_TEST_OBJECTS_BUCKET", "studio"),
           "endpoint_url": os.environ.get("STUDIO_TEST_OBJECTS_ENDPOINT"), "prefix": "test-run"}
    s = open_object_store(cfg, base=tmp_path)
    yield s
    for o in s.list():
        s.delete(o.key)


def test_put_get_head_roundtrip(store):
    info = store.put("films/x/a.png", b"\x89PNG", "image/png")
    assert (info.size, info.content_type) == (4, "image/png")
    assert store.get("films/x/a.png") == b"\x89PNG"
    assert store.head("films/x/a.png").etag == info.etag


def test_put_stream_and_open(store):
    data = os.urandom(3 * (1 << 20) + 7)  # several chunks
    info = store.put_stream("big/blob.bin", io.BytesIO(data), "application/octet-stream")
    assert info.size == len(data)
    with store.open("big/blob.bin") as f:
        assert f.read() == data


def test_missing_key(store):
    assert store.head("nope.txt") is None
    assert not store.exists("nope.txt")
    with pytest.raises(KeyError):
        store.get("nope.txt")


def test_overwrite_and_delete(store):
    store.put("k.txt", b"one")
    store.put("k.txt", b"two")
    assert store.get("k.txt") == b"two"
    store.delete("k.txt")
    assert not store.exists("k.txt")
    store.delete("k.txt")  # deleting twice is fine, like S3


def test_list_by_prefix(store):
    for k in ("films/a/1.png", "films/a/2.png", "films/b/1.png"):
        store.put(k, b"x")
    assert [o.key for o in store.list("films/a/")] == ["films/a/1.png", "films/a/2.png"]
    assert len(store.list()) == 3


@pytest.mark.parametrize("bad", ["../escape.txt", "/abs.txt", "a/../../b", "a//b", "", "a\\b", "a\0b"])
def test_rejects_unsafe_keys(store, bad):
    with pytest.raises(ValueError):
        store.put(bad, b"x")


def test_check_key_accepts_tenant_layout():
    assert check_key("c0ffee/project/asset") == "c0ffee/project/asset"


def test_local_files_stay_under_root(tmp_path):
    s = open_object_store({"backend": "local", "root": "objects"}, base=tmp_path)
    s.put("a/b.txt", b"hi", "text/plain")
    path = s.local_path("a/b.txt")
    assert path.read_bytes() == b"hi" and (tmp_path / "objects") in path.parents
    assert s.local_path("missing.txt") is None


def test_unknown_backend():
    with pytest.raises(ValueError, match="no object store backend"):
        open_object_store({"backend": "ftp"}, base=pathlib.Path("."))
