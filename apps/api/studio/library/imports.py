# SPDX-License-Identifier: AGPL-3.0-or-later
"""`import-packs` and `import-defaults`: the only ways pack and code texts enter the library.

import-packs: for each prompt or rubric in the repository packs whose text differs from its key's newest
library version, add the next version (`source=pack`, `source_ref=<pack>@<version>:<entry>`). A key new
to the library gets v1 live; otherwise the new version is a candidate (the live one stays live).
import-defaults: v1 (live) for each code-registered prompt key the library does not have.
Both rewrite library.sqlite and library.sql; re-running adds nothing.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import uuid

from studio.config import REPO_ROOT
from studio.library import tool
from studio.library.schema import Rows, jtext


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _newest(versions: list[dict], fk: str, key: str) -> dict | None:
    mine = [v for v in versions if v[fk] == key]
    return max(mine, key=lambda v: v["number"]) if mine else None


def add_prompt_version(rows: Rows, *, key: str, text: str, variables: str, why: str, source: str,
                       source_ref: str | None, created_by: str, evidence: dict | None = None,
                       live: bool | None = None) -> dict:
    """Append the next version of `key`. `live=None`: live when it is the key's first version."""
    newest = _newest(rows["prompt_versions"], "prompt_key", key)
    make_live = (newest is None) if live is None else live
    if make_live:
        for v in rows["prompt_versions"]:
            if v["prompt_key"] == key and v["status"] == "live":
                v["status"] = "retired"
    row = {"id": str(uuid.uuid4()), "prompt_key": key, "number": (newest["number"] + 1) if newest else 1,
           "text": text, "variables": variables, "status": "live" if make_live else "candidate", "why": why,
           "source": source, "source_ref": source_ref, "evidence": None if evidence is None else jtext(evidence),
           "created_at": now(), "created_by": created_by}
    rows["prompt_versions"].append(row)
    return row


def import_packs(packs_root: pathlib.Path | None = None, directory: pathlib.Path | None = None) -> list[str]:
    from studio.library.packsource import collect
    prompts, rubrics = collect(pathlib.Path(packs_root or REPO_ROOT / "packs"))
    rows = tool.load_rows(directory)
    added: list[str] = []

    for p in prompts:
        if p.key not in {r["key"] for r in rows["prompts"]}:
            rows["prompts"].append({"key": p.key, "title": p.title, "scenario_key": p.scenario,
                                    "model_families": jtext(list(p.model_families)),
                                    "source_entry_id": f"{p.pack}:{p.entry_id}"})
        newest = _newest(rows["prompt_versions"], "prompt_key", p.key)
        if newest and (newest["text"], newest["variables"]) == (p.text, p.variables):
            continue
        v = add_prompt_version(rows, key=p.key, text=p.text, variables=p.variables,
                               why=f"Imported from pack {p.ref}.", source="pack", source_ref=p.ref,
                               created_by="import-packs")
        added.append(f"prompt {p.key} v{v['number']} ({v['status']}) from {p.ref}")

    for r in rubrics:
        if r.key not in {x["key"] for x in rows["rubrics"]}:
            rows["rubrics"].append({"key": r.key, "title": r.title, "applies_to": jtext(list(r.applies_to)),
                                    "source_entry_id": f"{r.pack}:{r.entry_id}"})
        newest = _newest(rows["rubric_versions"], "rubric_key", r.key)
        if newest and (newest["criteria"], float(newest["pass_threshold"])) == (r.criteria, r.pass_threshold):
            continue
        row = {"id": str(uuid.uuid4()), "rubric_key": r.key, "number": (newest["number"] + 1) if newest else 1,
               "criteria": r.criteria, "pass_threshold": r.pass_threshold,
               "status": "candidate" if newest else "live", "why": f"Imported from pack {r.ref}.",
               "source": "pack", "source_ref": r.ref, "evidence": None, "created_at": now(),
               "created_by": "import-packs"}
        rows["rubric_versions"].append(row)
        added.append(f"rubric {r.key} v{row['number']} ({row['status']}) from {r.ref}")

    if added:
        tool.save(rows, directory)
    return added


def import_defaults(directory: pathlib.Path | None = None, defaults: dict | None = None) -> list[str]:
    from studio.prompts.registry import discover
    defaults = discover() if defaults is None else defaults
    rows = tool.load_rows(directory)
    have = {r["key"] for r in rows["prompts"]}
    added: list[str] = []
    for key, d in sorted(defaults.items()):
        if key in have:
            continue
        rows["prompts"].append({"key": key, "title": d.title, "scenario_key": d.scenario,
                                "model_families": jtext(list(d.models)), "source_entry_id": None})
        add_prompt_version(rows, key=key, text=d.text, variables=jtext(d.variables),
                           why=f"Code default registered in {d.module}.", source="person",
                           source_ref=f"code:{d.module}", created_by="import-defaults", live=True)
        added.append(f"prompt {key} v1 (live) from {d.module}")
    if added:
        tool.save(rows, directory)
    return added
