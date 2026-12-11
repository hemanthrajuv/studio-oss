# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read a pack folder and validate it against the format, collecting every problem rather than the first.

    report = validate_pack(path)      # one pack folder (holds pack.yaml)
    reports = validate_all(root)      # a packs root (each sub-folder a pack) or one pack folder

A report names each problem with the file and entry it came from, so a contributor can fix it without
reading code. A pack with any problem is invalid as a whole: the loader installs none of its entries.
"""
from __future__ import annotations

import dataclasses
import hashlib
import pathlib
import re
from typing import Any

import yaml
from pydantic import ValidationError

from studio.packs.schema import KIND_MODELS, KINDS, MARKDOWN_BODY_KINDS, EntryBase, Manifest

ENTRY_SUFFIXES = (".yaml", ".yml", ".md")
FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)(.*)\Z", re.S)


@dataclasses.dataclass(frozen=True)
class Issue:
    pack: str
    file: str | None  # path relative to the pack folder
    entry: str | None
    message: str

    def __str__(self) -> str:
        where = self.pack + (f"/{self.file}" if self.file else "")
        if self.entry:
            where += f": entry {self.entry!r}"
        return f"{where}: {self.message}"


@dataclasses.dataclass(frozen=True)
class LoadedEntry:
    entry: EntryBase
    file: str        # relative to the pack folder
    file_sha256: str


@dataclasses.dataclass
class PackReport:
    name: str                       # the folder name (the manifest name when valid)
    path: pathlib.Path
    manifest: Manifest | None = None
    entries: list[LoadedEntry] = dataclasses.field(default_factory=list)
    issues: list[Issue] = dataclasses.field(default_factory=list)
    digest: str = ""                # sha256 over every file in the pack, for change detection

    @property
    def ok(self) -> bool:
        return self.manifest is not None and not self.issues

    def entry(self, entry_id: str) -> EntryBase | None:
        return next((e.entry for e in self.entries if e.entry.id == entry_id), None)

    def of_kind(self, kind: str) -> list[EntryBase]:
        return [e.entry for e in self.entries if e.entry.kind == kind]

    def add(self, file: str | None, entry: str | None, message: str) -> None:
        self.issues.append(Issue(self.name, file, entry, message))


def is_pack(path: pathlib.Path) -> bool:
    return (path / "pack.yaml").is_file()


def pack_dirs(root: pathlib.Path) -> list[pathlib.Path]:
    """The pack folders under `root`, or `[root]` when root is itself a pack."""
    root = pathlib.Path(root)
    if is_pack(root):
        return [root]
    if not root.is_dir():
        raise FileNotFoundError(f"no packs folder at {root}")
    return sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))


def validate_all(root: pathlib.Path) -> list[PackReport]:
    return [validate_pack(p) for p in pack_dirs(root)]


def _errors(e: ValidationError, *, entry: bool = True) -> list[str]:
    out = []
    for err in e.errors():
        loc = ".".join(str(x) for x in err["loc"])
        if entry and err["loc"] == ("sources",) and err["type"] in ("missing", "too_short"):
            out.append("sources: every entry needs at least one source")
            continue
        msg = err["msg"].removeprefix("Value error, ")
        out.append(f"{loc}: {msg}" if loc else msg)
    return out


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _digest(pack: pathlib.Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in pack.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        h.update(f.relative_to(pack).as_posix().encode() + b"\0" + _sha(f.read_bytes()).encode() + b"\n")
    return h.hexdigest()


def _read_yaml(report: PackReport, rel: str, text: str) -> Any:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as e:
        report.add(rel, None, f"not valid YAML: {e}")
        return None


def read_manifest(report: PackReport) -> Manifest | None:
    path = report.path / "pack.yaml"
    if not path.is_file():
        report.add(None, None, "not a pack: pack.yaml is missing")
        return None
    data = _read_yaml(report, "pack.yaml", path.read_text())
    if data is None:
        if not report.issues:
            report.add("pack.yaml", None, "is empty")
        return None
    if not isinstance(data, dict):
        report.add("pack.yaml", None, "must be a mapping")
        return None
    try:
        manifest = Manifest.model_validate(data)
    except ValidationError as e:
        for msg in _errors(e, entry=False):
            report.add("pack.yaml", None, msg)
        return None
    # a folder starting with "_" is never installed (a template); its name drops the underscore
    if manifest.name != report.path.name.lstrip("_"):
        report.add("pack.yaml", None, f"name {manifest.name!r} must equal the folder name {report.path.name!r}")
    return manifest


def entry_files(report: PackReport, manifest: Manifest) -> list[str]:
    pack = report.path
    if manifest.files is not None:
        files = []
        for rel in manifest.files:
            p = (pack / rel).resolve()
            if not p.is_relative_to(pack.resolve()):
                report.add("pack.yaml", None, f"files: {rel!r} is outside the pack")
            elif not p.is_file():
                report.add("pack.yaml", None, f"files: {rel!r} does not exist")
            elif p.suffix not in ENTRY_SUFFIXES:
                report.add("pack.yaml", None, f"files: {rel!r} is not .yaml, .yml or .md")
            else:
                files.append(rel)
        return files
    folder = pack / "entries"
    if not folder.is_dir():
        report.add(None, None, "no entries: add an entries/ folder or list files in pack.yaml")
        return []
    return sorted(p.relative_to(pack).as_posix() for p in folder.rglob("*")
                  if p.is_file() and p.suffix in ENTRY_SUFFIXES)


def _raw_entries(report: PackReport, rel: str, text: str) -> list[dict]:
    """The entry mappings a file holds (Markdown: front matter + body as `text`)."""
    if rel.endswith(".md"):
        m = FRONT_MATTER.match(text)
        if not m:
            report.add(rel, None, "Markdown entries start with YAML front matter between --- lines")
            return []
        data = _read_yaml(report, rel, m.group(1))
        if not isinstance(data, dict):
            if data is not None:
                report.add(rel, None, "front matter must be a mapping")
            return []
        body = m.group(2).strip()
        if body:
            if data.get("kind") not in MARKDOWN_BODY_KINDS:
                report.add(rel, data.get("id"), f"a Markdown body is only for kinds {', '.join(MARKDOWN_BODY_KINDS)}")
                return []
            if "text" in data:
                report.add(rel, data.get("id"), "give the text either in front matter or as the body, not both")
                return []
            data["text"] = body
        return [data]
    data = _read_yaml(report, rel, text)
    if data is None:
        return []
    if isinstance(data, dict) and "entries" in data and "kind" not in data:
        items = data["entries"]
        if not isinstance(items, list) or set(data) != {"entries"}:
            report.add(rel, None, "a multi-entry file holds only `entries:`, a list of entries")
            return []
        data = items
    else:
        data = [data]
    out = []
    for i, item in enumerate(data):
        if isinstance(item, dict):
            out.append(item)
        else:
            report.add(rel, None, f"entry {i + 1} must be a mapping")
    return out


def parse_entry(report: PackReport, rel: str, raw: dict) -> EntryBase | None:
    entry_id = raw.get("id") if isinstance(raw.get("id"), str) else None
    kind = raw.get("kind")
    if kind not in KIND_MODELS:
        report.add(rel, entry_id, f"kind {kind!r} is not one of {', '.join(KINDS)}"
                   if kind is not None else f"kind is missing (one of {', '.join(KINDS)})")
        return None
    try:
        return KIND_MODELS[kind].model_validate(raw)
    except ValidationError as e:
        for msg in _errors(e):
            report.add(rel, entry_id, msg)
        return None


def _unique(report: PackReport) -> None:
    seen: dict[tuple[str, str], str] = {}
    for le in report.entries:
        e = le.entry
        keys = [("id", e.id)]
        if hasattr(e, "key") and e.kind in ("prompt", "scenario"):
            keys.append((f"{e.kind} key", e.key))  # type: ignore[attr-defined]
        for label, value in keys:
            if (label, value) in seen:
                report.add(le.file, e.id, f"{label} {value!r} is also used in {seen[(label, value)]}")
            else:
                seen[(label, value)] = le.file


def validate_pack(path: pathlib.Path) -> PackReport:
    path = pathlib.Path(path)
    report = PackReport(name=path.name, path=path)
    if not path.is_dir():
        report.add(None, None, f"no pack folder at {path}")
        return report
    report.digest = _digest(path)
    manifest = read_manifest(report)
    if manifest is None:
        return report
    report.manifest = manifest
    for rel in entry_files(report, manifest):
        data = (path / rel).read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            report.add(rel, None, "is not UTF-8 text")
            continue
        sha = _sha(data)
        for raw in _raw_entries(report, rel, text):
            entry = parse_entry(report, rel, raw)
            if entry is not None:
                report.entries.append(LoadedEntry(entry, rel, sha))
    if not report.entries and not report.issues:
        report.add(None, None, "no entries found")
    _unique(report)
    return report
