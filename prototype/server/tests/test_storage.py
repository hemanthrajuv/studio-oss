# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contract tests for the storage adapters. Run: python3 -m unittest discover -s server/tests

Every backend must pass the same tests; to check a cloud backend, point the env vars
(STUDIO_DATABASE_URL, STUDIO_OBJECTS_BACKEND=s3, ...) at a scratch database / bucket.
"""
import os, pathlib, sys, tempfile, threading, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from storage.db import open_database
from storage.objects import open_object_store
from storage import migrations


class DatabaseContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        url = os.environ.get("STUDIO_DATABASE_URL") or "sqlite:///t/studio.db"
        self.db = open_database(url, base=pathlib.Path(self.tmp.name))
        migrations.apply(self.db)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def row(self, i):
        return {"id": f"a{i}", "film": "the-count", "kind": "keyframe", "k": f"films/x/{i}.png",
                "c": "image/png", "s": 10, "e": "x", "t": "2026-11-30T00:00:00Z"}

    INSERT = ("INSERT INTO assets (id, film, kind, object_key, content_type, size, etag, created_at) "
              "VALUES (:id, :film, :kind, :k, :c, :s, :e, :t)")

    def test_sqlite_file_is_created_relative_to_base(self):
        if not self.db.url.startswith("sqlite"):
            self.skipTest("sqlite only")
        self.assertTrue(pathlib.Path(self.db.describe()["path"]).is_file())
        self.assertTrue(self.db.describe()["path"].startswith(self.tmp.name))

    def test_migrations_are_idempotent(self):
        self.assertEqual(migrations.apply(self.db), [])
        self.assertEqual(migrations.current(self.db), len(migrations.MIGRATIONS))

    def test_insert_query_one(self):
        self.assertEqual(self.db.execute(self.INSERT, self.row(1)), 1)
        got = self.db.one("SELECT film, size FROM assets WHERE id = :id", {"id": "a1"})
        self.assertEqual(got, {"film": "the-count", "size": 10})
        self.assertIsNone(self.db.one("SELECT id FROM assets WHERE id = :id", {"id": "nope"}))

    def test_transaction_rolls_back_on_error(self):
        with self.assertRaises(RuntimeError):
            with self.db.transaction():
                self.db.execute(self.INSERT, self.row(2))
                raise RuntimeError("boom")
        self.assertEqual(self.db.query("SELECT id FROM assets"), [])

    def test_nested_transaction_commits_once(self):
        with self.db.transaction():
            self.db.execute(self.INSERT, self.row(3))
            with self.db.transaction():
                self.db.execute(self.INSERT, self.row(4))
        self.assertEqual(len(self.db.query("SELECT id FROM assets")), 2)

    def test_threads_get_their_own_connection(self):
        errors = []
        def work(i):
            try:
                self.db.execute(self.INSERT, self.row(100 + i))
            except Exception as e:
                errors.append(e)
        ts = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(errors, [])
        self.assertEqual(len(self.db.query("SELECT id FROM assets")), 8)


class ObjectStoreContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = {"backend": os.environ.get("STUDIO_OBJECTS_BACKEND", "local"),
               "root": "objects", "bucket": os.environ.get("STUDIO_OBJECTS_BUCKET", "studio"),
               "endpoint_url": os.environ.get("STUDIO_OBJECTS_ENDPOINT"),
               "prefix": "test-run"}
        self.store = open_object_store(cfg, base=pathlib.Path(self.tmp.name))

    def tearDown(self):
        for o in self.store.list():
            self.store.delete(o.key)
        self.tmp.cleanup()

    def test_put_get_head_roundtrip(self):
        info = self.store.put("films/x/a.png", b"\x89PNG", "image/png")
        self.assertEqual((info.size, info.content_type), (4, "image/png"))
        self.assertEqual(self.store.get("films/x/a.png"), b"\x89PNG")
        self.assertEqual(self.store.head("films/x/a.png").etag, info.etag)

    def test_missing_key(self):
        self.assertIsNone(self.store.head("nope.txt"))
        self.assertFalse(self.store.exists("nope.txt"))
        with self.assertRaises(KeyError):
            self.store.get("nope.txt")

    def test_overwrite_and_delete(self):
        self.store.put("k.txt", b"one")
        self.store.put("k.txt", b"two")
        self.assertEqual(self.store.get("k.txt"), b"two")
        self.store.delete("k.txt")
        self.assertFalse(self.store.exists("k.txt"))
        self.store.delete("k.txt")  # deleting twice is fine, like S3

    def test_list_by_prefix(self):
        for k in ("films/a/1.png", "films/a/2.png", "films/b/1.png"):
            self.store.put(k, b"x")
        self.assertEqual([o.key for o in self.store.list("films/a/")],
                         ["films/a/1.png", "films/a/2.png"])
        self.assertEqual(len(self.store.list()), 3)

    def test_rejects_unsafe_keys(self):
        for bad in ("../escape.txt", "/abs.txt", "a/../../b", "a//b", ""):
            with self.assertRaises(ValueError, msg=bad):
                self.store.put(bad, b"x")


if __name__ == "__main__":
    unittest.main()
