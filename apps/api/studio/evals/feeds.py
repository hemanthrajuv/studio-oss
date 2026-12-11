# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the arena feeds (evals-and-arena 6.1-6.2).

Promotion: with no winning eval run, a significant arena win of the candidate over the live version (a pool on
the prompt holding both versions as contenders) is the evidence: the pool, the significance figures and a
ratings snapshot. A pool that has the pair but no significant win refuses, naming the shortfall
(PROMOTE_EVIDENCE). `library publish` accepts the same evidence from the promotion row (`publish_evidence`).

Model picks: a model's team rating becomes the mean of its approval rate and its arena win probability against
the scenario's other models, once it has at least 20 decisive votes in that scenario's pools
(TEAM_RATING_HOOKS). The arena figures here are company-wide aggregates (ratings and vote counts, no outputs or
notes), like the benchmark and approval numbers they sit beside.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio.arena import rating

MIN_SCENARIO_VOTES = 20


def _pools_with(db: Session, key: str, candidate_id: str, live_id: str) -> list[dict[str, Any]]:
    return [dict(r) for r in db.execute(text(
        "select p.id, (select id from arena_contenders where pool_id = p.id and ref_kind = 'prompt_version' and "
        "ref_id = :c) as cand, (select id from arena_contenders where pool_id = p.id and ref_kind = "
        "'prompt_version' and ref_id = :l) as live from arena_pools p where p.subject_kind = 'prompt' and "
        "p.subject_ref = :k order by p.created_at desc"),
        {"k": key, "c": str(candidate_id), "l": str(live_id)}).mappings() if r["cand"] and r["live"]]


def arena_evidence(db: Session, key: str, candidate_id: str, live_id: str) -> dict[str, Any] | None:
    from studio.arena import service
    from studio.learning.library_service import Refused
    pools = _pools_with(db, key, candidate_id, live_id)
    if not pools:
        return None
    best = None
    for p in pools:
        stats = service.rate(db, p["id"])   # fresh figures, not a debounced snapshot
        sig = next((s for s in stats["significance"] if s["winner"] == str(p["cand"])
                    and s["loser"] == str(p["live"])), None)
        if sig and sig["significant"]:
            snap = [{"ref_id": r["ref_id"], "display_name": r["display_name"], "rating": float(r["rating"]),
                     "ci_low": float(r["ci_low"]), "ci_high": float(r["ci_high"]), "wins": r["wins"],
                     "losses": r["losses"], "both_bad": r["both_bad"], "votes": r["votes"]}
                    for r in db.execute(text(
                        "select c.ref_id, c.display_name, r.* from arena_ratings r join arena_contenders c on "
                        "c.id = r.contender_id where r.pool_id = :p order by r.rating desc"),
                        {"p": p["id"]}).mappings()]
            return {"arena_pool_id": str(p["id"]), "arena": {**sig, "decisive_votes": stats["decisive"],
                                                             "voters": stats["voters"]}, "ratings": snap}
        if best is None:
            best = (p, sig)
    p, sig = best
    why = "; ".join(sig["shortfall"]) if sig else "the candidate does not lead the live version"
    raise Refused("arena_not_significant", f"No winning eval run, and the arena pool {p['id']} shows no significant "
                                           f"win over the live version: {why}.")


def _promote_evidence(db: Session, key: str, candidate_id: str, live_id: str) -> dict[str, Any] | None:
    return arena_evidence(db, key, candidate_id, live_id)


def publish_evidence(c, company_id, prompt_key: str, version_id: str) -> dict[str, Any] | None:
    """For `library publish` (a maintainer's connection, no tenant): the arena evidence of the newest promotion
    of this version, summarised without company ids, names or voters."""
    ev = c.execute(text(
        "select evidence from prompt_promotions where company_id = :c and prompt_key = :k and to_version_id = :v "
        "and kind = 'promote' and evidence ? 'arena_pool_id' order by promoted_at desc limit 1"),
        {"c": company_id, "k": prompt_key, "v": version_id}).scalar()
    if not ev:
        return None
    a = ev.get("arena") or {}
    rows = ev.get("ratings") or []
    by = {r["ref_id"]: r for r in rows}
    cand = by.get(str(version_id))
    return {"won": True, "via": "arena", "decisive_votes": a.get("decisive_votes"), "voters": a.get("voters"),
            "direct_votes": a.get("direct_votes"), "rating_diff": a.get("diff"), "rating_diff_ci": a.get("diff_ci"),
            "candidate_rating": cand["rating"] if cand else None}


def team_rating(db: Session, scenario_key: str, model_id: str, team: float | None, votes: int) -> dict | None:
    rows = db.execute(text(
        "select ca.ref_id as a, cb.ref_id as b, v.choice from arena_votes v join arena_battles bt on bt.id = "
        "v.battle_id join arena_pools p on p.id = bt.pool_id join arena_contenders ca on ca.id = bt.a_contender_id "
        "join arena_contenders cb on cb.id = bt.b_contender_id where p.subject_kind = 'scenario' and "
        "p.subject_ref = :s and ca.ref_kind = 'model' and cb.ref_kind = 'model' and v.choice in ('a', 'b')"),
        {"s": scenario_key}).mappings().all()
    decisive = [(r["a"], r["b"]) if r["choice"] == "a" else (r["b"], r["a"]) for r in rows]
    mine = [d for d in decisive if model_id in d]
    if len(mine) < MIN_SCENARIO_VOTES:
        return None
    ids = sorted({x for d in decisive for x in d})
    f = rating.fit(ids, decisive, seed=int(uuid.uuid5(uuid.NAMESPACE_URL, scenario_key).int % (2 ** 31)),
                   resamples=200)
    others = [o for o in ids if o != model_id]
    wp = sum(rating.win_probability(f.rating[model_id], f.rating[o]) for o in others) / len(others)
    arena = {"rating": round(f.rating[model_id], 2), "ci_low": round(f.ci[model_id][0], 2),
             "ci_high": round(f.ci[model_id][1], 2), "win_probability": round(wp, 4), "decisive_votes": len(mine)}
    return {"team": round((team + wp) / 2 if team is not None else wp, 4), "arena": arena}


def install() -> None:
    from studio.learning import library_service, model_picks
    if _promote_evidence not in library_service.PROMOTE_EVIDENCE:
        library_service.PROMOTE_EVIDENCE.append(_promote_evidence)
    if team_rating not in model_picks.TEAM_RATING_HOOKS:
        model_picks.TEAM_RATING_HOOKS.append(team_rating)


install()
