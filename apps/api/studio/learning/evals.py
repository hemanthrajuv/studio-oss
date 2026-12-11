# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rubrics and scoring (learning-loop 6.1).

Rubric versions come from two places: the library's, which are read-only, and the company's own versions
(`company_rubric_versions`). The live one is the company's `company_rubrics` pointer, or the library's live
version when the company has none. A company version is labelled with the next whole number after every
version the company can see (v5 after library v4), because automatic checks record the version as a number.

`review_rubric(...)` turns a rubric version into the dict review's automatic checks use (criteria with label,
question, weight, critical; threshold; fail_below), and `install()` points review's checks at the company's
live version through `review.checks.RUBRIC_SOURCE`.

`score(...)` is the judge: the rubric goes through the gateway as a schema with the pictures attached, and
the answer is scored by review's scoring rule (weighted mean, critical criteria, usable spans for a grid).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio import library

FEATURE = "evals.score"
FAIL_BELOW = 0.5
MAX_CRITERIA = 30


class Refused(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclasses.dataclass
class RubricVersion:
    id: str
    rubric_key: str
    label: str
    origin: str                 # library | company
    status: str                 # live | other
    criteria: list[dict[str, Any]]
    pass_threshold: float
    why: str
    created_at: str
    created_by: str | None
    base_version_id: str | None

    @property
    def number(self) -> int:
        return int(self.label)


def _rubric(key: str):
    try:
        return library.current().rubric(key)
    except library.LibraryKeyMissing:
        raise Refused("not_found", f"There is no rubric {key}.", 404) from None


def live_id(db: Session, key: str) -> tuple[str, str]:
    """(live version id, origin) for the company in `db`."""
    row = db.execute(text("select live_version_id, live_origin from company_rubrics where rubric_key = :k"),
                     {"k": key}).first()
    if row is not None:
        return str(row[0]), row[1]
    return library.current().live_rubric_version(key).id, "library"


def versions(db: Session, key: str) -> list[RubricVersion]:
    """Every version the company sees, newest first, with the live one marked."""
    lib = library.current()
    _rubric(key)
    live, _ = live_id(db, key)
    out = [RubricVersion(id=v.id, rubric_key=key, label=v.label, origin="library",
                         status="live" if v.id == live else "other", criteria=[dict(c) for c in v.criteria],
                         pass_threshold=float(v.pass_threshold), why=v.why, created_at=v.created_at,
                         created_by=v.created_by, base_version_id=None)
           for v in lib.rubric_versions_of(key)]
    rows = db.execute(text("select id, label, criteria, pass_threshold, why, created_at, created_by, "
                           "base_version_id from company_rubric_versions where rubric_key = :k"),
                      {"k": key}).mappings().all()
    out += [RubricVersion(id=str(r["id"]), rubric_key=key, label=r["label"], origin="company",
                          status="live" if str(r["id"]) == live else "other", criteria=list(r["criteria"]),
                          pass_threshold=float(r["pass_threshold"]), why=r["why"],
                          created_at=r["created_at"].isoformat(), created_by=str(r["created_by"] or "") or None,
                          base_version_id=str(r["base_version_id"]) if r["base_version_id"] else None)
            for r in rows]
    return sorted(out, key=lambda v: v.number, reverse=True)


def find(db: Session, key: str, version_id: str) -> RubricVersion:
    v = next((v for v in versions(db, key) if v.id == str(version_id)), None)
    if v is None:
        raise Refused("not_found", "No such rubric version.", 404)
    return v


def live(db: Session, key: str) -> RubricVersion:
    return next(v for v in versions(db, key) if v.status == "live")


def version_by_id(db: Session, version_id: str) -> RubricVersion | None:
    """A library or company rubric version by id, from any rubric."""
    lv = library.current().rubric_version(str(version_id))
    if lv is not None:
        return find(db, lv.rubric_key, lv.id)
    key = db.execute(text("select rubric_key from company_rubric_versions where id = :i"),
                     {"i": str(version_id)}).scalar()
    return find(db, key, str(version_id)) if key else None


def _check_criteria(criteria: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not criteria:
        raise Refused("no_criteria", "A rubric needs at least one criterion.", 422)
    if len(criteria) > MAX_CRITERIA:
        raise Refused("too_many", f"A rubric can have at most {MAX_CRITERIA} criteria.", 422)
    out, keys = [], set()
    for c in criteria:
        key = str(c.get("key") or "").strip()
        if not key or key in keys:
            raise Refused("bad_criteria", "Each criterion needs its own key.", 422)
        keys.add(key)
        try:
            weight = float(c.get("weight"))
        except (TypeError, ValueError):
            raise Refused("bad_criteria", f"Criterion {key} needs a weight.", 422) from None
        if weight <= 0:
            raise Refused("bad_criteria", f"Criterion {key} needs a weight above 0.", 422)
        how = str(c.get("how") or "").strip()
        if not how:
            raise Refused("bad_criteria", f"Criterion {key} needs to say how it is judged.", 422)
        out.append({"key": key, "name": str(c.get("name") or key).strip()[:120], "how": how[:2000],
                    "weight": weight, "critical": bool(c.get("critical"))})
    return out


def create_version(db: Session, company_id, key: str, criteria: list[dict[str, Any]], pass_threshold: float,
                   why: str, *, base_version_id: str | None, by: uuid.UUID | None) -> RubricVersion:
    _rubric(key)
    crit = _check_criteria(criteria)
    if not 0 < pass_threshold <= 1:
        raise Refused("bad_threshold", "The pass threshold lies between 0 and 1.", 422)
    vs = versions(db, key)
    base = find(db, key, base_version_id) if base_version_id else live(db, key)
    label = str(max(v.number for v in vs) + 1)
    vid = db.execute(text(
        "insert into company_rubric_versions (company_id, rubric_key, base_version_id, label, criteria, "
        "pass_threshold, why, created_by) values (:c, :k, :b, :l, cast(:cr as jsonb), :t, :w, :by) returning id"),
        {"c": str(company_id), "k": key, "b": base.id, "l": label, "cr": json.dumps(crit),
         "t": Decimal(str(pass_threshold)), "w": why.strip()[:2000], "by": by}).scalar_one()
    return find(db, key, str(vid))


def activate(db: Session, company_id, key: str, version_id: str, *, by: uuid.UUID | None) -> RubricVersion:
    v = find(db, key, version_id)
    db.execute(text(
        "insert into company_rubrics (company_id, rubric_key, live_version_id, live_origin, live_at, live_by) "
        "values (:c, :k, :v, :o, now(), :by) on conflict (company_id, rubric_key) do update set "
        "live_version_id = excluded.live_version_id, live_origin = excluded.live_origin, live_at = now(), "
        "live_by = excluded.live_by"), {"c": str(company_id), "k": key, "v": v.id, "o": v.origin, "by": by})
    return find(db, key, version_id)


def new_keys(v: RubricVersion, before: RubricVersion | None) -> list[str]:
    """Criteria in `v` that the version before it lacked (shown as new)."""
    if before is None:
        return []
    had = {c["key"] for c in before.criteria}
    return [c["key"] for c in v.criteria if c["key"] not in had]


# --- review's automatic checks --------------------------------------------------------------------------

def review_rubric(v: RubricVersion, kind: str | None = None) -> dict[str, Any]:
    """A rubric version in the shape review's checks score with."""
    applies = library.current().rubric(v.rubric_key).applies_to
    return {"key": v.rubric_key, "version": v.number, "version_id": v.id, "kind": kind or (applies[0] if applies else None),
            "threshold": v.pass_threshold, "fail_below": FAIL_BELOW,
            "criteria": [{"key": c["key"], "label": c.get("name") or c["key"], "weight": float(c["weight"]),
                          "critical": bool(c.get("critical")), "question": c.get("how") or ""}
                         for c in v.criteria]}


def _review_source(db: Session, key: str, version: int | None = None) -> dict[str, Any] | None:
    """Review's hook. With no `version`: the company's live version of `key`, but only once the company has
    activated one (until then review keeps its built-in rubric). With `version`: the company's own version
    with that number, else None (review then uses its built-in rubric when the number matches, else the
    library's)."""
    try:
        if version is None:
            has = db.execute(text("select 1 from company_rubrics where rubric_key = :k"), {"k": key}).first()
            return review_rubric(live(db, key)) if has else None
        v = next((x for x in versions(db, key) if x.origin == "company" and x.number == version), None)
        return review_rubric(v) if v else None
    except (Refused, library.LibraryKeyMissing, StopIteration):
        return None


def library_rubric(key: str, version: int) -> dict[str, Any] | None:
    lv = next((v for v in library.current().rubric_versions_of(key) if v.number == version), None)
    if lv is None:
        return None
    return review_rubric(RubricVersion(id=lv.id, rubric_key=key, label=lv.label, origin="library", status="other",
                                       criteria=[dict(c) for c in lv.criteria],
                                       pass_threshold=float(lv.pass_threshold), why=lv.why,
                                       created_at=lv.created_at, created_by=lv.created_by, base_version_id=None))


def install() -> None:
    from studio.review import checks
    checks.RUBRIC_SOURCE = _review_source
    checks.LIBRARY_RUBRIC = library_rubric


# --- scoring --------------------------------------------------------------------------------------------

@dataclasses.dataclass
class Score:
    score: float
    passed: bool
    criteria: list[dict[str, Any]]
    usable_spans: list[dict[str, float]]
    notes: str
    model: str | None


def judge_prompt(r: dict[str, Any], label: str, grid: list[dict[str, float]] | None) -> str:
    lines = [f"Judge {label} against the rubric {r['key']} v{r['version']}. Score each criterion from 0 (fails) "
             "to 1 (fully meets it) and say why in a short note."]
    for c in r["criteria"]:
        lines.append(f"- {c['key']} ({'critical' if c['critical'] else 'weight ' + str(c['weight'])}): "
                     f"{c['question']}")
    if grid:
        lines.append("The picture is a contact sheet of frames: " +
                     "; ".join(f"tile {t['n']} at {t['t']} s" for t in grid) +
                     ". List the tiles where a criterion fails in failed_tiles.")
    else:
        lines.append("Picture 1 is the output. Leave failed_tiles empty.")
    return "\n".join(lines)


SYSTEM = ("You are a strict film-production reviewer. Judge only what the picture shows against each criterion "
          "of the rubric, and answer in the required structure.")


# fn(company_id, r, model) after each successful score; evals-and-arena records the judge on first use (4.1).
SCORE_HOOKS: list = []


def score(company_id, r: dict[str, Any], images: list, *, label: str, grid: list[dict[str, float]] | None = None,
          model: str | None = None, project_id=None, job_id=None, user_id=None,
          feature: str = FEATURE) -> Score:
    """Judge pictures (media ids) against rubric `r` (review_rubric shape) through the gateway."""
    from studio.llm import gateway
    from studio.review import checks
    model = model or checks.judge_model()
    result = gateway.complete(feature=feature, system=SYSTEM, prompt=judge_prompt(r, label, grid), model=model,
                              schema=checks.schema_for(r), images=images, company_id=company_id,
                              project_id=project_id, job_id=job_id, user_id=user_id)
    s = checks.score(r, result.data or {}, grid)
    for hook in SCORE_HOOKS:
        hook(company_id, r, result.model or model)
    return Score(score=float(s["score"]), passed=bool(s["passed"]), criteria=s["criteria"],
                 usable_spans=s["usable_spans"], notes=s.get("notes") or "", model=result.model or model)


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# --- judge agreement (6.5) -------------------------------------------------------------------------------

def agreement(db: Session, key: str) -> dict[str, Any]:
    """How often the latest automatic check's pass/fail on an output matches its current human verdict."""
    row = db.execute(text("""
with checks as (
    select distinct on (subject_kind, subject_id) subject_kind, subject_id, passed, rubric_version
    from auto_checks where rubric_key = :k and status = 'done' and passed is not null
    order by subject_kind, subject_id, created_at desc, id desc),
verdicts as (
    select distinct on (subject_kind, subject_id) subject_kind, subject_id, verdict
    from review_verdicts order by subject_kind, subject_id, created_at desc, id desc)
select count(*) as both,
       count(*) filter (where (c.passed and v.verdict = 'approved') or (not c.passed and v.verdict = 'rejected'))
           as agree
from checks c join verdicts v using (subject_kind, subject_id)"""), {"k": key}).mappings().one()
    n, agree = int(row["both"]), int(row["agree"])
    return {"outputs": n, "agree": agree, "rate": round(agree / n, 4) if n else None}
