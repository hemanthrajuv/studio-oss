# SPDX-License-Identifier: AGPL-3.0-or-later
"""The arena (evals-and-arena 5.1-5.4): pools, blind battles, votes, reveals and ratings.

Pools come from an eval run (candidate against live, or a variant run's variants: one battle per case per pair,
for cases both outputs exist and were scored) or a two-take pair (one battle, contenders the takes). A pool on a
run that is still going stays `preparing`; `arena.prepare` (render pool) makes the blind copies once the run is
over. Every pool, battle, vote and reveal is limited to projects where the caller holds `arena.vote`.

Blindness: before the caller's own vote or skip, battle responses carry the battle id, the case's variables, two
side names and the media kind only. Media streams from `/arena/battles/{id}/media/{side}` (a blind copy), and
sides are shuffled per voter by an HMAC of (battle, voter). Names, tallies and notes come from the reveal, which
answers only after the caller's own vote; voter names appear only in a team workspace.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import itertools
import json
import random
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio.arena import blind, rating
from studio.db import tenant_session
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.learning import evals

PREPARE = "arena.prepare"
RATE = "arena.rate"
SIDES = ("left", "right")
CHOICES = ("left", "right", "skip", "both_bad")
Refused = evals.Refused


def reasons() -> list[dict[str, str]]:
    from studio.review.verdicts import REASONS
    return [{"code": k, "label": v} for k, v in REASONS.items()]


# --- pools ----------------------------------------------------------------------------------------------------

def _uuid(v, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(v))
    except ValueError:
        raise Refused("not_found", f"No such {what}.", 404) from None


def _prompt_label(db: Session, key: str, version_id: str) -> str:
    from studio import library
    from studio.learning import library_service
    try:
        v = next((x for x in library_service.versions(db, library.current(), key) if x.id == str(version_id)), None)
    except Exception:  # noqa: BLE001 - a label is a nicety
        v = None
    return f"v{v.label}" if v else "a version"


def _run_contenders(db: Session, run) -> list[dict[str, Any]]:
    if run["mode"] == "compare":
        return [{"variant": "candidate", "ref_kind": "prompt_version", "ref_id": str(run["candidate_version_id"]),
                 "display_name": f"{_prompt_label(db, run['prompt_key'], run['candidate_version_id'])} (candidate)"},
                {"variant": "live", "ref_kind": "prompt_version", "ref_id": str(run["live_version_id"]),
                 "display_name": f"{_prompt_label(db, run['prompt_key'], run['live_version_id'])} (live)"}]
    vs = run["variants"] or []
    one_prompt = len({v.get("prompt_version_id") for v in vs}) == 1
    models = [str(v.get("model") or v["key"]) for v in vs]
    by_model = one_prompt and len(set(models)) == len(models)   # a repeated model makes each variant a contender
    out = []
    for v in vs:
        if by_model:
            out.append({"variant": v["key"], "ref_kind": "model", "ref_id": str(v.get("model") or v["key"]),
                        "display_name": str(v.get("model") or v["key"])})
        else:
            label = v["key"] if one_prompt else \
                (_prompt_label(db, run["prompt_key"], v["prompt_version_id"]) if v.get("prompt_version_id") else "")
            out.append({"variant": v["key"], "ref_kind": "variant", "ref_id": v["key"],
                        "display_name": f"{v.get('model') or v['key']} · {label}".strip(" ·")})
    return out


def create_pool(db: Session, auth, *, source: str, source_ref: str, projects: set, title: str | None = None,
                subject: tuple[str, str] | None = None) -> dict[str, Any]:
    from studio.jobs import queue
    if source == "eval_run":
        run = db.execute(text("select * from eval_runs where id = :r"),
                         {"r": _uuid(source_ref, "eval run")}).mappings().first()
        if run is None or run["project_id"] not in projects:
            raise Refused("not_found", "No such eval run.", 404)
        if run["status"] in ("failed", "cancelled"):
            raise Refused("run_failed", "This run did not finish, so it has no outputs to compare.")
        if run["mode"] != "compare" and len(run["variants"] or []) < 2:
            raise Refused("too_few_contenders", "A pool needs two or more contenders.", 422)
        contenders = _run_contenders(db, run)
        project_id = run["project_id"]
        kind, ref = subject or ("prompt", run["prompt_key"])
        src = "eval_run" if run["mode"] == "compare" else "online_run"
        title = title or f"{run['prompt_key']}: {len(contenders)} contenders"  # no names: battles stay blind
        ready = run["status"] in ("done", "stopped")
    elif source == "take_pair":
        pair = db.execute(text("select * from take_pairs where id = :p"),
                          {"p": _uuid(source_ref, "take pair")}).mappings().first()
        if pair is None or pair["project_id"] not in projects:
            raise Refused("not_found", "No such take pair.", 404)
        takes = db.execute(text("select id, slot, media_id from takes where pair_id = :p and media_id is not null "
                                "order by slot"), {"p": pair["id"]}).mappings().all()
        if len(takes) < 2:
            raise Refused("not_ready", "Both takes of the pair need a finished output first.")
        contenders = [{"variant": t["slot"], "ref_kind": "take", "ref_id": str(t["id"]),
                       "display_name": f"Take {t['slot']}"} for t in takes[:2]]
        project_id, kind, ref, src = pair["project_id"], "shot", str(pair["shot_id"]), "take_pair"
        title = title or "Two-take pair"
        ready = True
    else:
        raise Refused("bad_source", "Pools come from an eval run or a two-take pair.", 422)
    pid = db.execute(text(
        "insert into arena_pools (company_id, project_id, subject_kind, subject_ref, title, status, source, "
        "source_ref, created_by) values (:c, :p, :k, :r, :t, 'preparing', :s, :sr, :by) returning id"),
        {"c": str(auth.company_id), "p": project_id, "k": kind, "r": ref, "t": title[:200], "s": src,
         "sr": str(source_ref), "by": auth.user_id}).scalar_one()
    for c in contenders:
        db.execute(text("insert into arena_contenders (company_id, pool_id, ref_kind, ref_id, display_name) "
                        "values (:c, :p, :k, :r, :n)"),
                   {"c": str(auth.company_id), "p": pid, "k": c["ref_kind"], "r": c["ref_id"],
                    "n": c["display_name"][:200]})
    db.execute(text("update arena_pools set stats = cast(:s as jsonb) where id = :p"),
               {"s": json.dumps({"variants": {c["variant"]: c["ref_id"] for c in contenders}}), "p": pid})
    if ready:
        queue.enqueue(db, auth.company_id, PREPARE, {"pool_id": str(pid)}, project_id=project_id,
                      created_by=auth.user_id)
    return {"id": str(pid), "status": "preparing"}


def kick(db: Session, pool) -> None:
    """A pool waiting on a run: queue the prepare job once the run is over (and none is queued)."""
    if pool["status"] != "preparing" or (pool["stats"] or {}).get("error") or pool["source"] == "take_pair":
        return
    st = db.execute(text("select status from eval_runs where id = :r"), {"r": pool["source_ref"]}).scalar()
    if st not in ("done", "stopped"):
        return
    if db.execute(text("select 1 from jobs where kind = :k and input->>'pool_id' = :p and state in "
                       "('queued', 'running')"), {"k": PREPARE, "p": str(pool["id"])}).first():
        return
    from studio.jobs import queue
    queue.enqueue(db, pool["company_id"], PREPARE, {"pool_id": str(pool["id"])}, project_id=pool["project_id"])


def _set_error(company_id, pool_id, msg: str) -> None:
    with tenant_session(company_id) as db:
        db.execute(text("update arena_pools set status = 'closed', closed_at = now(), "
                        "stats = stats || jsonb_build_object('error', cast(:e as text)) where id = :p"),
                   {"e": msg[:400], "p": pool_id})


@handler(PREPARE, pool="render", max_attempts=1)
def prepare(ctx: JobContext) -> dict:
    pid = ctx.input["pool_id"]
    try:
        n = _prepare(ctx.company_id, pid)
    except Exception as e:  # noqa: BLE001 - the pool shows why it could not be prepared
        _set_error(ctx.company_id, pid, f"{type(e).__name__}: {e}")
        raise
    return {"battles": n}


def _prepare(company_id, pid) -> int:
    with tenant_session(company_id) as db:
        pool = db.execute(text("select * from arena_pools where id = :p"), {"p": pid}).mappings().one()
        cons = {r["ref_id"]: r["id"] for r in db.execute(text(
            "select id, ref_id from arena_contenders where pool_id = :p"), {"p": pid}).mappings()}
        by_variant = {v: cons[ref] for v, ref in (pool["stats"] or {}).get("variants", {}).items()}
        pairs: list[tuple[dict, dict, dict]] = []   # (input_ref, a, b)
        if pool["source"] == "take_pair":
            takes = db.execute(text("select id, slot, media_id from takes where pair_id = :p and media_id is not null "
                                    "order by slot"), {"p": pool["source_ref"]}).mappings().all()
            a, b = takes[0], takes[1]
            pairs.append(({"shot_id": pool["subject_ref"]},
                          {"variant": a["slot"], "media_id": str(a["media_id"]), "take_id": str(a["id"])},
                          {"variant": b["slot"], "media_id": str(b["media_id"]), "take_id": str(b["id"])}))
        else:
            run = db.execute(text("select * from eval_runs where id = :r"), {"r": pool["source_ref"]}).mappings().one()
            from studio.learning import evalruns
            try:  # the case inputs are shown with each battle; a set deleted since leaves them empty
                cases = {c.id: c for c in evalruns.cases_of(db, run["eval_set_ref"], {run["project_id"]})}
            except Refused:
                cases = {}
            res: dict[str, dict[str, dict]] = {}
            for r in db.execute(text("select case_id, variant, output_ref, score from eval_results where run_id = :r "
                                     "and score is not null order by case_id"), {"r": run["id"]}).mappings():
                media = (r["output_ref"] or {}).get("media_id")
                if media and r["variant"] in by_variant:
                    res.setdefault(r["case_id"], {})[r["variant"]] = {"variant": r["variant"], "media_id": media,
                                                                      "prompt_key": run["prompt_key"],
                                                                      "case_id": r["case_id"]}
            for case_id in sorted(res):
                c = cases.get(case_id)
                inputs = {"case_id": case_id, "variables": dict((c.inputs or {}).get("variables") or {}) if c else {}}
                for va, vb in itertools.combinations(sorted(res[case_id]), 2):
                    pairs.append((inputs, res[case_id][va], res[case_id][vb]))
        n = 0
        for inp, a, b in pairs:
            ma, ta = blind.copy(db, a["media_id"], company_id=company_id, project_id=pool["project_id"])
            mb, tb = blind.copy(db, b["media_id"], company_id=company_id, project_id=pool["project_id"])
            db.execute(text(
                "insert into arena_battles (company_id, pool_id, input_ref, a_contender_id, b_contender_id, a_output, "
                "b_output, a_media_id, b_media_id, source_ref) values (:c, :p, cast(:i as jsonb), :a, :b, "
                "cast(:ao as jsonb), cast(:bo as jsonb), :am, :bm, :sr)"),
                {"c": str(company_id), "p": pid, "i": json.dumps({**inp, "media_kind": blind.media_kind(ta)}),
                 "a": by_variant[a["variant"]], "b": by_variant[b["variant"]], "ao": json.dumps(a),
                 "bo": json.dumps(b), "am": ma, "bm": mb, "sr": str(inp.get("case_id") or pool["source_ref"])})
            n += 1
        db.execute(text("update arena_pools set status = 'open', stats = stats || cast(:s as jsonb) where id = :p"),
                   {"s": json.dumps({"battles": n}), "p": pid})
    return n


def _pool(db: Session, pool_id, projects: set):
    p = db.execute(text("select * from arena_pools where id = :p"), {"p": _uuid(pool_id, "pool")}).mappings().first()
    if p is None or p["project_id"] not in projects:
        raise Refused("not_found", "No such pool.", 404)
    return p


def list_pools(db: Session, auth, projects: set) -> list[dict[str, Any]]:
    rows = db.execute(text(
        "select p.*, (select count(*) from arena_battles b where b.pool_id = p.id) as battles, "
        "(select count(*) from arena_battles b where b.pool_id = p.id and not exists (select 1 from arena_votes v "
        "where v.battle_id = b.id and v.voter_id = :u)) as left_for_me from arena_pools p "
        "where p.project_id = any(:ps) order by p.created_at desc limit 200"),
        {"u": auth.user_id, "ps": list(projects)}).mappings().all()
    for p in rows:
        kick(db, p)
    return [{"id": str(p["id"]), "title": p["title"], "status": p["status"], "subject_kind": p["subject_kind"],
             "subject_ref": p["subject_ref"], "source": p["source"], "source_ref": p["source_ref"],
             "project_id": str(p["project_id"]), "battles": p["battles"], "left_for_me": p["left_for_me"],
             "error": (p["stats"] or {}).get("error"), "created_at": p["created_at"].isoformat()} for p in rows]


def _live_version(db: Session, key: str) -> str | None:
    from studio import library
    from studio.learning import library_service
    try:
        return library_service.pointer(db, library.current(), key).live_version_id
    except Exception:  # noqa: BLE001
        return None


def pool_out(db: Session, auth, pool_id, projects: set) -> dict[str, Any]:
    p = _pool(db, pool_id, projects)
    kick(db, p)
    cons = db.execute(text("select c.id, c.ref_kind, c.ref_id, c.display_name, r.rating, r.ci_low, r.ci_high, "
                           "r.wins, r.losses, r.both_bad, r.votes from arena_contenders c left join arena_ratings r "
                           "on r.contender_id = c.id where c.pool_id = :p order by r.rating desc nulls last, "
                           "c.display_name"), {"p": p["id"]}).mappings().all()
    f = lambda v: None if v is None else float(v)  # noqa: E731
    stats = p["stats"] or {}
    out = {"id": str(p["id"]), "title": p["title"], "status": p["status"], "subject_kind": p["subject_kind"],
           "subject_ref": p["subject_ref"], "source": p["source"], "source_ref": p["source_ref"],
           "project_id": str(p["project_id"]), "error": stats.get("error"), "battles": stats.get("battles", 0),
           "reasons": reasons(), "prompt_key": None, "live_version_id": None,
           "ratings": [{"contender_id": str(c["id"]), "display_name": c["display_name"], "ref_kind": c["ref_kind"],
                        "ref_id": c["ref_id"], "rating": f(c["rating"]), "ci_low": f(c["ci_low"]),
                        "ci_high": f(c["ci_high"]), "wins": c["wins"] or 0, "losses": c["losses"] or 0,
                        "both_bad": c["both_bad"] or 0, "votes": c["votes"] or 0} for c in cons],
           "decisive_votes": stats.get("decisive", 0), "voters": stats.get("voters", 0),
           "left_win_rate": stats.get("left_win_rate"), "significance": stats.get("significance", []),
           "rated_at": stats.get("rated_at"), "created_at": p["created_at"].isoformat()}
    if p["subject_kind"] == "prompt":
        out["prompt_key"] = p["subject_ref"]
        out["live_version_id"] = _live_version(db, p["subject_ref"])
    return out


def close(db: Session, pool_id, projects: set) -> dict[str, Any]:
    p = _pool(db, pool_id, projects)
    db.execute(text("update arena_pools set status = 'closed', closed_at = now() where id = :p"), {"p": p["id"]})
    return {"id": str(p["id"]), "status": "closed"}


def scenario_quote(db: Session, auth, *, scenario_key: str, project_id, models: list[str],
                   eval_set: str | None = None) -> dict[str, Any]:
    """A variant-run quote of the scenario's prompt on each model (the library prompt for the scenario, else
    keyframe.still), on the given eval set or the prompt's library or company set."""
    from studio import library
    from studio.evals import online
    lib = library.current()
    key = next((k for k, p in sorted(lib.prompts.items()) if p.scenario_key == scenario_key), "keyframe.still")
    ref = eval_set
    if ref is None:
        lk = next((k for k, s in sorted(lib.eval_sets.items()) if s.prompt_key == key), None)
        if lk is not None:
            from studio.learning import evalruns
            ref = evalruns.LIB + lk
        else:
            own = db.execute(text("select id from eval_sets where prompt_key = :k order by created_at desc limit 1"),
                             {"k": key}).scalar()
            ref = str(own) if own else None
    if ref is None:
        raise Refused("no_eval_set", f"There is no eval set for {key}; make one before comparing models.", 422)
    live = _live_version(db, key)
    models = list(dict.fromkeys(m.strip() for m in models if m.strip()))
    if len(models) < 2:
        raise Refused("too_few_variants", "Compare at least two models.", 422)
    q = online.quote(db, auth, prompt_key=key, set_ref=ref, project_id=project_id,
                     variants=[{"key": m[:80], "model": m, "prompt_version_id": live} for m in models])
    return {**q, "prompt_key": key, "eval_set_ref": ref, "scenario_key": scenario_key}


