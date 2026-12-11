# SPDX-License-Identifier: AGPL-3.0-or-later
"""The registered step kinds: each one a thin adapter over an action an earlier change already offers.

Adapters call the same route functions the buttons call, with the run starter's `Auth` and the run's
transaction, so `load_project` permission checks, gates, ceilings and row-level security apply unchanged.
"""
from __future__ import annotations

import uuid

from studio.workflows.registry import Input, StepKind, register

EDIT, GEN = "content.edit", "generation.run"


# --- shared helpers --------------------------------------------------------------------------------------

def _uuid(v) -> uuid.UUID:
    return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))


def _result(jobs) -> dict:
    return dict(jobs[0].result or {}) if jobs else {}


def _version_ref(type_: str):
    def output(sc, jobs) -> dict:
        r = _result(jobs)
        return {"type": type_, "id": r["version_id"], "version": r.get("n")}
    return output


def _version_text(db, ref: dict) -> str:
    from studio.writing.models import WorkVersion
    v = db.get(WorkVersion, _uuid(ref["id"]))
    return v.body if v else ""


def _send_back(sc) -> uuid.UUID | None:
    """For a revised round: the previous round's version, with the judge's notes added to it as open notes
    (the revision answers them, as it answers a person's notes)."""
    if sc.previous is None or not sc.kind.revisable:
        return None
    from studio.writing import docs
    from studio.writing.models import WorkVersion
    v = sc.db.get(WorkVersion, _uuid(sc.previous["id"]))
    for note in sc.notes:
        docs.add_note(sc.db, v, f"Judge: {note}"[:4000], by=None)
    return v.id


def _latest(db, project_id, kind: str) -> uuid.UUID | None:
    from studio.writing import docs
    v = docs.latest(db, docs.item(db, project_id, kind).id)
    return v.id if v else None


# --- development stages ------------------------------------------------------------------------------------

def _premise_start(sc) -> list:
    from studio.writing import routes as w
    return [w.run_premise(sc.project.id, w.RunIn(max_cost_usd=sc.ceiling, from_version_id=_send_back(sc)),
                          sc.auth, sc.db)]


def _script_start(sc) -> list:
    from studio.writing import script as s
    prev = _send_back(sc)
    if prev is not None:
        return [s.post_revise(sc.project.id, s.ScriptRevise(from_version_id=prev, max_cost_usd=sc.ceiling),
                              sc.auth, sc.db)]
    return [s.post_draft(sc.project.id, s.ScriptRun(max_cost_usd=sc.ceiling), sc.auth, sc.db)]


def _critique_start(sc) -> list:
    from studio.writing import critique as c
    ref = sc.input("script")
    vid = _uuid(ref["id"]) if ref else _latest(sc.db, sc.project.id, "script")
    if vid is None:
        from studio.projects.errors import ApiError
        raise ApiError(409, "no_script", "There is no script version to critique yet.")
    return [c.post_critique(sc.project.id, vid, c.CritiqueRun(max_cost_usd=sc.ceiling), sc.auth, sc.db)]


def _critique_output(sc, jobs) -> dict:
    r = _result(jobs)
    return {"type": "critique", "id": r["critique_id"], "version": r.get("round"), "score": r.get("score")}


def _critique_text(db, ref: dict) -> str:
    from studio.writing.critique_models import Critique
    c = db.get(Critique, _uuid(ref["id"]))
    return c.body_md if c else ""


def _breakdown_start(sc) -> list:
    from studio.preproduction.breakdown import routes as b
    _send_back(sc)
    return [b.run_breakdown(sc.project.id, b.RunIn(max_cost_usd=sc.ceiling), sc.auth, sc.db)]


# --- pre-production -----------------------------------------------------------------------------------------

def _cards_start(sc) -> list:
    from studio.preproduction import cards as c
    c.setup(sc.db, sc.auth, sc.project)
    sc.db.flush()
    todo = [x.key for x in c.cards_out(sc.db, sc.project).cards if not x.latest_version_id or sc.round > 1]
    if not todo:
        from studio.projects.errors import ApiError
        raise ApiError(409, "nothing_to_draft", "Every card already has a version.")
    return [c.draft_card(sc.project.id, key, c.DraftIn(max_cost_usd=sc.ceiling), sc.auth, sc.db) for key in todo]


def _cards_output(sc, jobs) -> dict:
    ids = [(j.result or {}).get("version_id") for j in jobs]
    return {"type": "card_versions", "id": ids[0] if ids else None, "ids": [i for i in ids if i], "version": None}


