# SPDX-License-Identifier: AGPL-3.0-or-later
"""The prompt library as a company sees it: versions, labels, stats, new candidates, promote and roll back.

Library versions come from the read-only library file; the company's own versions, live pointer, promotions,
uses, verdicts and eval runs come from Postgres. Labels are derived, never stored for library versions:
  - live: the version the company's pointer names;
  - a library version newer than the one the company runs (or built on) is a candidate, older ones retired;
  - a company version shows its own status column (candidate or retired).
Promotion needs a won eval run against the current live version on the current live rubric version; roll back
needs none. Both write a `prompt_promotions` row (append-only), which is the prompt's history: prompts belong to
the company, not to a project, so they have no entry in the per-project activity log.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import difflib
import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from studio import library
from studio.learning.models import CompanyPrompt, CompanyPromptVersion, CompanyRubric, EvalRun, PromptPromotion
from studio.prompts.resolve import PLACEHOLDER, live_row

MAX_TEXT = 20_000


class Refused(Exception):
    """A request the rules refuse; `code` is stable for clients, the message names what is missing."""

    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclasses.dataclass
class Version:
    id: str
    label: str
    origin: str                     # library | company
    status: str                     # live | candidate | retired (for this company)
    text: str
    variables: list[str]
    why: str
    source: str
    source_ref: str | None
    created_at: str
    created_by: str | None
    base_version_id: str | None
    sort: tuple[int, int]

    @property
    def number(self) -> int:
        return self.sort[0]


@dataclasses.dataclass
class Pointer:
    live_version_id: str
    origin: str
    live_at: dt.datetime | None
    live_by: uuid.UUID | None
    seeded: bool                    # False when the company has no row yet (the library's live is shown)


def _label_sort(label: str) -> tuple[int, int]:
    head, _, tail = label.partition(".")
    return int(head), int(tail or 0)


def pointer(db: Session, lib: library.Library, key: str) -> Pointer:
    """The company's live pointer for `key` without writing: the library's live version when there is no row."""
    row = db.scalars(select(CompanyPrompt).where(CompanyPrompt.prompt_key == key)).first()
    if row is not None:
        return Pointer(str(row.live_version_id), row.live_origin, row.live_at, row.live_by, True)
    return Pointer(lib.live_prompt_version(key).id, "library", None, None, False)


def versions(db: Session, lib: library.Library, key: str, ptr: Pointer | None = None) -> list[Version]:
    """Every version of `key` this company can see, oldest first, with its derived label."""
    ptr = ptr or pointer(db, lib, key)
    own = list(db.scalars(select(CompanyPromptVersion).where(CompanyPromptVersion.prompt_key == key)))
    by_id = {str(v.id): v for v in own}
    lib_versions = lib.versions(key)
    live_cv = by_id.get(ptr.live_version_id)
    if live_cv is not None:
        base = _label_sort(live_cv.label)[0]
    else:
        lv = lib.prompt_version(ptr.live_version_id)
        base = lv.number if lv else 0
    out: list[Version] = []
    for v in lib_versions:
        if v.id == ptr.live_version_id:
            status = "live"
        elif v.status == "retired" or v.number <= base:
            status = "retired"
        else:
            status = "candidate"
        out.append(Version(v.id, v.label, "library", status, v.text, list(v.variables), v.why, v.source,
                           v.source_ref, v.created_at, v.created_by or None, None, (v.number, 0)))
    for cv in own:
        status = "live" if str(cv.id) == ptr.live_version_id else cv.status
        out.append(Version(str(cv.id), cv.label, "company", status, cv.text, list(cv.variables or ()), cv.why,
                           cv.source, cv.source_ref, cv.created_at.isoformat(), str(cv.created_by or "") or None,
                           str(cv.base_version_id) if cv.base_version_id else None, _label_sort(cv.label)))
    out.sort(key=lambda v: v.sort)
    return out


def previous(vs: list[Version], v: Version) -> Version | None:
    """The version `v` was made from: its base for a company version, the library number before it otherwise."""
    if v.base_version_id:
        return next((x for x in vs if x.id == v.base_version_id), None)
    if v.origin == "library":
        return next((x for x in reversed(vs) if x.origin == "library" and x.number < v.number), None)
    return None


def diff(before: str, after: str) -> list[str]:
    return list(difflib.unified_diff(before.splitlines(), after.splitlines(), "before", "after", lineterm=""))


def stats(db: Session, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Uses (model calls, keyframes, takes), approval from the current verdicts on keyframes and takes, and the
    latest eval run, per version id."""
    out: dict[str, dict[str, Any]] = {i: {"uses": 0, "approved": 0, "rejected": 0, "approval_rate": None,
                                          "eval": None} for i in ids}
    if not ids:
        return out
    p = {"ids": ids}
    for vid, n in db.execute(text(
            "select v, count(*) from ("
            " select prompt_version_id::text v from model_calls where prompt_version_id::text = any(:ids)"
            " union all select prompt_version_id::text from keyframes where prompt_version_id::text = any(:ids)"
            " union all select prompt_version_id::text from takes where prompt_version_id::text = any(:ids)"
            ") u group by v"), p):
        out[vid]["uses"] = n
    for vid, verdict, n in db.execute(text(
            "with outs as ("
            " select 'keyframe' kind, id, prompt_version_id::text v from keyframes where prompt_version_id::text = any(:ids)"
            " union all select 'take', id, prompt_version_id::text from takes where prompt_version_id::text = any(:ids)),"
            " cur as (select distinct on (r.subject_kind, r.subject_id) r.subject_kind, r.subject_id, r.verdict"
            "  from review_verdicts r join outs o on o.kind = r.subject_kind and o.id = r.subject_id"
            "  order by r.subject_kind, r.subject_id, r.created_at desc, r.id desc)"
            " select o.v, c.verdict, count(*) from cur c join outs o on o.kind = c.subject_kind and o.id = c.subject_id"
            " group by o.v, c.verdict"), p):
        out[vid][verdict] = n
    for s in out.values():
        judged = s["approved"] + s["rejected"]
        s["approval_rate"] = round(s["approved"] / judged, 4) if judged else None
    runs = db.scalars(select(EvalRun).where(
        (EvalRun.candidate_version_id.in_([uuid.UUID(i) for i in ids])) |
        (EvalRun.live_version_id.in_([uuid.UUID(i) for i in ids])))
        .order_by(EvalRun.created_at.desc(), EvalRun.id.desc()))
    for r in runs:
        for side, vid in (("candidate", str(r.candidate_version_id)), ("live", str(r.live_version_id))):
            if vid in out and out[vid]["eval"] is None:
                mean = r.candidate_mean if side == "candidate" else r.live_mean
                out[vid]["eval"] = {"run_id": str(r.id), "status": r.status, "side": side,
                                    "score": float(mean) if mean is not None else None,
                                    "won": r.won if side == "candidate" else None,
                                    "finished_at": r.finished_at.isoformat() if r.finished_at else None}
    return out