# --- battles --------------------------------------------------------------------------------------------------

def shown_left(battle_id, voter_id) -> str:
    """Which contender ('a' or 'b') this voter sees on the left: a keyed hash, so stable but unguessable."""
    from studio.config import get_settings
    mac = hmac.new(get_settings().secret_key.encode(), f"arena:{battle_id}:{voter_id}".encode(), hashlib.sha256)
    return "a" if mac.digest()[0] % 2 == 0 else "b"


def _battle(db: Session, battle_id, projects: set):
    b = db.execute(text("select b.*, p.project_id, p.status as pool_status from arena_battles b join arena_pools p "
                        "on p.id = b.pool_id where b.id = :b"), {"b": _uuid(battle_id, "battle")}).mappings().first()
    if b is None or b["project_id"] not in projects:
        raise Refused("not_found", "No such battle.", 404)
    return b


def _my_vote(db: Session, battle_id, user_id):
    return db.execute(text("select * from arena_votes where battle_id = :b and voter_id = :u"),
                      {"b": battle_id, "u": user_id}).mappings().first()


def battle_view(b, user_id) -> dict[str, Any]:
    """What a voter may see before voting: nothing that names a contender."""
    inp = dict(b["input_ref"] or {})
    return {"battle_id": str(b["id"]), "pool_id": str(b["pool_id"]), "media_kind": inp.pop("media_kind", "image"),
            "input": {"variables": inp.get("variables") or {}}, "sides": list(SIDES),
            "media": {s: f"/api/arena/battles/{b['id']}/media/{s}" for s in SIDES}}


