# SPDX-License-Identifier: AGPL-3.0-or-later
"""Library-file fixtures: small hand-made rows with awkward text, written to a temp folder."""
from __future__ import annotations

import pathlib
import uuid

from studio.library import schema, tool
from studio.library.schema import jtext

TRICKY = "Line one; with a semicolon.\n-- not a comment\nIt's 'quoted' and “curly”, 50 mm — {{subject}}."


def prompt_version(key: str, number: int, text: str, *, status: str = "live", variables=("subject",),
                   source: str = "person", vid: str | None = None, evidence=None, source_ref=None) -> dict:
    return {"id": vid or str(uuid.uuid4()), "prompt_key": key, "number": number, "text": text,
            "variables": jtext(list(variables)), "status": status, "why": f"v{number} of {key}",
            "source": source, "source_ref": source_ref, "evidence": None if evidence is None else jtext(evidence),
            "created_at": "2026-12-11T00:00:00Z", "created_by": "test"}


def rubric_version(key: str, number: int, criteria: list[dict], *, threshold: float = 0.7, status: str = "live",
                   source: str = "pack", source_ref=None) -> dict:
    return {"id": str(uuid.uuid4()), "rubric_key": key, "number": number, "criteria": jtext(criteria),
            "pass_threshold": threshold, "status": status, "why": f"v{number} of {key}", "source": source,
            "source_ref": source_ref, "evidence": None, "created_at": "2026-12-11T00:00:00Z", "created_by": "test"}


CRITERIA = [{"key": "gaze", "name": "Gaze", "how": "Nobody looks into the lens.", "weight": 0.6, "critical": True},
            {"key": "identity", "name": "Identity", "how": "Matches the reference.", "weight": 0.4,
             "critical": False}]


def sample_rows() -> schema.Rows:
    rows = schema.empty()
    rows["prompts"] = [
        {"key": "cards.shot", "title": "Shot card", "scenario_key": "closeup", "model_families": jtext(["flux"]),
         "source_entry_id": None},
        {"key": "keyframe.still", "title": "Keyframe still", "scenario_key": None,
         "model_families": jtext(["flux", "nano-banana"]), "source_entry_id": "model-templates:keyframe-still"},
    ]
    rows["prompt_versions"] = [
        prompt_version("cards.shot", 1, "Shot of {{subject}}.", status="retired"),
        prompt_version("cards.shot", 2, TRICKY),
        prompt_version("keyframe.still", 1, "Still of {{subject}}, not at the camera."),
    ]
    rows["rubrics"] = [{"key": "keyframe-basics", "title": "Keyframe basics", "applies_to": jtext(["keyframe"]),
                        "source_entry_id": "composition-rubric:keyframe-basics"}]
    rows["rubric_versions"] = [rubric_version("keyframe-basics", 1, CRITERIA)]
    rows["eval_sets"] = [{"key": "gaze-set", "title": "Gaze", "prompt_key": "cards.shot",
                          "rubric_key": "keyframe-basics", "description": None}]
    rows["eval_cases"] = [{"id": str(uuid.uuid4()), "set_key": "gaze-set", "number": 1,
                           "inputs": jtext({"subject": "Nell"}), "expected_verdict": "approved",
                           "media": jtext([]), "note": None, "created_at": "2026-12-11T00:00:00Z"}]
    return rows


def make_library(directory: pathlib.Path, rows: schema.Rows | None = None) -> pathlib.Path:
    tool.save(sample_rows() if rows is None else rows, directory)
    return directory
