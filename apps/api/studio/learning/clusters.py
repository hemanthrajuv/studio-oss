# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rejection clusters (learning-loop 5.1, 5.2): flags grouped by (reason, prompt) as they are created.

`on_flag` (subscribed to review's `flag_created`) resolves the flag's prompt version to its prompt key (a
library version or one of the company's own), upserts the cluster on (company, reason, prompt key) and sets
the flag's `cluster_id`. Clusters key on the prompt, not the version, so every version of a prompt shares
one cluster; flags after the fix went live are counted apart.

Stage is derived on read, never stored as truth: live (the cluster's candidate is the live version, `live_at`
= when it was promoted) > evaluated (an eval run compared the candidate) > candidate (a candidate was made
from the cluster) > suggested (a suggestion exists) > flagged.

What a reader sees is limited to the projects where their role holds learning.view (counts included), so a
member limited to some projects never learns about rejections elsewhere.
"""
from __future__ import annotations

import datetime as dt
import logging
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio import library
from studio.db import tenant_session

log = logging.getLogger("studio.learning")
EXAMPLES = 6
STAGES = ("flagged", "suggested", "candidate", "evaluated", "live")


def prompt_key_of(db: Session, version_id) -> str | None:
    """The prompt a version belongs to: the company's own versions first, then the library's."""
    if version_id is None:
        return None
    key = db.execute(text("select prompt_key from company_prompt_versions where id = :v"),
                     {"v": str(version_id)}).scalar()
    if key:
        return key
    v = library.current().prompt_version(str(version_id))
    return v.prompt_key if v else None


def assign(db: Session, company_id, flag_id) -> uuid.UUID | None:
    """Put one flag in its cluster (idempotent: a flag already in a cluster keeps it)."""
    f = db.execute(text("select reason_code, prompt_version_id, cluster_id, created_at from review_flags "
                        "where id = :f"), {"f": str(flag_id)}).mappings().first()
    if f is None:
        return None
    if f["cluster_id"] is not None:
        return f["cluster_id"]
    key = prompt_key_of(db, f["prompt_version_id"])
    cid = db.execute(text(
        "insert into rejection_clusters (company_id, reason_code, prompt_key, first_flag_at, last_flag_at) "
        "values (:c, :r, :k, :t, :t) on conflict (company_id, reason_code, prompt_key) do update "
        "set last_flag_at = greatest(rejection_clusters.last_flag_at, excluded.last_flag_at) returning id"),
        {"c": str(company_id), "r": f["reason_code"], "k": key, "t": f["created_at"]}).scalar_one()
    db.execute(text("update review_flags set cluster_id = :k where id = :f"), {"k": cid, "f": str(flag_id)})
    return cid


def on_flag(p: dict[str, Any]) -> None:
    with tenant_session(uuid.UUID(p["company_id"])) as db:
        assign(db, p["company_id"], p["flag_id"])


# --- reading ------------------------------------------------------------------------------------------

def _live_at(db: Session, c) -> dt.datetime | None:
    """When the cluster's candidate went live, if it is the live version now."""
    if c["candidate_version_id"] is None or c["prompt_key"] is None:
        return None
    from studio.learning import library_service as svc
    ptr = svc.pointer(db, library.current(), c["prompt_key"])
    if str(ptr.live_version_id) != str(c["candidate_version_id"]):
        return None
    return db.execute(text("select max(promoted_at) from prompt_promotions where prompt_key = :k and "
                           "to_version_id = :v and kind <> 'seed'"),
                      {"k": c["prompt_key"], "v": str(c["candidate_version_id"])}).scalar()


def stage(db: Session, c) -> tuple[str, dt.datetime | None]:
    live_at = _live_at(db, c)
    if live_at is not None:
        return "live", live_at
    if c["candidate_version_id"] is not None:
        ran = db.execute(text("select 1 from eval_runs where candidate_version_id = :v and status = 'done' "
                              "limit 1"), {"v": str(c["candidate_version_id"])}).first()
        return ("evaluated" if ran else "candidate"), None
    return ("suggested" if c["suggestion"] else "flagged"), None


def _scope(projects: set[uuid.UUID]) -> tuple[str, dict]:
    return "f.project_id = any(cast(:projects as uuid[]))", {"projects": [str(p) for p in projects]}


# What a cluster counts: its review flags plus the arena's "both bad" votes for the same (reason, prompt)
# (evals-and-arena 6.3, view arena_cluster_votes), each only from the reader's visible projects.
_SIGNALS = """(
    select f.cluster_id, f.created_at, 'flag' as source from review_flags f
    where f.cluster_id is not null and f.project_id = any(cast(:projects as uuid[]))
    union all
    select rc.id, a.created_at, 'arena' from arena_cluster_votes a
    join rejection_clusters rc on rc.reason_code = a.reason_code and rc.prompt_key = a.prompt_key
    where a.project_id = any(cast(:projects as uuid[])))"""
_COUNTS = ("count(*) as count, count(*) filter (where s.created_at >= :w) as week, "
           "count(*) filter (where s.source = 'arena') as arena_votes, max(s.created_at) as last_seen")


def list_clusters(db: Session, projects: set[uuid.UUID], *, now: dt.datetime | None = None) -> list[dict]:
    now = now or dt.datetime.now(dt.UTC)
    _, params = _scope(projects)
    week = now - dt.timedelta(days=7)
    total_week = db.execute(text(f"select count(*) from {_SIGNALS} s where s.created_at >= :w"),
                            {**params, "w": week}).scalar()
    rows = db.execute(text(
        f"select c.*, {_COUNTS} from rejection_clusters c join {_SIGNALS} s on s.cluster_id = c.id "
        "group by c.id order by count(*) filter (where s.created_at >= :w) desc, max(s.created_at) desc"),
        {**params, "w": week}).mappings().all()
    out = []
    for c in rows:
        st, live_at = stage(db, c)
        out.append(_summary(db, c, st, live_at, total_week, params))
    return out


def _summary(db, c, st, live_at, total_week, params) -> dict:
    after = None
    if live_at is not None:
        after = db.execute(text(f"select count(*) from {_SIGNALS} s where s.cluster_id = :c and s.created_at > :t"),
                           {**params, "c": c["id"], "t": live_at}).scalar()
    from studio.review.verdicts import REASONS
    return {"id": c["id"], "reason": c["reason_code"], "reason_label": REASONS.get(c["reason_code"], c["reason_code"]),
            "prompt_key": c["prompt_key"], "count": c["count"], "this_week": c["week"],
            "arena_votes": c["arena_votes"],
            "week_share": round(c["week"] / total_week, 4) if total_week else 0.0,
            "stage": st, "live_at": live_at, "flags_since_live": after,
            "candidate_version_id": c["candidate_version_id"], "last_flag_at": c["last_seen"]}


def detail(db: Session, cluster_id, projects: set[uuid.UUID], *, now: dt.datetime | None = None) -> dict | None:
    now = now or dt.datetime.now(dt.UTC)
    where, params = _scope(projects)
    week = now - dt.timedelta(days=7)
    c = db.execute(text(
        f"select c.*, {_COUNTS} from rejection_clusters c join {_SIGNALS} s on s.cluster_id = c.id "
        "where c.id = :c group by c.id"), {**params, "w": week, "c": str(cluster_id)}).mappings().first()
    if c is None:
        return None
    total_week = db.execute(text(f"select count(*) from {_SIGNALS} s where s.created_at >= :w"),
                            {**params, "w": week}).scalar()
    st, live_at = stage(db, c)
    out = _summary(db, c, st, live_at, total_week, params)
    flags = db.execute(text(
        "select f.id, f.project_id, f.subject_kind, f.subject_id, f.shot_id, f.note, f.created_at, f.trace_id, "
        "f.prompt_version_id, f.model, u.id as by_id, u.name as by_name from review_flags f "
        f"left join users u on u.id = f.by_user_id where f.cluster_id = :c and {where} "
        "order by f.created_at desc"), {**params, "c": str(cluster_id)}).mappings().all()
    out["flags"] = [{"id": f["id"], "note": f["note"], "created_at": f["created_at"],
                     "by": {"id": str(f["by_id"]), "name": f["by_name"]} if f["by_id"] else None,
                     "subject": {"kind": f["subject_kind"], "id": f["subject_id"], "project_id": f["project_id"],
                                 "shot_id": f["shot_id"]},
                     "trace_id": f["trace_id"], "model": f["model"],
                     "prompt_version_id": f["prompt_version_id"],
                     "after_live": bool(live_at and f["created_at"] > live_at)} for f in flags]
    arena = db.execute(text(
        "select a.battle_id, a.pool_id, max(a.created_at) as created_at from arena_cluster_votes a "
        "where a.reason_code = :r and a.prompt_key = :k and a.project_id = any(cast(:projects as uuid[])) "
        "group by a.battle_id, a.pool_id order by max(a.created_at) desc limit :n"),
        {**params, "r": c["reason_code"], "k": c["prompt_key"], "n": EXAMPLES}).mappings().all() \
        if c["prompt_key"] is not None else []
    mixed = _examples(db, flags) + [{"kind": "arena_battle", "battle_id": a["battle_id"], "pool_id": a["pool_id"],
                                     "created_at": a["created_at"]} for a in arena]  # a link, no voter
    out["examples"] = sorted(mixed, key=lambda e: e["created_at"], reverse=True)[:EXAMPLES]
    from studio.learning import patterns
    if not c["suggestion"]:
        out["suggestion"] = None
    elif patterns.suggestion_visible(db, c["id"], projects):
        out["suggestion"] = {"explanation": c["suggestion"], "proposed_text": c["proposed_text"],
                             "entries": _entries(db, c["suggestion_entry_ids"]), "hidden": False}
    else:  # it may quote reviewers' notes from projects this reader cannot see
        out["suggestion"] = {"hidden": True, "detail": "The current suggestion draws on notes from projects you "
                                                       "cannot see. Ask for a new one to get one from yours."}
    return out


def _examples(db: Session, flags) -> list[dict]:
    """Up to six distinct outputs, newest flag first, each with a signed picture when it is stored."""
    from studio.media import signing
    from studio.review import subjects
    seen, out = set(), []
    for f in flags:
        k = (f["subject_kind"], f["subject_id"])
        if k in seen:
            continue
        seen.add(k)
        s = subjects.load(db, f["subject_kind"], f["subject_id"])
        if s is None:
            continue
        url = signing.sign(s.media_id)[0] if s.media_id else None
        out.append({"kind": s.kind, "id": s.id, "label": s.label, "project_id": s.project_id,
                    "shot_id": s.shot_id, "media_url": url, "is_video": s.is_video, "created_at": f["created_at"]})
        if len(out) == EXAMPLES:
            break
    return out


def _entries(db: Session, ids) -> list[dict]:
    if not ids:
        return []
    rows = db.execute(text("select pack, entry_id, kind, title from pack_entries where entry_id = any(:i)"),
                      {"i": list(ids)}).mappings().all()
    by = {r["entry_id"]: dict(r) for r in rows}
    return [by[i] for i in ids if i in by]


_installed = False


def install() -> None:
    global _installed
    if _installed:
        return
    from studio.review import events
    events.on("flag_created", on_flag)
    _installed = True
