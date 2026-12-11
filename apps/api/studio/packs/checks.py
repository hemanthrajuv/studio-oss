# SPDX-License-Identifier: AGPL-3.0-or-later
"""Declarative pack tests: `packs/<name>/tests/*.yaml`, run by `python -m studio.packs test`.

A test file holds a list under `tests:`; each test names a rule, optionally the entries it applies to
(`entries: [id, ...]`, default: every entry of the rule's kind) and the rule's parameters:

    tests:
      - rule: rubric_weights_sum_to_one
      - rule: rubric_criteria
        entries: [keyframe-basics]
        keys: [gaze, identity, outfit, prop_count, scale, morph]
      - rule: prompt_renders
        expect: ["exactly as in the reference"]
      - rule: no_brand_names
      - rule: max_words
        field: phrase
        max: 30

Every failure names the pack, the entry and the rule. Pack tests never call a real model: `run()` holds
the model gateway on the fake adapter for its whole duration (see `fake_model_only`).
"""
from __future__ import annotations

import contextlib
import dataclasses
import math
import os
import pathlib
import re
from collections.abc import Callable, Iterator
from typing import Any

import yaml

from studio.packs.schema import PLACEHOLDER, EntryBase
from studio.packs.validator import PackReport, pack_dirs, validate_pack


@dataclasses.dataclass(frozen=True)
class Result:
    pack: str
    rule: str
    entry: str | None
    ok: bool
    message: str = ""
    file: str | None = None  # the test file (relative to the pack), when the result came from one

    def __str__(self) -> str:
        status = "ok  " if self.ok else "FAIL"
        what = f"{self.pack}" + (f": {self.entry}" if self.entry else "")
        return f"{status} {what}: rule {self.rule}" + (f": {self.message}" if self.message else "")


@dataclasses.dataclass
class Test:
    rule: str
    file: str
    name: str | None
    entries: list[str] | None
    params: dict[str, Any]


# A rule takes (pack report, test, the selected entries) and returns (entry id, ok, message) triples.
RuleFn = Callable[[PackReport, Test, list[EntryBase]], list[tuple[str | None, bool, str]]]


@dataclasses.dataclass(frozen=True)
class Rule:
    fn: RuleFn
    kind: str | None  # default selection: every entry of this kind (None: every entry)
    params: frozenset[str] = frozenset()


RULES: dict[str, Rule] = {}


def rule(name: str, *, kind: str | None, params: tuple[str, ...] = ()) -> Callable[[RuleFn], RuleFn]:
    def wrap(fn: RuleFn) -> RuleFn:
        RULES[name] = Rule(fn, kind, frozenset(params))
        return fn
    return wrap


# --- rules -----------------------------------------------------------------------------------------

@rule("rubric_weights_sum_to_one", kind="rubric", params=("tolerance",))
def _weights(report, test, entries):
    tol = float(test.params.get("tolerance", 1e-6))
    out = []
    for e in entries:
        total = e.weight_sum()
        ok = math.isclose(total, 1.0, abs_tol=tol)
        out.append((e.id, ok, f"weights sum to {total:g}" + ("" if ok else ", expected 1")))
    return out


@rule("rubric_criteria", kind="rubric", params=("keys",))
def _criteria(report, test, entries):
    want = list(test.params.get("keys") or [])
    out = []
    for e in entries:
        have = [c.key for c in e.criteria]
        missing, extra = [k for k in want if k not in have], [k for k in have if k not in want]
        msg = "; ".join(filter(None, [missing and f"missing {', '.join(missing)}",
                                      extra and f"unexpected {', '.join(extra)}"]))
        out.append((e.id, not msg, msg or f"criteria are {', '.join(have)}"))
    return out