def next_battle(db: Session, auth, pool_id, projects: set) -> dict[str, Any] | None:
    p = _pool(db, pool_id, projects)
    if p["status"] != "open":
        return None
    rows = db.execute(text(
        "select b.*, (select count(*) from arena_votes v where v.battle_id = b.id) as n from arena_battles b "
        "where b.pool_id = :p and not exists (select 1 from arena_votes v where v.battle_id = b.id and "
        "v.voter_id = :u)"), {"p": p["id"], "u": auth.user_id}).mappings().all()
    if not rows:
        return None
    least = min(r["n"] for r in rows)
    pick = random.SystemRandom().choice([r for r in rows if r["n"] == least])
    left = db.execute(text("select count(*) from arena_battles b where b.pool_id = :p"), {"p": p["id"]}).scalar()
    return {**battle_view(pick, auth.user_id), "progress": {"left": len(rows), "battles": left}}


def media(db: Session, auth, battle_id, side: str, projects: set) -> tuple[bytes, str]:
    if side not in SIDES:
        raise Refused("not_found", "No such side.", 404)
    b = _battle(db, battle_id, projects)
    left = shown_left(b["id"], auth.user_id)
    which = left if side == "left" else ("b" if left == "a" else "a")
    asset = b["a_media_id"] if which == "a" else b["b_media_id"]
    row = db.execute(text("select key, content_type from assets where id = :i"), {"i": asset}).first()
    if row is None:
        raise Refused("not_found", "This output is gone.", 404)
    from studio.media.store import get_store
    return get_store().get(row.key), row.content_type


