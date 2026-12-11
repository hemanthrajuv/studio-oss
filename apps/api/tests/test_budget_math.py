# SPDX-License-Identifier: AGPL-3.0-or-later
"""Budget arithmetic: planned vs spent, thresholds and run checks (pure)."""
from decimal import Decimal as D

from studio.projects import budget_math as B

STAGES = [("s-script", "Script", "script"), ("s-gen", "Generation", "generation"),
          ("s-edit", "Edit", "edit")]


def test_spend_by_stage_and_other():
    t = B.table(B.Plan(D(400), D(20)), {"s-gen": B.Plan(D(250))},
                {"s-gen": B.Amount(D(180), D(3)), None: B.Amount(D(15)), "s-script": B.Amount(D(5))},
                STAGES)
    gen = next(r for r in t["stages"] if r["label"] == "Generation")
    assert gen["credits"] == {"planned": D(250), "spent": D(180), "remaining": D(70), "percent": 72}
    assert gen["gpu_hours"]["planned"] is None and gen["gpu_hours"]["percent"] is None
    assert [r["label"] for r in t["stages"]] == ["Script", "Generation", "Other"]  # Edit: no plan, no spend
    assert t["stages"][-1]["credits"]["spent"] == D(15)
    assert t["project"]["credits"]["spent"] == D(200)  # unattributed spend counts toward the total
    assert t["project"]["gpu_hours"] == {"planned": D(20), "spent": D(3), "remaining": D(17), "percent": 15}


def test_spend_on_a_removed_stage_lands_in_other():
    t = B.table(None, {}, {"gone": B.Amount(D(7))}, STAGES)
    assert [r["label"] for r in t["stages"]] == ["Other"]


def test_thresholds():
    plan = B.Plan(D(100))
    assert B.thresholds_reached(plan, B.Amount(D(78))) == []
    assert B.thresholds_reached(plan, B.Amount(D(82))) == [("credits", 80)]
    assert B.thresholds_reached(plan, B.Amount(D(100))) == [("credits", 80), ("credits", 100)]
    assert B.thresholds_reached(B.Plan(None, D(10)), B.Amount(D(500), D(8))) == [("gpu_hours", 80)]
    assert B.thresholds_reached(B.Plan(), B.Amount(D(1000))) == []


def test_percent_rounding_and_zero_plan():
    assert B.percent(D(3), D(2)) == 67
    assert B.percent(D(0), D(0)) == 0 and B.percent(D(0), D(1)) == 100
    assert B.percent(None, D(1)) is None


def test_check_reports_exceed_by_amount():
    r = B.check([("stage", B.Plan(D(250)), B.Amount(D(180))),
                 ("project", B.Plan(D(400)), B.Amount(D(200)))], credits=90)
    assert r["remaining"]["credits"] == D(70)
    assert r["would_exceed"] is True and r["by"] == {"credits": D(20)} and r["exceeds"] == {"credits": "stage"}
    ok = B.check([("stage", B.Plan(D(250)), B.Amount(D(180)))], credits=70)
    assert ok["would_exceed"] is False and ok["by"] == {}
    none = B.check([], credits=10_000, gpu_hours=5)
    assert none == {"remaining": {"credits": None, "gpu_hours": None}, "would_exceed": False,
                    "by": {}, "exceeds": {}}


def test_warning_picks_highest_level():
    assert B.warning([]) is None
    assert B.warning([("Project", "credits", 80), ("Generation", "credits", 100)]) == \
        {"scope": "Generation", "metric": "credits", "level": 100}