@rule("prompt_renders", kind="prompt", params=("expect", "forbid"))
def _renders(report, test, entries):
    expect = [str(x) for x in test.params.get("expect") or []]
    forbid = [str(x) for x in test.params.get("forbid") or []]
    out = []
    for e in entries:
        if not e.samples:
            out.append((e.id, False, "no samples to render (add `samples:` with a value per variable)"))
            continue
        problems = []
        for i, sample in enumerate(e.samples, 1):
            try:
                text = e.render(sample)
            except KeyError as err:
                problems.append(f"sample {i}: {err.args[0]}")
                continue
            if PLACEHOLDER.search(text) or "{{" in text:
                problems.append(f"sample {i}: placeholders left in the rendered text")
            problems += [f"sample {i}: expected {p!r}" for p in expect if p.lower() not in text.lower()]
            problems += [f"sample {i}: must not contain {p!r}" for p in forbid if p.lower() in text.lower()]
        out.append((e.id, not problems, "; ".join(problems) or f"{len(e.samples)} sample(s) render"))
    return out


# Camera, lens, film-stock and lighting-gear brands: in a generation prompt they show up in frame as
# objects and lettering (craft/house-lessons.md, "Prompt writing").
BRANDS = ("arri", "alexa", "red komodo", "red v-raptor", "panavision", "cooke", "zeiss", "leica", "canon",
          "nikon", "sony", "fujifilm", "fuji", "hasselblad", "blackmagic", "panasonic", "lumix", "gopro",
          "dji", "kodak", "portra", "ektachrome", "cinestill", "ilford", "sigma", "tamron", "angenieux",
          "aputure", "godox", "profoto", "kino flo", "astera", "iphone", "steadicam", "technocrane")


@rule("no_brand_names", kind=None, params=("field", "extra"))
def _brands(report, test, entries):
    """Default: every entry with a `phrase` (presets); `field: text` checks prompts and notes."""
    field = test.params.get("field", "phrase")
    words = list(BRANDS) + [str(w).lower() for w in test.params.get("extra") or []]
    pattern = re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b", re.I)
    out = []
    for e in entries:
        value = getattr(e, field, None)
        if not isinstance(value, str):
            if test.entries is not None:
                out.append((e.id, False, f"has no text field {field!r}"))
            continue
        found = sorted({m.group(1).lower() for m in pattern.finditer(value)})
        out.append((e.id, not found, f"{field} names {', '.join(found)}" if found else ""))
    return out


@rule("max_words", kind=None, params=("field", "max"))
def _max_words(report, test, entries):
    field, limit = test.params.get("field"), test.params.get("max")
    if not field or not isinstance(limit, int):
        return [(None, False, "max_words needs `field` and an integer `max`")]
    out = []
    for e in entries:
        value = getattr(e, field, None)
        if not isinstance(value, str):
            if test.entries is not None:  # named explicitly: the field must be there
                out.append((e.id, False, f"has no text field {field!r}"))
            continue  # otherwise the rule covers the entries that have the field
        n = len(value.split())
        out.append((e.id, n <= limit, f"{field} has {n} words" + ("" if n <= limit else f", max {limit}")))
    return out


@rule("benchmarks_reference_scenarios", kind="benchmark")
def _bench_scenarios(report, test, entries):
    keys = {s.key for s in report.of_kind("scenario")}
    return [(e.id, e.scenario in keys,
             "" if e.scenario in keys else f"scenario {e.scenario!r} is not a scenario in this pack")
            for e in entries]


@rule("one_default_scenario", kind="scenario")
def _one_default(report, test, entries):
    defaults = [e.id for e in entries if e.default]
    ok = len(defaults) == 1
    return [(None, ok, f"default scenarios: {', '.join(defaults) or 'none'}" + ("" if ok else ", expected one"))]


@rule("linked_source", kind=None)
def _linked(report, test, entries):
    """Every entry cites at least one public page by link (other sources may be books or our own notes)."""
    return [(e.id, any(s.url for s in e.sources), "" if any(s.url for s in e.sources)
             else "no source with a link") for e in entries]


# --- running ---------------------------------------------------------------------------------------

