# SPDX-License-Identifier: AGPL-3.0-or-later
"""Suggested fixes for rejection clusters (learning-loop 5.2).

`patterns.suggest` (llm pool) gives the model the cluster's live prompt text, up to 20 of its flags' notes and
the top craft-index entries for its reason, and asks by schema for `{explanation, proposed_text, entry_ids}`.
Everything but the instructions goes in as Untrusted blocks (notes are reviewers' words, prompt and pack text
are library content). Entry ids the model names that were not among the entries it was shown are dropped, so
a suggestion only ever cites real, offered entries.

`candidate(...)` turns a suggestion into a candidate version of the prompt (`source=cluster`, `source_ref` =
the cluster id) and points the cluster at it, so each links to the other. It never goes live without a win.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from studio import library
from studio.db import tenant_session
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.llm.untrusted import Untrusted

KIND = FEATURE = "patterns.suggest"
NOTES = 20
HITS = 6
SYSTEM = ("You improve prompts for an AI film studio. Reviewers keep rejecting outputs made with one prompt for "
          "the same reason. Using their notes and the craft entries offered, explain in two or three plain "
          "sentences why the prompt invites this failure, and propose a full replacement text for the prompt. "
          "Keep every {{placeholder}} of the current text exactly as written, change only what fixes the cause, "
          "and list the ids of the craft entries you drew on (only ids from the entries shown).")
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "explanation": {"type": "string"},
        "proposed_text": {"type": "string"},
        "entry_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["explanation", "proposed_text", "entry_ids"],
}
_WORD = re.compile(r"[a-z]{3,}")


def craft_hits(db: Session, reason_code: str, reason_label: str, limit: int = HITS) -> list[dict]:
    """Top craft-index entries for a rejection reason (full-text, any of the reason's words)."""
    words = sorted(set(_WORD.findall(f"{reason_label} {reason_code.replace('_', ' ')}".lower())))
    if not words:
        return []
    rows = db.execute(text(
        "select pack, entry_id, kind, title, body, ts_rank(search, q) as rank "
        "from pack_entries, websearch_to_tsquery('english', :q) q where search @@ q "
        "order by rank desc, pack, entry_id limit :n"), {"q": " or ".join(words), "n": limit}).mappings().all()
    return [dict(r) for r in rows]


def _inputs(db: Session, cluster_id, projects: list[str]) -> dict[str, Any]:
    """What the model is shown. Reviewers' notes come only from `projects`: the projects the person who asked
    for the suggestion may see (learning.view), so a suggestion never quotes a note its asker could not read."""
    from studio.learning import library_service as svc
    from studio.review.verdicts import REASONS
    c = db.execute(text("select * from rejection_clusters where id = :c"), {"c": str(cluster_id)}).mappings().first()
    if c is None:
        raise LookupError("the cluster was removed")
    lib = library.current()
    live = next(v for v in svc.versions(db, lib, c["prompt_key"]) if v.status == "live")
    rows = db.execute(text("select note, project_id from review_flags where cluster_id = :c and note <> '' "
                           "and project_id = any(cast(:ps as uuid[])) order by created_at desc limit :n"),
                      {"c": str(cluster_id), "ps": list(projects), "n": NOTES}).all()
    label = REASONS.get(c["reason_code"], c["reason_code"])
    return {"cluster": c, "live": live, "notes": [r.note for r in rows], "label": label,
            "note_projects": sorted({str(r.project_id) for r in rows}),
            "hits": craft_hits(db, c["reason_code"], label)}


def prompt_parts(i: dict[str, Any]) -> list:
    entries = "\n\n".join(f"[{h['entry_id']}] {h['title']}\n{_body(h['body'])}" for h in i["hits"]) or "(none)"
    return [f"Reason for rejection: {i['label']}.",
            f"The prompt is {i['cluster']['prompt_key']}, live version v{i['live'].label}. Its current text:",
            Untrusted(i["live"].text, source="prompt", ref=f"{i['cluster']['prompt_key']} v{i['live'].label}"),
            f"Reviewers' notes on {len(i['notes'])} rejected outputs:",
            Untrusted("\n".join(f"- {n}" for n in i["notes"]) or "(no notes)", source="flag-notes"),
            "Craft entries you may draw on (id in brackets):",
            Untrusted(entries, source="craft-index")]


def _body(body: Any) -> str:
    if isinstance(body, dict):
        return "\n".join(f"{k}: {v}" for k, v in body.items() if isinstance(v, (str, int, float)))[:1500]
    return str(body)[:1500]


@handler(KIND, pool="llm", max_attempts=2)
def run(ctx: JobContext) -> dict:
    from studio.review.checks import judge_model
    cid = ctx.input["cluster_id"]
    with tenant_session(ctx.company_id) as db:
        i = _inputs(db, cid, list(ctx.input.get("projects") or []))
    ctx.progress(f"Suggesting a fix for {i['label']} on {i['cluster']['prompt_key']}")
    result = ctx.llm(FEATURE, SYSTEM, prompt_parts(i), judge_model(), schema=SCHEMA)
    data = result.data or {}
    offered = {h["entry_id"] for h in i["hits"]}
    cited = [e for e in dict.fromkeys(data.get("entry_ids") or []) if e in offered]  # unknown ids dropped
    explanation = str(data.get("explanation") or "").strip()[:4000]
    proposed = str(data.get("proposed_text") or "").strip()[:20_000]
    with tenant_session(ctx.company_id) as db:
        db.execute(text("update rejection_clusters set suggestion = :s, proposed_text = :p, "
                        "suggestion_entry_ids = :e where id = :c"),
                   {"s": explanation, "p": proposed, "e": cited, "c": str(cid)})
    # `projects`: whose notes the suggestion drew on; a reader must see all of them to read it (suggestion_visible)
    return {"cluster_id": str(cid), "entry_ids": cited, "dropped": len(data.get("entry_ids") or []) - len(cited),
            "projects": i["note_projects"]}


def drawn_projects(db: Session, cluster_id) -> set[str]:
    """The projects whose notes the cluster's current suggestion drew on: from the latest finished
    `patterns.suggest` job; without one, every project with a noted flag in the cluster (the safe side)."""
    r = db.execute(text("select result from jobs where kind = :k and input->>'cluster_id' = :c and state = "
                        "'succeeded' order by finished_at desc nulls last limit 1"),
                   {"k": KIND, "c": str(cluster_id)}).scalar()
    if isinstance(r, dict) and isinstance(r.get("projects"), list):
        return {str(p) for p in r["projects"]}
    return {str(p) for p in db.execute(text("select distinct project_id from review_flags where cluster_id = :c "
                                            "and note <> ''"), {"c": str(cluster_id)}).scalars()}


def suggestion_visible(db: Session, cluster_id, projects: set[uuid.UUID]) -> bool:
    """Whether a reader who may see `projects` may read the suggestion (it can quote notes from its projects)."""
    return drawn_projects(db, cluster_id) <= {str(p) for p in projects}


class Refused(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def suggest(db: Session, company_id: uuid.UUID, cluster_id, *, by: uuid.UUID | None, projects: set[uuid.UUID]):
    """Queue a suggestion drawing only on notes from `projects` (the asker's visible projects)."""
    from studio.jobs import queue
    c = db.execute(text("select prompt_key from rejection_clusters where id = :c"), {"c": str(cluster_id)}).first()
    if c is None:
        raise Refused("not_found", "Cluster not found.", 404)
    if c.prompt_key is None:
        raise Refused("no_prompt", "These outputs used no library prompt, so there is no prompt to fix.")
    return queue.enqueue(db, company_id, KIND, {"cluster_id": str(cluster_id),
                                                "projects": sorted(str(p) for p in projects)}, created_by=by)


def candidate(db: Session, company_id: uuid.UUID, cluster_id, *, body: str | None, why: str | None,
              by: uuid.UUID | None, projects: set[uuid.UUID]):
    """A candidate version of the cluster's prompt from its suggestion (or `body` when given). The suggestion's
    text is used only when its asker-scoped notes all come from projects this person may see."""
    from studio.learning import library_service as svc
    c = db.execute(text("select * from rejection_clusters where id = :c"), {"c": str(cluster_id)}).mappings().first()
    if c is None:
        raise Refused("not_found", "Cluster not found.", 404)
    if c["prompt_key"] is None:
        raise Refused("no_prompt", "These outputs used no library prompt, so there is no prompt to fix.")
    readable = bool(c["suggestion"]) and suggestion_visible(db, cluster_id, projects)
    if not body and c["proposed_text"] and not readable:
        raise Refused("suggestion_hidden", "This suggestion draws on notes from projects you cannot see; write "
                                           "the candidate's text yourself or ask for a new suggestion.", 403)
    text_ = (body or c["proposed_text"] or "").strip()
    if not text_:
        raise Refused("no_suggestion", "Ask for a suggestion first, or give the text of the candidate.")
    from studio.review.verdicts import REASONS
    why = (why or (c["suggestion"] if readable else "") or "").strip() or \
        f"Fix for rejections: {REASONS.get(c['reason_code'])}"
    v = svc.create_version(db, company_id, c["prompt_key"], text_, why, base_version_id=None, by=by,
                           source="cluster", source_ref=str(cluster_id))
    db.execute(text("update rejection_clusters set candidate_version_id = :v where id = :c"),
               {"v": v.id, "c": str(cluster_id)})
    return v
