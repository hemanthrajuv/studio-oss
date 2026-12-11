# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena 1.3: arena.vote, arena.manage and evals.label registered per role, and enforced for clients."""
import uuid

from peoplehelpers import new_member
from studio.evals import perms
from studio.people.permissions import PERMISSIONS, Role

# design.md "Endpoints (under /api) and permissions", column order O P D A E R C
TABLE = """
arena.vote    1111110
arena.manage  1110000
evals.label   1110010
"""


def test_evals_and_arena_permissions_per_role():
    for line in TABLE.strip().splitlines():
        name, bits = line.split()
        assert PERMISSIONS[name] == frozenset(r for r, b in zip(Role, bits) if b == "1"), name
    assert (perms.ARENA_VOTE, perms.ARENA_MANAGE, perms.EVALS_LABEL) == ("arena.vote", "arena.manage", "evals.label")


def test_client_gets_403_on_arena_pools_and_label_items(person):
    client = new_member(person, "client", "Cleo Client")
    for path, permission in (("/api/arena/pools", "arena.vote"),
                             (f"/api/label-tasks/{uuid.uuid4()}/next", "evals.label")):
        r = client.client.get(path)
        assert r.status_code == 403, (path, r.text)
        assert r.json()["permission"] == permission
