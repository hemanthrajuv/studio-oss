# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pack format and validator (learning-loop 2.1). No database: fixture packs are written to tmp_path."""
import pathlib
import textwrap

import pytest

from studio.config import REPO_ROOT
from studio.packs import validate_all, validate_pack

REPO_PACKS = REPO_ROOT / "packs"


def write(root: pathlib.Path, files: dict[str, str]) -> pathlib.Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text).lstrip())
    return root


MANIFEST = """
    name: demo
    version: 1.0.0
    licence: CC-BY-4.0
    description: A fixture pack.
"""

PRESET = """
    id: cu
    kind: preset
    title: Close-up
    group: size
    label: Close-up
    phrase: close-up, the face fills the frame
    why: Shows emotion in detail.
    match: {size: [CU, close-up]}
    sources:
      - title: Close-up
        url: https://en.wikipedia.org/wiki/Close-up
"""

RUBRIC = """
    id: keyframe-basics
    kind: rubric
    title: Keyframe basics
    pass_threshold: 0.7
    applies_to: [keyframe]
    criteria:
      - {key: gaze, name: Gaze, how: Nobody looks into the lens., weight: 0.6, critical: true}
      - {key: identity, name: Identity, how: Faces match the lock., weight: 0.4}
    sources: ["House lessons, craft/house-lessons.md"]
"""

PROMPT_MD = """
    ---
    id: keyframe-generic
    kind: prompt
    title: Generic keyframe
    key: keyframe.generic
    model_families: [image]
    variables: [subject, place]
    samples:
      - {subject: a woman with a lamp, place: a mine tunnel}
    sources:
      - title: Image prompting
        url: https://developers.openai.com/api/docs/guides/image-prompting
    ---
    {{subject}} in {{place}}, outfit exactly as in the reference picture.
"""


@pytest.fixture
def pack(tmp_path):
    return write(tmp_path / "demo", {"pack.yaml": MANIFEST, "entries/cu.yaml": PRESET,
                                     "entries/rubric.yaml": RUBRIC, "entries/keyframe.md": PROMPT_MD})


def test_valid_pack_passes(pack):
    r = validate_pack(pack)
    assert r.ok, [str(i) for i in r.issues]
    assert {e.entry.id: e.entry.kind for e in r.entries} == {
        "cu": "preset", "keyframe-basics": "rubric", "keyframe-generic": "prompt"}
    prompt = r.entry("keyframe-generic")
    assert prompt.text.startswith("{{subject}} in {{place}}")
    assert prompt.render({"subject": "Nell", "place": "a tunnel"}).startswith("Nell in a tunnel")
    assert str(r.entry("cu").sources[0].url) == "https://en.wikipedia.org/wiki/Close-up"
    assert r.manifest.version == "1.0.0" and len(r.digest) == 64


def test_missing_source_fails_naming_the_entry(pack):
    (pack / "entries/cu.yaml").write_text(PRESET.split("    sources:")[0])
    r = validate_pack(pack)
    assert not r.ok
    assert [str(i) for i in r.issues] == [
        "demo/entries/cu.yaml: entry 'cu': sources: every entry needs at least one source"]


def test_empty_sources_fail_too(pack):
    (pack / "entries/cu.yaml").write_text(textwrap.dedent(PRESET).split("sources:")[0] + "sources: []\n")
    r = validate_pack(pack)
    assert [i.entry for i in r.issues] == ["cu"] and "at least one source" in r.issues[0].message


def test_problems_are_collected_not_stopped_at_first(pack):
    (pack / "entries/bad.yaml").write_text(textwrap.dedent("""
        entries:
          - {id: x1, kind: poster, title: X, sources: [a]}
          - {id: x2, kind: note, title: X, sources: [a]}
          - {id: cu, kind: note, title: dup, text: t, sources: [a]}
    """))
    msgs = [str(i) for i in validate_pack(pack).issues]
    assert any("'x1': kind 'poster' is not one of preset, rubric" in m for m in msgs)
    assert any("'x2': text: Field required" in m for m in msgs)
    assert any("'cu': id 'cu' is also used in entries/" in m for m in msgs)