def live_rubric_version_id(db: Session, lib: library.Library, rubric_key: str) -> str | None:
    row = db.scalars(select(CompanyRubric).where(CompanyRubric.rubric_key == rubric_key)).first()
    if row is not None:
        return str(row.live_version_id)
    try:
        return lib.live_rubric_version(rubric_key).id
    except library.LibraryKeyMissing:
        return None


def _rubric_of(db: Session, lib: library.Library, rubric_version_id: str) -> tuple[str | None, str]:
    """(rubric key, label) of a library or company rubric version."""
    rv = lib.rubric_version(rubric_version_id)
    if rv is not None:
        return rv.rubric_key, rv.label
    row = db.execute(text("select rubric_key, label from company_rubric_versions where id = :i"),
                     {"i": rubric_version_id}).first()
    return (row[0], row[1]) if row else (None, "?")


def winning_run(db: Session, lib: library.Library, key: str, candidate_id: str, live_id: str) -> EvalRun:
    """The newest won run of the candidate against the current live version on the current rubric, or Refused."""
    runs = list(db.scalars(select(EvalRun).where(
        EvalRun.prompt_key == key, EvalRun.candidate_version_id == uuid.UUID(candidate_id),
        EvalRun.live_version_id == uuid.UUID(live_id), EvalRun.status == "done", EvalRun.won.is_(True))
        .order_by(EvalRun.finished_at.desc().nulls_last(), EvalRun.created_at.desc())))
    stale = []
    for r in runs:
        rkey, rlabel = _rubric_of(db, lib, str(r.rubric_version_id))
        current = live_rubric_version_id(db, lib, rkey) if rkey else None
        if current == str(r.rubric_version_id):
            return r
        stale.append(f"{rkey} v{rlabel}")
    if stale:
        raise Refused("eval_stale_rubric",
                      f"The winning eval run used rubric {stale[0]}, which is no longer live. "
                      "Run the eval again on the current rubric before making this version live.")
    raise Refused("eval_required",
                  "No winning eval run: this candidate has not beaten the live version in an eval on the current "
                  "rubric. Run an eval first.")


