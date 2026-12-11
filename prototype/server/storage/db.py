# SPDX-License-Identifier: AGPL-3.0-or-later
"""The database adapter.

The app writes portable SQL with named parameters (`:film`, `:key`) and calls only:

    db.execute(sql, params)      -> rowcount
    db.query(sql, params)        -> list[dict]
    db.one(sql, params)          -> dict | None
    with db.transaction(): ...   -> all-or-nothing

Each engine is a subclass registered under a URL scheme:

    sqlite:///data/studio.db           built in (stdlib), relative to the studio folder
    sqlite:////abs/path/studio.db      absolute path
    postgresql://user:pw@host/db       needs `pip install psycopg[binary]`
    mysql://user:pw@host/db            needs `pip install pymysql`

Add another engine with @register("scheme"). Keep SQL portable: TEXT/INTEGER/REAL columns,
ISO-8601 timestamps as TEXT, no engine-specific upserts in app code.
"""
import contextlib, pathlib, re, sqlite3, threading
from urllib.parse import urlparse, unquote

_ENGINES: dict[str, type["Database"]] = {}
_NAMED = re.compile(r"(?<!:):([A-Za-z_][A-Za-z0-9_]*)")


def register(*schemes):
    def deco(cls):
        for s in schemes:
            _ENGINES[s] = cls
        return cls
    return deco


def open_database(url: str, base: pathlib.Path) -> "Database":
    if not url:
        raise ValueError("storage.database.url is empty")
    scheme = urlparse(url).scheme.split("+")[0]
    cls = _ENGINES.get(scheme)
    if cls is None:
        raise ValueError(f"no database adapter for '{scheme}://' (known: {sorted(_ENGINES)})")
    return cls(url, base)


class Database:
    """Interface. Subclasses implement _connect, _paramstyle and describe."""
    placeholder = "named"  # how this driver spells :name — see _translate

    def __init__(self, url: str, base: pathlib.Path):
        self.url = url
        self._local = threading.local()
        self._tx_lock = threading.RLock()

    # --- to implement -------------------------------------------------------------
    def _connect(self):
        raise NotImplementedError

    def describe(self) -> dict:
        raise NotImplementedError

    # --- shared -------------------------------------------------------------------
    def _conn(self):
        c = getattr(self._local, "conn", None)
        if c is None:
            c = self._local.conn = self._connect()
            self._local.depth = 0
        return c

    def _translate(self, sql: str) -> str:
        if self.placeholder == "pyformat":
            return _NAMED.sub(r"%(\1)s", sql.replace("%", "%%"))
        return sql

    def _run(self, sql, params):
        cur = self._conn().cursor()
        cur.execute(self._translate(sql), params or {})
        return cur

    def execute(self, sql: str, params: dict | None = None) -> int:
        cur = self._run(sql, params)
        n = cur.rowcount
        if not self._in_tx():
            self._conn().commit()
        return n

    def query(self, sql: str, params: dict | None = None) -> list[dict]:
        cur = self._run(sql, params)
        cols = [d[0] for d in cur.description or []]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def one(self, sql: str, params: dict | None = None) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def script(self, sql: str) -> None:
        """Run several `;`-separated statements (migrations). No parameters."""
        for stmt in (s.strip() for s in sql.split(";")):
            if stmt:
                self._run(stmt, None)
        if not self._in_tx():
            self._conn().commit()

    def _in_tx(self) -> bool:
        return getattr(self._local, "depth", 0) > 0

    @contextlib.contextmanager
    def transaction(self):
        conn = self._conn()
        self._local.depth = getattr(self._local, "depth", 0) + 1
        try:
            yield self
            self._local.depth -= 1
            if self._local.depth == 0:
                conn.commit()
        except BaseException:
            self._local.depth = 0
            conn.rollback()
            raise

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None


@register("sqlite")
class SQLite(Database):
    placeholder = "named"  # sqlite3 understands :name natively

    def __init__(self, url, base):
        super().__init__(url, base)
        u = urlparse(url)
        raw = unquote((u.netloc or "") + u.path)
        if raw in ("", "/:memory:", ":memory:"):
            self.path = ":memory:"
        else:
            # sqlite:///rel/path -> path "/rel/path" -> relative; sqlite:////abs -> "//abs" -> absolute
            p = pathlib.Path(raw[1:] if raw.startswith("/") else raw)
            self.path = str(p if p.is_absolute() else base / p)
            pathlib.Path(self.path).parent.mkdir(parents=True, exist_ok=True)

    def _connect(self):
        c = sqlite3.connect(self.path, timeout=30, isolation_level="DEFERRED",
                            check_same_thread=False)
        c.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            c.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer
        return c

    def describe(self):
        return {"engine": "sqlite", "path": self.path}


@register("postgresql", "postgres")
class Postgres(Database):
    placeholder = "pyformat"

    def _connect(self):
        try:
            import psycopg
        except ImportError as e:
            raise RuntimeError("postgres needs `pip install psycopg[binary]`") from e
        return psycopg.connect(self.url.replace("postgresql+psycopg", "postgresql"))

    def describe(self):
        u = urlparse(self.url)
        return {"engine": "postgresql", "host": u.hostname, "database": u.path.lstrip("/")}


@register("mysql")
class MySQL(Database):
    placeholder = "pyformat"

    def _connect(self):
        try:
            import pymysql
        except ImportError as e:
            raise RuntimeError("mysql needs `pip install pymysql`") from e
        u = urlparse(self.url)
        return pymysql.connect(host=u.hostname, port=u.port or 3306, user=unquote(u.username or ""),
                               password=unquote(u.password or ""), database=u.path.lstrip("/"))

    def describe(self):
        u = urlparse(self.url)
        return {"engine": "mysql", "host": u.hostname, "database": u.path.lstrip("/")}
