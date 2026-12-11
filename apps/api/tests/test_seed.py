# SPDX-License-Identifier: AGPL-3.0-or-later
"""Seed command (specs/local-run: sample data)."""
from sqlalchemy import text

from conftest import Person
from studio import seed
from studio.media import sniff


def counts(database):
    with database.connect() as c:
        return c.execute(text("""
            select (select count(*) from users where email = 'demo@studio.local'),
                   (select count(*) from projects p join users u on u.id = p.created_by
                     where u.email = 'demo@studio.local'),
                   (select count(*) from assets a join users u on u.id = a.created_by
                     where u.email = 'demo@studio.local')""")).one()


def test_seed_twice_leaves_one_demo_account(database, monkeypatch, capsys):
    monkeypatch.setenv("STUDIO_SEED_PASSWORD", "demo password 123")
    seed.main()
    first = capsys.readouterr().out
    assert "Seeded: account, project, image." in first and "demo password 123" in first
    assert tuple(counts(database)) == (1, 1, 1)
    seed.main()
    second = capsys.readouterr().out
    assert "Already seeded; nothing changed." in second and "demo password 123" not in second
    assert tuple(counts(database)) == (1, 1, 1)

    demo = Person(email="demo@studio.local")
    assert demo.signin(password="demo password 123").status_code == 200
    [project] = demo.client.get("/api/projects").json()
    [asset] = demo.client.get(f"/api/projects/{project['id']}/assets").json()
    url = demo.client.get(f"/api/assets/{asset['id']}/url").json()["url"]
    r = demo.client.get(url)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_placeholder_is_a_png():
    data = seed.placeholder_png(32, 18)
    assert sniff.sniff(data[:4096]) == "image/png"
