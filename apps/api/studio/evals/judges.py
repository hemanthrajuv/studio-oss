# SPDX-License-Identifier: AGPL-3.0-or-later
"""Judges (evals-and-arena 4.1, 4.4): a judge is (judge model, judge prompt version, rubric version).

Shipped judges come from the library's `judges` table with their calibration figures; any other combination is
a company judge, recorded in `company_judges` the first time `evals.score()` uses it (a SCORE_HOOKS hook). A
judge's ref is the library key, or `company:<id>`. Status: the newest `calibrations` row for the ref if the
company has labelled it, else the shipped figures (calibrated), else `uncalibrated`.

Promotion on a run whose judge is not calibrated needs `uncalibrated_ack` (a PROMOTE_CHECKS hook); the
acknowledgement is stored in the promotion evidence. The registry shows no outputs, inputs or verdicts, so it is
company-wide.
"""
from __future__ import annotations

import datetime as dt
import logging
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio import library
from studio.learning import evals

log = logging.getLogger(__name__)
JUDGE_PROMPT_VERSION = "1"   # evals.judge_prompt / review.checks schema; bump when the judge prompt changes
COMPANY = "company:"
Refused = evals.Refused


def judge_model() -> str:
    from studio.review import checks
    return checks.judge_model()


def _library_judge(model: str, prompt_version: str, rubric_version_id: str):
    return library.current().judge_for(model, prompt_version, str(rubric_version_id))


def _rubric_label(rubric_version_id: str, db: Session | None = None) -> tuple[str, str]:
    """(rubric_key, label) of a library or company rubric version."""
    lv = library.current().rubric_version(str(rubric_version_id))
    if lv is not None:
        return lv.rubric_key, str(lv.number)
    if db is not None:
        row = db.execute(text("select rubric_key, label from company_rubric_versions where id = :i"),
                         {"i": str(rubric_version_id)}).first()
        if row:
            return row[0], str(row[1])
    return "", "?"


def record_use(db: Session, company_id, *, model: str, rubric_key: str, rubric_version_id: str, label: str,
               prompt_version: str = JUDGE_PROMPT_VERSION) -> str:
    """The judge's ref; a company judge row is made on first use and its use counted."""
    lj = _library_judge(model, prompt_version, rubric_version_id)
    if lj is not None:
        return lj.key
    jid = db.execute(text(
        "insert into company_judges (company_id, judge_model, judge_prompt_version, rubric_key, rubric_version_id, "
        "rubric_label, uses, last_used_at) values (:c, :m, :p, :k, :r, :l, 1, now()) "
        "on conflict (company_id, judge_model, judge_prompt_version, rubric_version_id) "
        "do update set uses = company_judges.uses + 1, last_used_at = now() returning id"),
        {"c": str(company_id), "m": model, "p": prompt_version, "k": rubric_key, "r": str(rubric_version_id),
         "l": label}).scalar_one()
    return f"{COMPANY}{jid}"


def _on_score(company_id, r: dict[str, Any], model: str) -> None:
    """SCORE_HOOKS: record the judge in its own short transaction; never breaks scoring."""
    if not r.get("version_id"):
        return
    from studio.db import tenant_session
    try:
        with tenant_session(company_id) as db:
            record_use(db, company_id, model=model, rubric_key=r["key"], rubric_version_id=r["version_id"],
                       label=str(r.get("version")))
    except Exception:  # noqa: BLE001 - the registry is bookkeeping; the score stands
        log.exception("could not record the judge of a score")


def ref_for(db: Session, company_id, *, model: str, rubric_version_id: str,
            prompt_version: str = JUDGE_PROMPT_VERSION) -> str | None:
    """The ref of an existing judge, without recording a use (None if never used)."""
    lj = _library_judge(model, prompt_version, rubric_version_id)
    if lj is not None:
        return lj.key
    jid = db.execute(text("select id from company_judges where judge_model = :m and judge_prompt_version = :p "
                          "and rubric_version_id = :r"),
                     {"m": model, "p": prompt_version, "r": str(rubric_version_id)}).scalar()
    return f"{COMPANY}{jid}" if jid else None


def resolve(db: Session, ref: str) -> dict[str, Any]:
    """A judge by ref: {ref, origin, judge_model, judge_prompt_version, rubric_key, rubric_version_id,
    rubric_label, uses, shipped}."""
    if ref.startswith(COMPANY):
        try:
            jid = uuid.UUID(ref[len(COMPANY):])
        except ValueError:
            raise Refused("not_found", "No such judge.", 404) from None
        row = db.execute(text("select * from company_judges where id = :i"), {"i": jid}).mappings().first()
        if row is None:
            raise Refused("not_found", "No such judge.", 404)
        return {"ref": ref, "origin": "company", "judge_model": row["judge_model"],
                "judge_prompt_version": row["judge_prompt_version"], "rubric_key": row["rubric_key"],
                "rubric_version_id": str(row["rubric_version_id"]), "rubric_label": row["rubric_label"],
                "uses": row["uses"], "shipped": None}
    j = library.current().judges.get(ref)
    if j is None:
        raise Refused("not_found", "No such judge.", 404)
    key, label = _rubric_label(j.rubric_version_id)
    return {"ref": ref, "origin": "library", "judge_model": j.judge_model,
            "judge_prompt_version": j.judge_prompt_version, "rubric_key": key,
            "rubric_version_id": str(j.rubric_version_id), "rubric_label": label, "uses": None,
            "shipped": j.calibration}


