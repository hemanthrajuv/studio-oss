# SPDX-License-Identifier: AGPL-3.0-or-later
"""Licence facts per model, project intended use, licence warnings and credit lines (model-licences spec).

Facts come from `licences.yaml` (shipped defaults, matched by id or glob) with the company's own
`model_licences` row laid over them field by field. `licence_warnings(facts, usage)` is computed when a
model is chosen (shown) and when a quote is made (must be acknowledged before the run).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import fnmatch
import functools
import pathlib
import uuid

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

DEFAULTS = pathlib.Path(__file__).with_name("licences.yaml")
FIELDS = ("commercial_use", "research_only", "barred_territories", "credit_line", "source_url", "checked_at")
USES = ("private", "commercial", "client")
TERRITORY_NAMES = {"US": "the United States", "EU": "the European Union", "UK": "the United Kingdom",
                   "KR": "South Korea", "CN": "China", "IN": "India", "JP": "Japan"}


@dataclasses.dataclass
class Facts:
    model_id: str
    commercial_use: bool | None = None
    research_only: bool | None = None
    barred_territories: list[str] = dataclasses.field(default_factory=list)
    credit_line: str | None = None
    source_url: str | None = None
    checked_at: dt.date | None = None
    note: str | None = None
    source: str = "none"  # none | studio | company

    def summary(self) -> str:
        if self.research_only:
            return "research only"
        if self.commercial_use is False:
            return "non-commercial"
        if self.barred_territories:
            return "barred in " + ", ".join(self.barred_territories)
        if self.commercial_use:
            return "commercial use allowed"
        return "unknown"


@dataclasses.dataclass
class Warning:
    code: str
    message: str
    territories: list[str] = dataclasses.field(default_factory=list)

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


@functools.lru_cache(maxsize=1)
def defaults() -> list[dict]:
    rows = yaml.safe_load(DEFAULTS.read_text()) or []
    return [r for r in rows if isinstance(r, dict) and r.get("match")]


def studio_facts(model_id: str) -> Facts:
    f = Facts(model_id=model_id)
    for row in defaults():
        if fnmatch.fnmatchcase(model_id, str(row["match"])):
            for k in (*FIELDS, "note"):
                if k in row and row[k] is not None:
                    setattr(f, k, list(row[k]) if k == "barred_territories" else row[k])
            f.source = "studio"
            break
    return f


def facts(db: DB, company_id, model_id: str) -> Facts:
    from studio.generation.models import ModelLicence
    f = studio_facts(model_id)
    row = db.get(ModelLicence, (uuid.UUID(str(company_id)), model_id))
    if row is not None:
        for k in FIELDS:
            v = getattr(row, k)
            if v is not None:
                setattr(f, k, list(v) if k == "barred_territories" else v)
        f.source = "company"
    return f


def all_facts(db: DB, company_id, model_ids) -> dict[str, Facts]:
    from studio.generation.models import ModelLicence
    rows = {r.model_id: r for r in db.scalars(select(ModelLicence).where(
        ModelLicence.company_id == uuid.UUID(str(company_id))))}
    out = {}
    for mid in model_ids:
        f = studio_facts(mid)
        if (row := rows.get(mid)) is not None:
            for k in FIELDS:
                v = getattr(row, k)
                if v is not None:
                    setattr(f, k, list(v) if k == "barred_territories" else v)
            f.source = "company"
        out[mid] = f
    return out


def territory_name(code: str) -> str:
    return TERRITORY_NAMES.get(code.upper(), code.upper())


def licence_warnings(f: Facts, intended_use: str, territories: list[str] | None) -> list[Warning]:
    """What this model's licence does not allow for a project's intended use and release territories."""
    out: list[Warning] = []
    if f.research_only and intended_use != "private":
        out.append(Warning("research_only", f"{f.model_id} is licensed for research only; this project is "
                                            f"{intended_use} work."))
    elif f.commercial_use is False and intended_use in ("commercial", "client"):
        out.append(Warning("non_commercial", f"{f.model_id} does not allow commercial use; this project is "
                                             f"{intended_use} work."))
    barred = {t.upper() for t in f.barred_territories or []}
    hit = sorted(t for t in {t.upper() for t in territories or []} if t in barred)
    if hit:
        names = ", ".join(territory_name(t) for t in hit)
        out.append(Warning("barred_territory", f"{f.model_id} bars use or display of its outputs in {names}.", hit))
    return out


def project_usage(db: DB, project_id) -> tuple[str, list[str]]:
    from studio.generation.models import ProjectUsage
    row = db.get(ProjectUsage, uuid.UUID(str(project_id)))
    return (row.intended_use, list(row.territories or [])) if row else ("private", [])


def warnings_for(db: DB, company_id, project_id, model_id: str) -> list[Warning]:
    use, territories = project_usage(db, project_id)
    return licence_warnings(facts(db, company_id, model_id), use, territories)


def credits(db: DB, company_id, project_id) -> list[dict]:
    """Credit lines for every model used in the project's finished runs (one line per distinct text)."""
    from studio.generation.models import GenerationRun
    used = sorted(set(db.scalars(select(GenerationRun.model_id).where(
        GenerationRun.project_id == uuid.UUID(str(project_id)), GenerationRun.state == "succeeded"))))
    out, seen = [], set()
    for mid, f in all_facts(db, company_id, used).items():
        if f.credit_line and f.credit_line not in seen:
            seen.add(f.credit_line)
            out.append({"model_id": mid, "credit_line": f.credit_line})
    return out
