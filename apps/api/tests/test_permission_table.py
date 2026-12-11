# SPDX-License-Identifier: AGPL-3.0-or-later
"""The permission table: roles, register(), and the initial rows from design.md."""
import pytest

from studio.people import permissions as perms
from studio.people.permissions import PERMISSIONS, Role, register

# design.md "Permission table", column order O P D A E R C; "1" = ✓ (✓¹ for client counts as ✓)
DESIGN = """
workspace.manage       1000000
members.view           1111110
members.manage         1100000
members.manage_owners  1000000
projects.view          1111111
projects.create        1110000
projects.edit          1110000
projects.delete        1100000
content.edit           1111100
content.approve        1110000
generation.run         1111100
comments.create        1111111
shares.manage          1100000
spend.view_all         1100000
spend.view_own         1111110
"""


def design_table() -> dict[str, frozenset[Role]]:
    out = {}
    for line in DESIGN.strip().splitlines():
        name, bits = line.split()
        out[name] = frozenset(r for r, b in zip(Role, bits) if b == "1")
    return out


def test_seven_roles():
    assert [r.value for r in Role] == ["owner", "producer", "director", "artist", "editor", "reviewer",
                                       "client"]


def test_initial_table_matches_design():
    table = design_table()
    assert {k: PERMISSIONS[k] for k in table} == table


def test_registering_a_duplicate_raises():
    with pytest.raises(perms.DuplicatePermission):
        register("content.edit", [Role.owner], "again")
    assert PERMISSIONS["content.edit"] == design_table()["content.edit"]


def test_register_and_allows():
    name = "test.only_permission"
    try:
        assert register(name, ["owner", Role.director], "test") == name
        assert perms.allows("director", name) and not perms.allows(Role.artist, name)
        assert name in perms.permissions_of("owner")
    finally:
        PERMISSIONS.pop(name, None)
        perms.DESCRIPTIONS.pop(name, None)


def test_unknown_role_is_rejected():
    with pytest.raises(ValueError):
        register("test.bad_role", ["member"], "member is not a role")
    assert "test.bad_role" not in PERMISSIONS


def test_unregistered_permission_is_an_error():
    with pytest.raises(KeyError):
        perms.allows("owner", "no.such_permission")
