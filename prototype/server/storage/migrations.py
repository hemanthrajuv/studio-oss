# SPDX-License-Identifier: AGPL-3.0-or-later
"""Schema migrations — numbered, append-only, portable SQL.

Never edit a migration that has shipped; add the next number. Each runs once, in order,
inside a transaction, and is recorded in schema_migrations.
"""

MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "assets index", """
        CREATE TABLE assets (
            id           TEXT PRIMARY KEY,
            film         TEXT NOT NULL,
            kind         TEXT NOT NULL,
            object_key   TEXT NOT NULL UNIQUE,
            content_type TEXT NOT NULL,
            size         INTEGER NOT NULL,
            etag         TEXT NOT NULL,
            meta         TEXT NOT NULL DEFAULT '{}',
            created_at   TEXT NOT NULL
        );
        CREATE INDEX assets_film_kind ON assets (film, kind)
    """),
]


def _ensure_table(db) -> None:
    db.script("""CREATE TABLE IF NOT EXISTS schema_migrations (
        version    INTEGER PRIMARY KEY,
        name       TEXT NOT NULL,
        applied_at TEXT NOT NULL
    )""")


def current(db) -> int:
    _ensure_table(db)
    row = db.one("SELECT MAX(version) AS v FROM schema_migrations")
    return (row or {}).get("v") or 0


def apply(db) -> list[int]:
    import datetime
    done = current(db)
    ran = []
    for version, name, sql in MIGRATIONS:
        if version <= done:
            continue
        with db.transaction():
            db.script(sql)
            db.execute("INSERT INTO schema_migrations (version, name, applied_at) "
                       "VALUES (:v, :n, :t)",
                       {"v": version, "n": name,
                        "t": datetime.datetime.now(datetime.timezone.utc).isoformat()})
        ran.append(version)
    return ran