def _find(vs: list[Version], version_id: str) -> Version:
    v = next((x for x in vs if x.id == version_id or x.label == version_id), None)
    if v is None:
        raise Refused("not_found", "No such version of this prompt.", 404)
    return v


def _move_pointer(db: Session, company_id: uuid.UUID, key: str, cur: Version, to: Version, kind: str,
                  by: uuid.UUID | None, evidence: dict[str, Any]) -> None:
    db.execute(text("update company_prompts set live_version_id = :v, live_origin = :o, live_at = now(), "
                    "live_by = :by where prompt_key = :k"),
               {"v": to.id, "o": to.origin, "by": by, "k": key})
    if cur.origin == "company":
        db.execute(text("update company_prompt_versions set status = 'retired' where id = :i"), {"i": cur.id})
    db.execute(text("insert into prompt_promotions (company_id, prompt_key, from_version_id, to_version_id, kind, "
                    "evidence, promoted_by) values (:c, :k, :f, :t, :kind, cast(:e as jsonb), :by)"),
               {"c": str(company_id), "k": key, "f": cur.id, "t": to.id, "kind": kind,
                "e": _json(evidence), "by": by})


def _json(d: dict[str, Any]) -> str:
    import json
    return json.dumps(d, sort_keys=True, default=str)


def create_version(db: Session, company_id: uuid.UUID, key: str, body: str, why: str, *,
                   base_version_id: str | None, by: uuid.UUID | None, source: str = "person",
                   source_ref: str | None = None) -> Version:
    """A new candidate made from `base_version_id` (default: the live one), labelled `<library n>.<seq>`."""
    lib = library.current()
    lib.prompt(key)
    if not body.strip():
        raise Refused("empty_text", "A prompt version needs some text.", 422)
    if len(body) > MAX_TEXT:
        raise Refused("too_long", f"A prompt version can be at most {MAX_TEXT} characters.", 422)
    live_row(db, company_id, key, by=by)
    vs = versions(db, lib, key)
    live = next(v for v in vs if v.status == "live")
    base = _find(vs, base_version_id) if base_version_id else live
    if base.text == body:
        raise Refused("unchanged", f"The text is the same as v{base.label}; change it to make a new version.", 422)
    n = base.number
    seq = max([v.sort[1] for v in vs if v.origin == "company" and v.number == n] or [0]) + 1
    label = f"{n}.{seq}"
    variables = sorted(set(PLACEHOLDER.findall(body)))
    vid = db.execute(text(
        "insert into company_prompt_versions (company_id, prompt_key, base_version_id, label, text, variables, "
        "status, why, source, source_ref, created_by) values (:c, :k, :b, :l, :t, :vars, 'candidate', :w, :s, "
        ":sr, :by) returning id"),
        {"c": str(company_id), "k": key, "b": base.id, "l": label, "t": body, "vars": variables,
         "w": why.strip()[:2000], "s": source, "sr": source_ref, "by": by}).scalar_one()
    return _find(versions(db, lib, key), str(vid))