@contextlib.contextmanager
def fake_model_only() -> Iterator[None]:
    """Hold the model gateway on the fake adapter (STUDIO_ENV=test refuses every real source)."""
    from studio.config import get_settings
    keys = ("STUDIO_ENV", "STUDIO_LLM_ADAPTER")
    saved = {k: os.environ.get(k) for k in keys}
    os.environ.update({"STUDIO_ENV": "test", "STUDIO_LLM_ADAPTER": "fake"})
    get_settings.cache_clear()
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        get_settings.cache_clear()


def read_tests(report: PackReport) -> tuple[list[Test], list[Result]]:
    tests: list[Test] = []
    errors: list[Result] = []
    folder = report.path / "tests"
    if not folder.is_dir():
        return tests, errors
    for path in sorted(p for p in folder.iterdir() if p.suffix in (".yaml", ".yml")):
        rel = path.relative_to(report.path).as_posix()

        def bad(msg: str) -> None:
            errors.append(Result(report.name, "test-file", None, False, f"{rel}: {msg}", rel))
        try:
            data = yaml.safe_load(path.read_text())
        except yaml.YAMLError as e:
            bad(f"not valid YAML: {e}")
            continue
        items = data.get("tests") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            bad("needs `tests:`, a list of tests")
            continue
        for i, item in enumerate(items, 1):
            if not isinstance(item, dict) or not isinstance(item.get("rule"), str):
                bad(f"test {i} needs a `rule`")
                continue
            item = dict(item)
            name, entries = item.pop("name", None), item.pop("entries", None)
            if entries is not None and (not isinstance(entries, list)
                                        or not all(isinstance(x, str) for x in entries)):
                bad(f"test {i}: entries must be a list of entry ids")
                continue
            tests.append(Test(item.pop("rule"), rel, name, entries, item))
    return tests, errors


def run_test(report: PackReport, test: Test) -> list[Result]:
    def result(entry: str | None, ok: bool, msg: str) -> Result:
        return Result(report.name, test.rule, entry, ok, msg, test.file)

    spec = RULES.get(test.rule)
    if spec is None:
        return [result(None, False, f"unknown rule (known: {', '.join(sorted(RULES))})")]
    unknown = sorted(set(test.params) - spec.params)
    if unknown:
        return [result(None, False, f"unknown parameter(s) {', '.join(unknown)}")]
    if test.entries is not None:
        chosen, missing = [], []
        for eid in test.entries:
            e = report.entry(eid)
            (chosen.append(e) if e is not None else missing.append(eid))
        if missing:
            return [result(eid, False, "no such entry in this pack") for eid in missing]
        wrong = [e.id for e in chosen if spec.kind and e.kind != spec.kind]
        if wrong:
            return [result(eid, False, f"rule applies to {spec.kind} entries") for eid in wrong]
    else:
        chosen = [le.entry for le in report.entries if spec.kind is None or le.entry.kind == spec.kind]
    return [result(eid, ok, msg) for eid, ok, msg in spec.fn(report, test, chosen)]


@dataclasses.dataclass
class PackRun:
    report: PackReport
    results: list[Result]

    @property
    def ok(self) -> bool:
        return self.report.ok and all(r.ok for r in self.results)


def run_pack(path: pathlib.Path) -> PackRun:
    report = validate_pack(path)
    results = [Result(report.name, "format", i.entry, False, f"{i.file or ''}{': ' if i.file else ''}{i.message}",
                      i.file) for i in report.issues]
    if report.ok:
        results.append(Result(report.name, "format", None, True, f"{len(report.entries)} entries valid"))
        tests, errors = read_tests(report)
        results += errors
        for test in tests:
            results += run_test(report, test)
    return PackRun(report, results)


def run(root: pathlib.Path) -> list[PackRun]:
    """Validate and test every pack under `root` (or `root` itself when it is a pack)."""
    with fake_model_only():
        return [run_pack(p) for p in pack_dirs(pathlib.Path(root))]
