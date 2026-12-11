# SPDX-License-Identifier: AGPL-3.0-or-later
"""Organisations and projects routes."""
import uuid

from sqlalchemy import text


def test_new_account_lists_one_org_it_owns(person):
    r = person.client.get("/api/orgs")
    assert r.status_code == 200
    [org] = r.json()
    assert org["role"] == "owner" and org["active"] and org["id"] == person.org_id


def test_create_and_list_projects(person):
    assert person.client.get("/api/projects").json() == []
    p = person.project("The Count")
    assert p["title"] == "The Count" and p["kind"] == "film" and p["org_id"] == person.org_id
    second = person.project("Second")
    listed = person.client.get("/api/projects").json()
    assert [x["id"] for x in listed] == [second["id"], p["id"]]  # newest first
    assert person.client.get(f"/api/projects/{p['id']}").json()["title"] == "The Count"


def test_update_project(person):
    p = person.project()
    r = person.client.patch(f"/api/projects/{p['id']}", json={"title": "Renamed"})
    assert r.status_code == 200 and r.json()["title"] == "Renamed"
    assert person.client.patch(f"/api/projects/{p['id']}", json={"title": "  "}).status_code in (400, 422)


def test_create_project_needs_a_title(person):
    assert person.client.post("/api/projects", json={"title": ""}).status_code == 422
    assert person.client.post("/api/projects", json={"title": "   "}).status_code == 400


def test_other_tenants_project_is_404(person, other):
    theirs = other.project("Private film")
    assert person.client.get(f"/api/projects/{theirs['id']}").status_code == 404
    assert person.client.patch(f"/api/projects/{theirs['id']}", json={"title": "x"}).status_code == 404
    assert person.client.get(f"/api/projects/{uuid.uuid4()}").status_code == 404
    assert theirs["id"] not in {p["id"] for p in person.client.get("/api/projects").json()}
    assert other.client.get(f"/api/projects/{theirs['id']}").json()["title"] == "Private film"


def add_org(database, person, name: str, role: str = "producer") -> str:
    """A second organisation in the person's company (no route creates orgs in this change)."""
    with database.begin() as c:
        org = c.execute(text("insert into organisations (company_id, name) values (:c, :n) returning id"),
                        {"c": person.company_id, "n": name}).scalar()
        c.execute(text("insert into memberships (company_id, org_id, user_id, role) "
                       "select :c, :o, id, :r from users where email = :e"),
                  {"c": person.company_id, "o": org, "e": person.email, "r": role})
    return str(org)


def test_switch_org(database, person):
    first = person.project("In personal")
    second_org = add_org(database, person, "Agency")
    orgs = person.client.get("/api/orgs").json()
    assert {o["name"] for o in orgs} == {"Personal", "Agency"}

    r = person.client.post(f"/api/orgs/{second_org}/activate")
    assert r.status_code == 200 and r.json()["active_org_id"] == second_org
    assert person.client.get("/api/projects").json() == []
    made = person.project("In agency")
    assert made["org_id"] == second_org
    assert person.client.get("/api/auth/me").json()["active_org_id"] == second_org

    person.client.post(f"/api/orgs/{person.me['active_org_id']}/activate")
    assert [p["id"] for p in person.client.get("/api/projects").json()] == [first["id"]]


def test_switch_to_someone_elses_org_is_404(person, other):
    assert person.client.post(f"/api/orgs/{other.org_id}/activate").status_code == 404
    assert person.client.post(f"/api/orgs/{uuid.uuid4()}/activate").status_code == 404


def test_project_in_org_without_membership_is_404(database, person):
    """Same company, but an organisation the person does not belong to."""
    with database.begin() as c:
        org = c.execute(text("insert into organisations (company_id, name) values (:c, 'Hidden') returning id"),
                        {"c": person.company_id}).scalar()
        pid = c.execute(text("insert into projects (company_id, org_id, title) values (:c, :o, 'h') returning id"),
                        {"c": person.company_id, "o": org}).scalar()
    assert person.client.get(f"/api/projects/{pid}").status_code == 404


def test_signed_out_is_401(database):
    from conftest import Person
    anon = Person()
    assert anon.client.get("/api/projects").status_code == 401
    assert anon.client.get("/api/orgs").status_code == 401