def latest_calibration(db: Session, ref: str) -> dict[str, Any] | None:
    row = db.execute(text("select * from calibrations where judge_ref = :r order by computed_at desc, id desc "
                          "limit 1"), {"r": ref}).mappings().first()
    return calibration_out(row) if row else None


def calibration_out(row) -> dict[str, Any]:
    f = lambda v: None if v is None else float(v)  # noqa: E731
    return {"n": row["n"], "agreement": f(row["agreement"]), "kappa": f(row["kappa"]),
            "false_pass": f(row["false_pass"]), "intervals": row["intervals"], "per_criterion": row["per_criterion"],
            "human_kappa": f(row["human_kappa"]), "status": row["status"],
            "computed_at": row["computed_at"].isoformat(), "source": "labels"}


def status_of(db: Session, j: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """(status, figures): the company's newest calibration, else the shipped figures, else uncalibrated."""
    c = latest_calibration(db, j["ref"])
    if c is not None:
        return c["status"], c
    if j.get("shipped"):
        s = dict(j["shipped"])
        return "calibrated", {"n": s.get("n"), "agreement": s.get("agreement"), "kappa": s.get("kappa"),
                              "false_pass": s.get("false_pass"), "intervals": s.get("intervals") or {},
                              "per_criterion": s.get("per_criterion") or {}, "human_kappa": s.get("human_kappa"),
                              "status": "calibrated", "computed_at": s.get("date"), "source": "shipped"}
    return "uncalibrated", None


def out(db: Session, j: dict[str, Any]) -> dict[str, Any]:
    status, fig = status_of(db, j)
    return {**{k: v for k, v in j.items() if k != "shipped"}, "status": status, "figures": fig}


def list_judges(db: Session) -> list[dict[str, Any]]:
    rows = [resolve(db, k) for k in sorted(library.current().judges)]
    rows += [resolve(db, f"{COMPANY}{i}") for i in db.execute(text(
        "select id from company_judges order by last_used_at desc nulls last, created_at desc")).scalars()]
    return [out(db, j) for j in rows]


def history(db: Session, ref: str) -> list[dict[str, Any]]:
    return [calibration_out(r) for r in db.execute(text(
        "select * from calibrations where judge_ref = :r order by computed_at desc, id desc limit 50"),
        {"r": ref}).mappings()]


def run_judge(db: Session, run) -> dict[str, Any]:
    """The judge an eval run scored with: the configured judge model and prompt version on the run's rubric."""
    model, rv = judge_model(), str(run.rubric_version_id)
    ref = ref_for(db, run.company_id, model=model, rubric_version_id=rv)
    if ref is None:
        key, label = _rubric_label(rv, db)
        ref = record_use(db, run.company_id, model=model, rubric_key=key, rubric_version_id=rv, label=label)
    j = resolve(db, ref)
    status, _ = status_of(db, j)
    return {**j, "status": status}


def _promote_check(db: Session, run, extras: dict[str, Any]) -> dict[str, Any] | None:
    """PROMOTE_CHECKS: an uncalibrated judge needs the promoter's acknowledgement, recorded in the evidence."""
    j = run_judge(db, run)
    if j["status"] == "calibrated":
        return {"judge_ref": j["ref"], "judge_status": "calibrated"}
    name = f"{j['judge_model']} on {j['rubric_key']} v{j['rubric_label']}"
    if not extras.get("uncalibrated_ack"):
        from studio.learning.library_service import Refused as PromoteRefused
        raise PromoteRefused("uncalibrated_judge",
                      f"The judge of this run ({name}, {j['ref']}) is not calibrated. Confirm you accept an "
                      "uncalibrated judge to promote.")
    return {"judge_ref": j["ref"], "judge_status": j["status"],
            "uncalibrated_ack": {"judge_ref": j["ref"], "judge": name, "by": str(extras.get("by") or ""),
                                 "at": dt.datetime.now(dt.UTC).isoformat()}}


def install() -> None:
    from studio.learning import library_service
    if _on_score not in evals.SCORE_HOOKS:
        evals.SCORE_HOOKS.append(_on_score)
    if _promote_check not in library_service.PROMOTE_CHECKS:
        library_service.PROMOTE_CHECKS.append(_promote_check)


install()
