# SPDX-License-Identifier: AGPL-3.0-or-later
"""Accounts: sign up, sign in, sessions, sign out (specs/accounts)."""
import datetime as dt

from sqlalchemy import text

from conftest import PASSWORD, Person


def count_users(database, email):
    with database.connect() as c:
        return c.execute(text("select count(*) from users where email = :e"), {"e": email}).scalar()


def test_new_account_signed_in_with_personal_workspace(database):
    p = Person(name="Asha")
    r = p.signup()
    assert r.status_code == 201
    me = r.json()
    assert me["user"]["email"] == p.email and me["user"]["name"] == "Asha"
    [org] = me["orgs"]
    assert org["role"] == "owner" and org["active"] and me["active_org_id"] == org["id"]
    assert org["company_name"] == "Asha's studio"
    assert me["csrf_token"]
    cookie = r.headers["set-cookie"]
    assert "studio_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "studio_session" not in r.text  # the token is never in the body
    assert p.client.get("/api/auth/me").json()["user"]["id"] == me["user"]["id"]
    p.project("Day one")  # can create a project immediately


def test_duplicate_email_any_case_is_refused(person):
    dup = Person(email=person.email.upper())
    r = dup.signup(password="another password 1")
    assert r.status_code == 409
    assert person.name not in r.text and "exist" not in r.text.lower()


def test_weak_password_creates_nothing(database):
    p = Person()
    r = p.signup(password="short")
    assert r.status_code == 400 and "10 characters" in r.json()["detail"]
    assert count_users(database, p.email) == 0


def test_bad_email_is_refused(database):
    assert Person(email="not-an-email").signup().status_code == 400


def test_sign_in_and_generic_failure(person):
    fresh = Person(email=person.email)
    assert fresh.signin().status_code == 200
    assert fresh.client.get("/api/auth/me").status_code == 200
    wrong = Person(email=person.email).signin(password="wrong password!")
    unknown = Person().signin()
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "Email or password is incorrect."}


def test_sign_in_email_is_case_insensitive(person):
    assert Person().signin(email=person.email.upper()).status_code == 200


def test_rate_limit_after_ten_failures(person):
    p = Person(email=person.email)
    for _ in range(10):
        assert p.signin(password="wrong password!").status_code == 401
    r = p.signin()  # even the right password is refused while locked
    assert r.status_code == 429
    assert Person().signin(email=person.email).status_code == 429


def test_rate_limit_window_passes(database, person):
    p = Person(email=person.email)
    for _ in range(10):
        p.signin(password="wrong password!")
    with database.begin() as c:
        c.execute(text("update login_attempts set at = at - interval '16 minutes' where email = :e"),
                  {"e": person.email})
    assert p.signin().status_code == 200


def test_me_requires_session(database):
    assert Person().client.get("/api/auth/me").status_code == 401


def test_sign_out_here_keeps_other_sessions(person):
    laptop = Person(email=person.email)
    assert laptop.signin().status_code == 200
    assert person.client.post("/api/auth/signout").status_code == 204
    assert person.client.get("/api/auth/me").status_code == 401
    assert laptop.client.get("/api/auth/me").status_code == 200


def test_sign_out_everywhere(person):
    laptop = Person(email=person.email)
    laptop.signin()
    assert person.client.post("/api/auth/signout-all").status_code == 204
    assert person.client.get("/api/auth/me").status_code == 401
    assert laptop.client.get("/api/auth/me").status_code == 401


def test_session_expires_after_idle(database, person):
    with database.begin() as c:
        c.execute(text("update sessions set expires_at = now() - interval '1 second', "
                       "last_seen_at = now() - interval '31 days' "
                       "where user_id = (select id from users where email = :e)"), {"e": person.email})
    assert person.client.get("/api/auth/me").status_code == 401


def test_activity_slides_expiry(database, person):
    with database.begin() as c:
        c.execute(text("update sessions set last_seen_at = now() - interval '10 days', "
                       "expires_at = now() + interval '20 days' "
                       "where user_id = (select id from users where email = :e)"), {"e": person.email})
    assert person.client.get("/api/auth/me").status_code == 200
    with database.connect() as c:
        left = c.execute(text("select expires_at - now() from sessions where user_id = "
                              "(select id from users where email = :e)"), {"e": person.email}).scalar()
    assert left > dt.timedelta(days=29)


def test_password_is_hashed_with_argon2id(database, person):
    with database.connect() as c:
        h = c.execute(text("select password_hash from users where email = :e"), {"e": person.email}).scalar()
    assert h.startswith("$argon2id$") and PASSWORD not in h
