# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fakes for the web end-to-end tests, switched on with STUDIO_E2E_FAKES=1 (never in production).

- Kind `premise` gets the checklist "Logline written", "Tone agreed", "Runtime agreed" when no real
  `checklists/premise.yaml` exists (copied into projects created after start-up).
- `gate_requirement("premise")` is replaced by one fake requirement, unmet while the project title
  contains "[hold]", so a test can show a requirement and clear it by renaming the project.
"""
from __future__ import annotations

import os

from studio.config import get_settings
from studio.projects import catalog, registry

FAKE_PREMISE_CHECKLIST = ["Logline written", "Tone agreed", "Runtime agreed"]
HOLD = "[hold]"


def enabled() -> bool:
    return os.environ.get("STUDIO_E2E_FAKES", "") in ("1", "true", "yes")


def _fake_requirement(db, project) -> list[str]:
    return [f"Fake requirement: project title contains {HOLD}"] if HOLD in (project.title or "") else []


def install() -> bool:
    """Install the fakes when enabled; returns whether they were installed."""
    if not enabled():
        return False
    if get_settings().env == "prod":
        raise RuntimeError("STUDIO_E2E_FAKES must not be set in production")
    if not (catalog.CHECKLISTS_DIR / "premise.yaml").is_file():
        catalog.FALLBACK_CHECKLISTS["premise"] = list(FAKE_PREMISE_CHECKLIST)
    registry.replace_requirements("premise", [_fake_requirement])
    return True