def _cards_text(db, ref: dict) -> str:
    return "\n\n".join(_version_text(db, {"id": i}) for i in ref.get("ids") or [])


def _references_start(sc) -> list:
    from studio.db.models import Job
    from studio.references import routes as r
    from studio.references import service
    jobs = []
    for asset_id in sorted(service.project_asset_ids(sc.db, sc.project.id), key=str):
        started = r.start_research(sc.project.id, r.ResearchIn(asset_id=asset_id, steer=""), sc.auth, sc.db)
        jobs.append(sc.db.get(Job, started.job.id))
    if not jobs:
        from studio.projects.errors import ApiError
        raise ApiError(409, "nothing_to_research", "The project has no library assets to research yet.")
    return jobs


def _references_output(sc, jobs) -> dict:
    runs = [(j.result or {}).get("run_id") for j in jobs]
    return {"type": "references", "id": runs[0] if runs else None, "ids": runs, "version": None,
            "proposed": sum(int((j.result or {}).get("proposed") or 0) for j in jobs)}

# --- generation (paid: one quote per shot, accepted by the run's budget) ----------------------------------------

def _shots(db, project_id) -> list:
    from sqlalchemy import select

    from studio.preproduction.models import Shot
    return list(db.scalars(select(Shot).where(Shot.project_id == project_id, Shot.archived_at.is_(None))
                           .order_by(Shot.position, Shot.code)))


def _has_drafts(db, shot_id) -> bool:
    from sqlalchemy import select

    from studio.generation.models import Keyframe
    return db.scalar(select(Keyframe.id).where(Keyframe.shot_id == shot_id, Keyframe.tier == "draft").limit(1)) is not None


def _has_final(db, shot) -> bool:
    from sqlalchemy import select

    from studio.generation.models import Keyframe
    return db.scalar(select(Keyframe.id).where(Keyframe.shot_id == shot.id, Keyframe.tier == "final",
                                               Keyframe.parent_id == shot.chosen_keyframe_id).limit(1)) is not None


def _draft_quotes(sc) -> list:
    from studio.generation import keyframes
    count = int(sc.step.settings.get("count", 2))
    return [keyframes.quote_drafts(sc.db, sc.auth, sc.project, shot, count=count, model_id=sc.model, via="workflow_run")
            for shot in _shots(sc.db, sc.project.id) if not _has_drafts(sc.db, shot.id)]


def _final_quotes(sc) -> list:
    from studio.generation import keyframes
    from studio.generation.models import Keyframe
    out = []
    for shot in _shots(sc.db, sc.project.id):
        if shot.chosen_keyframe_id is None or _has_final(sc.db, shot):
            continue
        draft = sc.db.get(Keyframe, shot.chosen_keyframe_id)
        out.append(keyframes.quote_final(sc.db, sc.auth, sc.project, shot, draft, model_id=sc.model, via="workflow_run"))
    return out


def _accept_all(sc, quotes_) -> list:
    """Say yes to each quote with the run's accepted budget standing as the yes (generation-core's
    `accepted_via = workflow_run`); `run_scope.check("spend")` refuses the first one past the budget left."""
    from decimal import Decimal

    from studio.agent import scope as run_scope
    from studio.db.models import Job
    from studio.generation import quotes
    from studio.projects.errors import ApiError
    if not quotes_:
        raise ApiError(409, "nothing_to_render", "Every shot already has what this step makes.")
    jobs = []
    for q in quotes_:
        run_scope.check("spend", amount=Decimal(str(q.total_usd or 0)), target=str(q.id))
        if q.state == "accepted":  # a free quote is accepted when it is made; its jobs are already queued
            from sqlalchemy import select
            q.accepted_run_id = sc.run.id
            jobs += list(sc.db.scalars(select(Job).where(Job.input["quote_id"].astext == str(q.id))
                                       .order_by(Job.created_at)))
            continue
        got = quotes.accept(sc.db, sc.auth, q, via="workflow_run", run_id=sc.run.id)
        if isinstance(got, quotes.Refusal):
            raise ApiError(got.status, got.error, got.detail, **got.extra)
        jobs += [sc.db.get(Job, j) for j in got]
    return jobs


def _keyframes_start(sc) -> list:
    return _accept_all(sc, _draft_quotes(sc))


def _finals_start(sc) -> list:
    return _accept_all(sc, _final_quotes(sc))