# Promotion hooks, registered by evals-and-arena (studio.evals / studio.arena):
# PROMOTE_CHECKS: fn(db, run: EvalRun, extras: dict) -> dict | None, run after a winning eval run is found; may
#   raise Refused; a returned dict is merged into the evidence.
# PROMOTE_EVIDENCE: fn(db, key, candidate_id, live_id) -> dict | None, asked in order only when there is no winning
#   run on the current rubric; the first dict returned is the evidence; may raise its own Refused (e.g. naming an
#   arena shortfall). When every provider returns None, the original refusal stands.
PROMOTE_CHECKS: list = []
PROMOTE_EVIDENCE: list = []
_NO_RUN = ("eval_required", "eval_stale_rubric")


def promote(db: Session, company_id: uuid.UUID, key: str, version_id: str, *, by: uuid.UUID | None,
            extras: dict[str, Any] | None = None) -> Version:
    lib = library.current()
    lib.prompt(key)
    live_row(db, company_id, key, by=by)
    vs = versions(db, lib, key)
    to = _find(vs, version_id)
    cur = next(v for v in vs if v.status == "live")
    if to.id == cur.id:
        raise Refused("already_live", f"v{to.label} is already live.")
    try:
        run = winning_run(db, lib, key, to.id, cur.id)
    except Refused as e:
        if e.code not in _NO_RUN:
            raise
        evidence = next((ev for ev in (p(db, key, to.id, cur.id) for p in PROMOTE_EVIDENCE) if ev is not None), None)
        if evidence is None:
            raise
    else:
        evidence = {"eval_run_id": str(run.id), "rubric_version_id": str(run.rubric_version_id),
                    "candidate_mean": run.candidate_mean, "live_mean": run.live_mean,
                    "candidate_passed": run.candidate_passed, "live_passed": run.live_passed, "cases": run.cases}
        for chk in PROMOTE_CHECKS:
            evidence.update(chk(db, run, dict(extras or {})) or {})
    _move_pointer(db, company_id, key, cur, to, "promote", by, evidence)
    return _find(versions(db, lib, key), to.id)


def rollback(db: Session, company_id: uuid.UUID, key: str, *, by: uuid.UUID | None) -> Version:
    """Make the version the last promotion (or roll back) replaced live again, without an eval."""
    lib = library.current()
    lib.prompt(key)
    last = db.scalars(select(PromptPromotion).where(PromptPromotion.prompt_key == key,
                                                    PromptPromotion.kind != "seed")
                      .order_by(PromptPromotion.promoted_at.desc(), PromptPromotion.id.desc())).first()
    if last is None or last.from_version_id is None:
        raise Refused("nothing_to_roll_back", "This prompt has not been promoted, so there is nothing to roll back.")
    vs = versions(db, lib, key)
    cur = next(v for v in vs if v.status == "live")
    to = _find(vs, str(last.from_version_id))
    _move_pointer(db, company_id, key, cur, to, "rollback", by, {"undoes": str(last.id)})
    return _find(versions(db, lib, key), to.id)


def history(db: Session, lib: library.Library, key: str, vs: list[Version]) -> list[dict[str, Any]]:
    """The prompt's log, newest first: promotions, roll backs, seeds and the company's new versions."""
    labels = {v.id: v.label for v in vs}
    promos = list(db.scalars(select(PromptPromotion).where(PromptPromotion.prompt_key == key)))
    ids = {str(p.promoted_by) for p in promos if p.promoted_by} | {v.created_by for v in vs
                                                                    if v.origin == "company" and v.created_by}
    names = dict(db.execute(text("select id::text, coalesce(nullif(name, ''), email::text) from users "
                                 "where id::text = any(:ids)"), {"ids": sorted(ids)}).all()) if ids else {}
    out = []
    for p in promos:
        out.append({"at": p.promoted_at.isoformat(), "kind": p.kind, "by": names.get(str(p.promoted_by)),
                    "from": labels.get(str(p.from_version_id)) if p.from_version_id else None,
                    "to": labels.get(str(p.to_version_id)), "evidence": p.evidence})
    for v in vs:
        if v.origin == "company":
            out.append({"at": v.created_at, "kind": "version", "by": names.get(v.created_by or ""),
                        "from": labels.get(v.base_version_id or ""), "to": v.label, "evidence": {}})
    out.sort(key=lambda e: e["at"], reverse=True)
    return out