def vote(db: Session, auth, battle_id, projects: set, *, choice: str, reason_code: str | None = None,
         note: str = "", seconds: int | None = None) -> dict[str, Any]:
    from studio.review.verdicts import REASONS
    b = _battle(db, battle_id, projects)
    if b["pool_status"] != "open":
        raise Refused("pool_closed", "This pool is closed.")
    if choice not in CHOICES:
        raise Refused("bad_choice", "Vote left, right, skip or both bad.", 422)
    if choice == "both_bad":
        if not reason_code:
            raise Refused("reason_required", "Say why both are bad.", 422)
        if reason_code not in REASONS:
            raise Refused("bad_reason", f"Unknown reason {reason_code}.", 422)
    elif reason_code is not None and reason_code not in REASONS:
        raise Refused("bad_reason", f"Unknown reason {reason_code}.", 422)
    if _my_vote(db, b["id"], auth.user_id):
        raise Refused("already_voted", "You have already voted on this battle; the first vote stands.")
    left = shown_left(b["id"], auth.user_id)
    stored = {"left": left, "right": "b" if left == "a" else "a"}.get(choice, choice)
    db.execute(text("insert into arena_votes (company_id, battle_id, voter_id, shown_left, choice, reason_code, note, "
                    "seconds) values (:c, :b, :u, :l, :ch, :r, :n, :s)"),
               {"c": str(auth.company_id), "b": b["id"], "u": auth.user_id, "l": left, "ch": stored,
                "r": reason_code if choice == "both_bad" else None, "n": (note or "")[:2000], "s": seconds})
    if choice == "both_bad":
        for key in {k for k in ((b["a_output"] or {}).get("prompt_key"), (b["b_output"] or {}).get("prompt_key")) if k}:
            db.execute(text("insert into rejection_clusters (company_id, reason_code, prompt_key) values (:c, :r, :k) "
                            "on conflict (company_id, reason_code, prompt_key) do nothing"),
                       {"c": str(auth.company_id), "r": reason_code, "k": key})
    if choice != "skip":
        queue_rate(db, auth.company_id, b["pool_id"], b["project_id"])
    return reveal(db, auth, b["id"], projects)