def _priced(sc, make) -> "Decimal":
    """One round's price: the same quotes the step would ask for, made in a savepoint and rolled back."""
    from decimal import Decimal
    nested = sc.db.begin_nested()
    try:
        return sum((Decimal(str(q.total_usd or 0)) for q in make(sc)), Decimal(0))
    finally:
        nested.rollback()


def _keyframes_estimate(sc):
    return _priced(sc, _draft_quotes)


def _finals_estimate(sc):
    return _priced(sc, _final_quotes)


def _keyframes_output(type_: str):
    def output(sc, jobs) -> dict:
        from sqlalchemy import select

        from studio.generation.models import Keyframe
        qids = {(j.input or {}).get("quote_id") for j in jobs} - {None}
        ks = sc.db.scalars(select(Keyframe).where(Keyframe.quote_id.in_([_uuid(q) for q in qids]))
                           .order_by(Keyframe.created_at)).all() if qids else []
        ids = [str(k.id) for k in ks]
        return {"type": type_, "id": ids[0] if ids else None, "ids": ids, "version": None,
                "quote_ids": sorted(qids)}
    return output


PREMISE = register(StepKind(
    "dev.premise.draft", "Draft the premise",
    "Writes a premise version from the project's idea (a revision answering notes in later rounds).",
    (Input("idea", ("idea",), ("idea",), required=False, description="The project's idea (default)."),),
    "premise_version", paid=False, pool="llm", permission=EDIT, model_kind="text",
    start=_premise_start, output=_version_ref("premise_version"), text=_version_text))

SCRIPT = register(StepKind(
    "dev.script.draft", "Draft the script",
    "Writes a script version from the approved premise (needs Gate A passed); later rounds revise it.",
    (Input("premise", ("premise_version",), ("premise",), description="The premise it is written from."),),
    "script_version", paid=False, pool="llm", permission=EDIT, model_kind="text",
    start=_script_start, output=_version_ref("script_version"), text=_version_text))

CRITIQUE = register(StepKind(
    "dev.script.critique", "Critique the script",
    "Critiques a script version (a critique round with notes).",
    (Input("script", ("script_version",), ("script",), description="The script version critiqued."),),
    "critique", paid=False, pool="llm", permission=EDIT, model_kind="text", revisable=False,
    start=_critique_start, output=_critique_output, text=_critique_text))

BREAKDOWN = register(StepKind(
    "dev.breakdown.draft", "Break down the script",
    "Writes a breakdown version (scenes, beats, characters, locations, props) of the approved script.",
    (Input("script", ("script_version",), ("script",), description="The approved script."),),
    "breakdown_version", paid=False, pool="llm", permission=EDIT, model_kind="text",
    start=_breakdown_start, output=_version_ref("breakdown_version"), text=_version_text))

CARDS = register(StepKind(
    "pre.cards.draft", "Draft the cards",
    "Sets up the cards of the approved breakdown and drafts every card that has no version yet.",
    (Input("breakdown", ("breakdown_version",), ("breakdown",), description="The approved breakdown."),),
    "card_versions", paid=False, pool="llm", permission=EDIT, model_kind="text", revisable=False,
    start=_cards_start, output=_cards_output, text=_cards_text))

REFERENCES = register(StepKind(
    "pre.references.research", "Research references",
    "Researches reference pictures for the project's library assets; findings stay proposed.",
    (Input("cards", ("card_versions",), ("cards",), required=False, description="The cards whose assets are researched."),),
    "references", paid=False, pool="llm", permission=EDIT, model_kind="text", revisable=False,
    start=_references_start, output=_references_output))

KEYFRAMES = register(StepKind(
    "gen.keyframes.draft", "Draft keyframes",
    "Quotes and renders draft keyframes for each shot that has none (needs Gate D passed).",
    (Input("shots", (), ("shots",), description="The project's shots."),),
    "keyframes", paid=True, pool="gen", permission=GEN, model_kind="image", revisable=False,
    start=_keyframes_start, output=_keyframes_output("keyframes"), estimate=_keyframes_estimate))

FINALS = register(StepKind(
    "gen.keyframes.final", "Final keyframes",
    "Quotes and renders the final keyframe of each shot's chosen draft.",
    (Input("keyframes", ("keyframes",), ("keyframes",), description="The shots' chosen drafts."),),
    "final_keyframes", paid=True, pool="gen", permission=GEN, model_kind="image", revisable=False,
    start=_finals_start, output=_keyframes_output("final_keyframes"), estimate=_finals_estimate))
