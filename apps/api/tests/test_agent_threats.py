# SPDX-License-Identifier: AGPL-3.0-or-later
"""The agent threat model as data (agent-security 1.1): docs/security/agent-threats.yaml."""
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
YAML = ROOT / "docs" / "security" / "agent-threats.yaml"
PROSE = ROOT / "docs" / "security" / "agent-threat-model.md"


def change_design(name: str) -> pathlib.Path:
    """A change's design.md, live (openspec/changes/<name>) or archived (changes/archive/<date>-<name>,
    the newest if archived twice). Specs keep no design, so the archive is where it lives after archiving."""
    changes = ROOT / "openspec" / "changes"
    live = changes / name / "design.md"
    if live.exists():
        return live
    archived = sorted(changes.glob(f"archive/*-{name}/design.md"))
    assert archived, f"no design.md for {name} in openspec/changes or openspec/changes/archive"
    return archived[-1]


DESIGN = change_design("agent-security")


def load() -> dict:
    return yaml.safe_load(YAML.read_text())


def design_surfaces() -> list[str]:
    """Surface names from the design's threat model table (first column, header and rule skipped)."""
    text = DESIGN.read_text()
    table = text.split("### Threat model as data plus prose", 1)[1].split("###", 1)[0]
    rows = [ln for ln in table.splitlines() if ln.startswith("|")][2:]
    return [r.split("|")[1].strip() for r in rows]


def test_every_design_surface_has_a_threat():
    data = load()
    by_name = {s["name"]: s["id"] for s in data["surfaces"]}
    surfaces = design_surfaces()
    assert len(surfaces) >= 8
    missing = [s for s in surfaces if s not in by_name]
    assert not missing, f"surfaces in design.md but not in agent-threats.yaml: {missing}"
    threatened = {t["surface"] for t in data["threats"]}
    assert not set(by_name.values()) - threatened, "every surface needs at least one threat"


def test_every_control_id_is_known_and_used():
    data = load()
    known = [c["id"] for c in data["controls"]]
    assert len(known) == len(set(known)), "duplicate control id"
    used = set()
    for t in data["threats"]:
        assert re.fullmatch(r"T\d+", t["id"]), t["id"]
        assert t["surface"] in {s["id"] for s in data["surfaces"]}, t["id"]
        assert t["asset"] and t["threat"] and t["controls"], t["id"]
        unknown = set(t["controls"]) - set(known)
        assert not unknown, f"{t['id']} names unknown controls {sorted(unknown)}"
        used |= set(t["controls"])
    assert not set(known) - used, f"controls no threat uses: {sorted(set(known) - used)}"


def test_threat_ids_are_unique_and_the_prose_names_them():
    data = load()
    ids = [t["id"] for t in data["threats"]]
    assert len(ids) == len(set(ids))
    prose = PROSE.read_text()
    for tid in ids:
        assert re.search(rf"\b{tid}\b", prose), f"{tid} is not mentioned in agent-threat-model.md"
