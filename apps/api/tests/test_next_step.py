# SPDX-License-Identifier: AGPL-3.0-or-later
"""Desk derivation: current stage, stage states, progress and the next step (pure)."""
import datetime as dt

from studio.projects import next_step as N

T0 = dt.datetime(2026, 12, 1, 9, 0)


def short_film(passed=(), needs_look=()):
    spec = [("premise", "Premise", "Gate A"), ("script", "Script", "Gate B"),
            ("breakdown", "Breakdown", "Gate C"), ("preproduction", "Pre-production", None),
            ("references", "References", "Gate D"),
            ("generation", "Generation", None)]
    return [N.StageView(id=k, kind=k, name=n, gate=g, passed=k in passed, needs_look=k in needs_look)
            for k, n, g in spec]


def test_current_stage_is_first_unpassed_gate():
    assert N.current_stage(short_film()).kind == "premise"
    assert N.current_stage(short_film(passed={"premise"})).kind == "script"
    assert N.current_stage(short_film(passed={"premise", "script", "breakdown"})).kind == "references"
    everything = short_film(passed={"premise", "script", "breakdown", "references"})
    assert N.current_stage(everything).kind == "generation"
    assert N.current_stage([]) is None


def test_states_and_blocking_gate():
    stages = short_film(passed={"premise"})
    rail = {s["kind"]: s for s in N.states(stages)}
    assert {k: s["state"] for k, s in rail.items()} == {
        "premise": "passed", "script": "open", "breakdown": "open", "preproduction": "none",
        "references": "open", "generation": "none"}
    assert [k for k, s in rail.items() if s["current"]] == ["script"]
    assert [k for k, s in rail.items() if s["locked"]] == ["breakdown", "preproduction", "references",
                                                           "generation"]
    assert rail["generation"]["waiting_for"] == "Gate D" and rail["breakdown"]["waiting_for"] == "Gate B"
    assert N.blocking_gate(stages, 5).kind == "references"
    assert N.blocking_gate(stages, 1) is None  # a stage's own gate never blocks it
    assert N.blocking_gate(stages, 2).kind == "script"
    looked = N.states(short_film(passed={"premise"}, needs_look={"premise"}))
    assert looked[0]["state"] == "needs_look" and looked[0]["gate"] == "Gate A"


def test_progress():
    assert N.progress(short_film(passed={"premise", "script"})) == {"passed": 2, "gated": 4, "percent": 50}
    assert N.progress([]) == {"passed": 0, "gated": 0, "percent": 0}


def test_needs_a_look_outranks_an_overdue_task():
    overdue = N.OpenTask("t1", "Lock Mira's face", dt.date(2020, 1, 1), T0)
    look = N.Step(kind="needs_look", label="Gate A needs a look")
    step = N.derive(current=short_film()[0], needs_look=[look], approvable=[N.Step("approve", "Pass Gate A")],
                    open_tasks=[overdue])
    assert step == look


def test_order_after_needs_a_look():
    cur = short_film(passed={"premise"})[1]
    approve = N.Step("approve", "Pass Gate B")
    feature = N.Step("feature", "Review script draft")
    tasks = [N.OpenTask("late", "Later", dt.date(2026, 12, 20), T0),
             N.OpenTask("undated", "Undated", None, T0 - dt.timedelta(days=9)),
             N.OpenTask("soon", "Soon", dt.date(2026, 12, 14), T0)]
    assert N.derive(current=cur, approvable=[approve], feature=[feature], open_tasks=tasks) == approve
    assert N.derive(current=cur, feature=[feature], open_tasks=tasks) == feature
    task_step = N.derive(current=cur, open_tasks=tasks, project_link="/p/1")
    assert (task_step.item_id, task_step.link) == ("soon", "/p/1/board")
    fallback = N.derive(current=cur, project_link="/p/1")
    assert (fallback.kind, fallback.label, fallback.link) == ("open_stage", "Open Script", "/p/1/script")
    assert N.derive(current=None) is None


def test_sort_open_tasks_undated_last():
    tasks = [N.OpenTask("u", "u", None, T0), N.OpenTask("b", "b", dt.date(2026, 12, 2), T0),
             N.OpenTask("a2", "a2", dt.date(2026, 12, 1), T0 + dt.timedelta(1)),
             N.OpenTask("a1", "a1", dt.date(2026, 12, 1), T0)]
    assert [t.id for t in N.sort_open_tasks(tasks)] == ["a1", "a2", "b", "u"]
