# SPDX-License-Identifier: AGPL-3.0-or-later
"""OpenAPI component names stay plain, so the generated web client keeps stable type names.

When two route modules define response or request models with the same class name, FastAPI renames both
in OpenAPI to `studio__<module path>__<Name>`, and the web client's types (apps/web `gen:api`) change
under it. Give each model a distinct name instead.

`Body_*` names are FastAPI's own for multipart bodies (they carry the path, hence `__`), not clashes.
`KNOWN` lists clashes that already existed when this test was added (2026-12-10), in modules other changes
own; it may only shrink: fix one and remove it here."""
from studio.main import app

KNOWN = {
    "studio__agent__routes__SettingsIn", "studio__agent__routes__SettingsOut",
    "studio__review__checks__SettingsIn", "studio__review__checks__SettingsOut",
    "studio__generation__settings_routes__SettingsOut",
    "studio__preproduction__breakdown__routes__RunIn", "studio__writing__routes__RunIn",
    "studio__preproduction__library__VerdictIn", "studio__review__routes__VerdictIn",
    "studio__references__routes__LinkIn", "studio__references__routes__LinkOut",
    "studio__review__clients__LinkIn", "studio__review__clients__LinkOut",
}


def clashes() -> set[str]:
    return {n for n in app.openapi()["components"]["schemas"] if "__" in n and not n.startswith("Body_")}


def test_no_new_schema_name_clashes():
    new = sorted(clashes() - KNOWN)
    assert not new, ("OpenAPI schema names clash (two models share a class name); rename one of each: "
                     + ", ".join(new))


def test_known_list_only_shrinks():
    gone = sorted(KNOWN - clashes())
    assert not gone, "These clashes are fixed; remove them from KNOWN: " + ", ".join(gone)