def queue_rate(db: Session, company_id, pool_id, project_id) -> None:
    """Debounced: one queued rating per pool. The queued job is locked until this vote commits, so no worker can
    claim it (claim skips locked rows) and rate without this vote; a job a worker is already claiming is not seen
    here, and a fresh one is queued instead."""
    if db.execute(text("select 1 from jobs where kind = :k and input->>'pool_id' = :p and state = 'queued' "
                       "for update skip locked"), {"k": RATE, "p": str(pool_id)}).first():
        return
    from studio.jobs import queue
    queue.enqueue(db, company_id, RATE, {"pool_id": str(pool_id)}, project_id=project_id)


def _team(db: Session) -> bool:
    return (db.execute(text("select count(*) from memberships")).scalar() or 0) > 1


def reveal(db: Session, auth, battle_id, projects: set) -> dict[str, Any]:
    b = _battle(db, battle_id, projects)
    mine = _my_vote(db, b["id"], auth.user_id)
    if mine is None:
        raise Refused("vote_first", "Vote or skip this battle to see who made each side.", 403)
    left = mine["shown_left"]
    right = "b" if left == "a" else "a"
    cons = {r["id"]: r for r in db.execute(text("select id, display_name from arena_contenders where id in (:a, :b)"),
                                           {"a": b["a_contender_id"], "b": b["b_contender_id"]}).mappings()}
    side = {"a": b["a_contender_id"], "b": b["b_contender_id"]}
    rel = {left: "left", right: "right", "skip": "skip", "both_bad": "both_bad"}
    votes = db.execute(text("select v.voter_id, v.choice, v.reason_code, v.note, u.name from arena_votes v "
                            "left join users u on u.id = v.voter_id where v.battle_id = :b order by v.created_at"),
                       {"b": b["id"]}).mappings().all()
    tally = {"left": 0, "right": 0, "both_bad": 0, "skip": 0}
    for v in votes:
        tally[rel[v["choice"]]] += 1
    team = _team(db)
    return {"battle_id": str(b["id"]), "pool_id": str(b["pool_id"]),
            "left": {"display_name": cons[side[left]]["display_name"], "contender_id": str(side[left])},
            "right": {"display_name": cons[side[right]]["display_name"], "contender_id": str(side[right])},
            "my_vote": {"choice": rel[mine["choice"]], "reason_code": mine["reason_code"]}, "tally": tally,
            "notes": [v["note"] for v in votes if v["note"] and v["voter_id"] != auth.user_id],
            "voters": [{"name": v["name"], "choice": rel[v["choice"]], "reason_code": v["reason_code"]}
                       for v in votes] if team else None}


