# SPDX-License-Identifier: AGPL-3.0-or-later
"""Project member and share changes are written to the project's activity log."""
from sqlalchemy import text

from peoplehelpers import new_member, uid

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 40


def entries(database, project_id):
    with database.connect() as c:
        return c.execute(text("select verb, item_type, item_id, summary, data from activity "
                              "where project_id = :p order by id"), {"p": project_id}).all()


def test_member_and_share_changes_are_logged(database, person):
    client = new_member(person, "client", "Cleo Client")
    project = person.project("Logged")
    pid = project["id"]
    base = f"/api/projects/{pid}/members"
    assert person.client.post(base, json={"user_id": uid(client), "role": "client"}).status_code == 201
    asset = person.client.post(f"/api/projects/{pid}/assets", files={"file": ("cut.png", PNG, "image/png")}).json()
    s = person.client.post(f"/api/projects/{pid}/shares", json={
        "user_id": uid(client), "items": [{"item_type": "asset", "item_id": asset["id"]}]}).json()[0]
    assert person.client.post(f"/api/shares/{s['id']}/revoke").status_code == 200
    assert person.client.patch(f"{base}/{uid(client)}", json={"role": "reviewer"}).status_code == 200
    assert person.client.delete(f"{base}/{uid(client)}").status_code == 204
    # member and share changes only: the asset upload above is logged too ("uploaded", since c425dac)
    got = [(v, t) for v, t, *_ in entries(database, pid) if t == "member" or (t == "asset" and v in ("shared", "revoked"))]
    assert got == [("added", "member"), ("shared", "asset"), ("revoked", "asset"),
                   ("changed_role", "member"), ("removed", "member")]
    rows = {v: (i, summ, d) for v, t, i, summ, d in entries(database, pid)}
    assert rows["shared"][0] == asset["id"] and "cut.png" in rows["shared"][1] and "Cleo Client" in rows["shared"][1]
    assert rows["changed_role"][2] == {"from": "client", "to": "reviewer"}
