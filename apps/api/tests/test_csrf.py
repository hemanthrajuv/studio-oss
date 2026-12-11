# SPDX-License-Identifier: AGPL-3.0-or-later
"""Request forgery protection on unsafe methods (specs/accounts)."""
from sqlalchemy import text


def project_count(database, person):
    with database.connect() as c:
        return c.execute(text("select count(*) from projects where company_id = :c"),
                         {"c": person.company_id}).scalar()


def test_missing_token_is_403_and_changes_nothing(database, person):
    del person.client.headers["X-CSRF-Token"]
    r = person.client.post("/api/projects", json={"title": "Forged"})
    assert r.status_code == 403
    assert project_count(database, person) == 0
    assert person.client.post("/api/auth/signout").status_code == 403
    assert person.client.get("/api/auth/me").status_code == 200  # still signed in


def test_wrong_token_is_403(database, person):
    person.client.headers["X-CSRF-Token"] = "not-the-token"
    assert person.client.post("/api/projects", json={"title": "Forged"}).status_code == 403
    assert person.client.patch("/api/projects/00000000-0000-0000-0000-000000000000",
                               json={"title": "x"}).status_code == 403
    assert project_count(database, person) == 0


def test_foreign_origin_is_403(database, person):
    r = person.client.post("/api/projects", json={"title": "Forged"},
                           headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert project_count(database, person) == 0


def test_foreign_origin_signin_is_403(person):
    from conftest import Person
    r = Person(email=person.email).client.post(
        "/api/auth/signin", json={"email": person.email, "password": "x" * 12},
        headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_valid_request_passes(database, person):
    for origin in (None, "http://localhost:3000", "http://testserver"):
        headers = {"Origin": origin} if origin else {}
        r = person.client.post("/api/projects", json={"title": "Fine"}, headers=headers)
        assert r.status_code == 201, (origin, r.text)
    assert project_count(database, person) == 3


def test_safe_methods_need_no_token(person):
    del person.client.headers["X-CSRF-Token"]
    assert person.client.get("/api/projects").status_code == 200
