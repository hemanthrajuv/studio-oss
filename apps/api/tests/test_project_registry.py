# SPDX-License-Identifier: AGPL-3.0-or-later
"""3.1 (registry half): gate requirement, snapshot, current versions and next steps registries."""
import pytest

from studio.projects import registry


class FakeProject:
    id = "p1"


def test_each_registry_with_a_fake_stage():
    state = {"approved": 2, "draft": True}
    before = list(registry._REQUIREMENTS.get("premise", []))
    with registry.isolated("premise", "script"):
        @registry.gate_requirement("premise")
        def needs_approval(db, project):
            return [] if state["approved"] else ["The premise needs an approved version."]

        registry.gate_requirement("premise", lambda db, p: ["Draft open"] if state["draft"] else [])
        registry.gate_snapshot("premise", lambda db, p: {"premise:1": state["approved"]})
        registry.current_versions("premise", lambda db, p: {"premise:1": state["approved"]})
        registry.next_steps("premise", lambda db, p, who: [registry.Step("Approve the premise", "/p/p1/premise")])

        p = FakeProject()
        assert registry.unmet(None, p, "premise") == ["Draft open"]
        state["approved"] = 0
        assert registry.unmet(None, p, "premise") == ["The premise needs an approved version.", "Draft open"]
        state["approved"] = 2
        snap = registry.snapshot(None, p, "premise")
        assert snap == {"premise:1": 2}
        assert registry.changed(snap, registry.current(None, p, "premise")) == []
        state["approved"] = 3
        assert registry.changed(snap, registry.current(None, p, "premise")) == ["premise:1"]
        assert registry.steps(None, p, "premise", None) == [registry.Step("Approve the premise", "/p/p1/premise")]
        assert registry.has_versions("premise")
        # kinds with nothing registered answer empty
        assert registry.unmet(None, p, "script") == [] and registry.snapshot(None, p, "script") == {}
    # isolated() restores the registries (features' real premise functions included)
    assert registry._REQUIREMENTS.get("premise", []) == before


def test_current_falls_back_to_snapshot():
    with registry.isolated():
        registry.gate_snapshot("music", lambda db, p: {"track:1": "v1"})
        assert registry.current(None, FakeProject(), "music") == {"track:1": "v1"}


def test_unknown_kind_refused():
    with pytest.raises(ValueError):
        registry.gate_requirement("colour-grade", lambda db, p: [])


def test_replaced_requirements_ignore_later_registrations():
    """The e2e fakes replace a kind's requirements; registrations imported afterwards do not come back."""
    with registry.isolated("premise"):
        registry.replace_requirements("premise", [lambda db, p: ["fake"]])

        @registry.gate_requirement("premise")
        def real(db, p):
            return ["real"]

        assert registry.unmet(None, FakeProject(), "premise") == ["fake"]
        assert real(None, None) == ["real"]  # the decorator still returns the function
    with registry.isolated("premise"):
        registry.gate_requirement("premise", lambda db, p: ["after isolation"])
        assert registry.unmet(None, FakeProject(), "premise") == ["after isolation"]


def test_isolated_can_start_a_kind_empty():
    with registry.isolated("premise"):
        registry.gate_requirement("premise", lambda db, p: ["real"])
        registry.current_versions("premise", lambda db, p: {"a": 1})
        with registry.isolated("premise"):
            assert registry.unmet(None, FakeProject(), "premise") == []
            assert not registry.has_versions("premise")
        assert registry.unmet(None, FakeProject(), "premise") == ["real"]