# --- ratings --------------------------------------------------------------------------------------------------

def eligible_voters(db: Session) -> int:
    from studio.evals.perms import ARENA_VOTE
    from studio.people.permissions import allows
    return sum(1 for (r,) in db.execute(text("select role from memberships")).all() if allows(r, ARENA_VOTE))


def rate(db: Session, pool_id) -> dict[str, Any]:
    from studio.evals import calibration
    cons = [str(r[0]) for r in db.execute(text("select id from arena_contenders where pool_id = :p order by id"),
                                          {"p": pool_id}).all()]
    rows = db.execute(text("select v.choice, v.shown_left, v.voter_id, b.a_contender_id, b.b_contender_id "
                           "from arena_votes v join arena_battles b on b.id = v.battle_id where b.pool_id = :p"),
                      {"p": pool_id}).mappings().all()
    decisive, direct, both_bad, votes_of = [], [], {c: 0 for c in cons}, {c: 0 for c in cons}
    left_wins = 0
    for r in rows:
        a, bb = str(r["a_contender_id"]), str(r["b_contender_id"])
        if r["choice"] in ("a", "b"):
            w, l = (a, bb) if r["choice"] == "a" else (bb, a)
            decisive.append((w, l))
            direct.append((w, l, str(r["voter_id"])))
            left_wins += r["choice"] == r["shown_left"]
            votes_of[a] += 1
            votes_of[bb] += 1
        elif r["choice"] == "both_bad":
            both_bad[a] += 1
            both_bad[bb] += 1
    f = rating.fit(cons, decisive, seed=int(uuid.UUID(str(pool_id)).int % (2 ** 31)))
    bar = calibration.settings(db)
    need_voters = max(1, min(int(bar["arena_min_voters"]), eligible_voters(db)))
    db.execute(text("delete from arena_ratings where pool_id = :p"), {"p": pool_id})
    for c in cons:
        db.execute(text("insert into arena_ratings (company_id, pool_id, contender_id, rating, ci_low, ci_high, wins, "
                        "losses, both_bad, votes) select company_id, :p, :c, :r, :lo, :hi, :w, :l, :bb, :v "
                        "from arena_pools where id = :p"),
                   {"p": pool_id, "c": c, "r": round(f.rating[c], 2), "lo": round(f.ci[c][0], 2),
                    "hi": round(f.ci[c][1], 2), "w": sum(1 for w, _ in decisive if w == c),
                    "l": sum(1 for _, l in decisive if l == c), "bb": both_bad[c], "v": votes_of[c]})
    sig = []
    for a, b in itertools.permutations(cons, 2):
        if f.rating[a] <= f.rating[b]:
            continue
        s = rating.significance(f, a, b, direct, min_votes=int(bar["arena_min_votes"]), min_voters=need_voters)
        sig.append({"winner": a, "loser": b, "significant": s.significant, "direct_votes": s.direct_votes,
                    "voters": s.voters, "needed_votes": s.needed_votes, "needed_voters": s.needed_voters,
                    "diff": round(s.diff, 2), "diff_ci": [round(s.diff_ci[0], 2), round(s.diff_ci[1], 2)],
                    "shortfall": s.shortfall})
    stats = {"decisive": len(decisive), "voters": len({v for _, _, v in direct}),
             "left_win_rate": round(left_wins / len(decisive), 4) if decisive else None, "significance": sig,
             "rated_at": dt.datetime.now(dt.UTC).isoformat()}
    db.execute(text("update arena_pools set stats = stats || cast(:s as jsonb) where id = :p"),
               {"s": json.dumps(stats), "p": pool_id})
    return stats


@handler(RATE, pool="llm", max_attempts=2)
def rate_job(ctx: JobContext) -> dict:
    with tenant_session(ctx.company_id) as db:
        s = rate(db, ctx.input["pool_id"])
    return {"decisive": s["decisive"]}