@pytest.mark.parametrize("bad, message", [
    ("weight: 0.6", "weight: Input should be greater than 0"),
    ("pass_threshold: 0.7", "pass_threshold: Input should be less than or equal to 1"),
    ("how: Faces match the lock.", "needs a question, how or guidance"),
    ("key: identity", "criterion keys repeat: gaze"),
    ("title: Keyframe basics", "extra_field: Extra inputs are not permitted"),
])
def test_rubric_rules(pack, bad, message):
    swap = {"weight: 0.6": "weight: 0", "pass_threshold: 0.7": "pass_threshold: 1.5",
            "how: Faces match the lock.": "how: ''", "key: identity": "key: gaze",
            "title: Keyframe basics": "title: Keyframe basics\n    extra_field: 1"}[bad]
    (pack / "entries/rubric.yaml").write_text(textwrap.dedent(RUBRIC.replace(bad, swap, 1)))
    issues = validate_pack(pack).issues
    assert any(message in i.message for i in issues), [str(i) for i in issues]


def test_prompt_variables_must_match_text(pack):
    (pack / "entries/keyframe.md").write_text(textwrap.dedent(PROMPT_MD).lstrip().replace("{{place}}", "a place"))
    issues = validate_pack(pack).issues
    assert any("declared variables not in the text: place" in i.message for i in issues)


def test_markdown_body_only_for_text_kinds(pack):
    (pack / "entries/n.md").write_text("---\nid: n\nkind: preset\ntitle: N\nsources: [a]\n---\nbody\n")
    assert any("Markdown body is only for kinds note, prompt" in i.message for i in validate_pack(pack).issues)


def test_manifest_problems(tmp_path):
    p = write(tmp_path / "other", {"pack.yaml": MANIFEST + "    id: nope\n", "entries/cu.yaml": PRESET})
    msgs = [i.message for i in validate_pack(p).issues]
    assert "id 'nope' must equal name 'demo'" in msgs
    p = write(tmp_path / "demo2", {"pack.yaml": "name: demo2\nversion: 1\n", "entries/cu.yaml": PRESET})
    msgs = [i.message for i in validate_pack(p).issues]
    assert "licence: Field required" in msgs and "description: Field required" in msgs
    assert not validate_pack(tmp_path / "missing").ok


def test_listed_files_must_exist(tmp_path):
    p = write(tmp_path / "demo", {"pack.yaml": MANIFEST + "    files: [cu.yaml, gone.yaml]\n", "cu.yaml": PRESET})
    r = validate_pack(p)
    assert [i.message for i in r.issues] == ["files: 'gone.yaml' does not exist"]


def test_scenario_and_benchmark(tmp_path):
    p = write(tmp_path / "demo", {"pack.yaml": MANIFEST, "entries/s.yaml": """
        entries:
          - id: character-close-up
            kind: scenario
            title: Character close-up
            key: character-close-up
            label: Character close-up
            match: {size: [CU], people: {min: 1}}
            sources: [a]
          - id: general
            kind: scenario
            title: General
            key: general
            label: General
            sources: [a]
          - id: bench-x
            kind: benchmark
            title: X on arena
            scenario: character-close-up
            model: wan-3.0
            benchmark: Arena
            metric: Elo
            score: 1171
            date: 2026-12-10
            sources: [a]
    """})
    msgs = [i.message for i in validate_pack(p).issues]
    assert msgs == ["a scenario needs match rules unless it is the default"]


def test_yaml_citation_with_colon_reads_as_text(tmp_path):
    p = write(tmp_path / "demo", {"pack.yaml": MANIFEST + "    sources:\n      - McKee, Story (1997): scenes turn\n",
                                  "entries/cu.yaml": PRESET})
    r = validate_pack(p)
    assert r.ok and r.manifest.sources[0].title == "McKee, Story (1997): scenes turn"


def test_packs_root_lists_each_pack(pack):
    write(pack.parent / "broken", {"pack.yaml": "name: broken\n"})
    reports = validate_all(pack.parent)
    assert [(r.name, r.ok) for r in reports] == [("broken", False), ("demo", True)]


def test_development_stages_packs_fit_the_format():
    """story-rubric and story-craft (development-stages) validate as they are in the repo."""
    reports = {r.name: r for r in validate_all(REPO_PACKS)}
    for name in ("story-rubric", "story-craft"):
        assert reports[name].ok, [str(i) for i in reports[name].issues]
    rubric = reports["story-rubric"].entry("story-rubric")
    assert rubric.pass_threshold == 0.70 and [c.key for c in rubric.criteria][0] == "hook"
    assert {e.entry.id for e in reports["story-craft"].entries} == {"premise", "script", "critique"}
