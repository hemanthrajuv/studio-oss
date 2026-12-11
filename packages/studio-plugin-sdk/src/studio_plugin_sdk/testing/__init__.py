# SPDX-License-Identifier: MIT
"""The conformance kit: run a provider plugin against the Studio provider contract, offline.

    from studio_plugin_sdk.testing import Case, ContractTests

    class TestContract(ContractTests):            # pytest collects one test per contract rule
        provider = MyProvider                     # a class, an instance, or a zero-argument factory
        cases = [Case(request=GenRequest(...), cassette="tests/cassettes/ok.json"),
                 Case(request=..., cassette="tests/cassettes/error.json", expect="failed",
                      error_contains="content policy")]

Or call `check(provider, cases)` and read the Report.
"""
from __future__ import annotations

from typing import Any, ClassVar

from studio_plugin_sdk.testing.kit import RULES, Case, Report, RuleResult, check  # noqa: F401
from studio_plugin_sdk.testing.netblock import NetworkBlocked, no_network  # noqa: F401
from studio_plugin_sdk.testing.recorded import NotRecorded, Recorder, recorded_http  # noqa: F401


class ContractTests:
    """Subclass as `Test...` with `provider` and `cases`; each contract rule becomes one test."""

    provider: ClassVar[Any] = None
    cases: ClassVar[Any] = ()
    _report: ClassVar[Report | None] = None

    @classmethod
    def _make(cls) -> Any:
        p = cls.provider
        if isinstance(p, type) or (callable(p) and not hasattr(p, "generate")):
            return p()
        return p

    @classmethod
    def report(cls) -> Report:
        if cls.__dict__.get("_report") is None:
            cases = cls.cases() if callable(cls.cases) else list(cls.cases)
            cls._report = check(cls._make(), cases)
        return cls._report

    def _assert(self, rule: str) -> None:
        r = self.report().results[rule]
        assert r.ok, f"contract rule {rule!r} failed:\n" + "\n".join(r.details)

    def test_no_network(self):
        self._assert("no network")

    def test_quote_before_paid_work(self):
        self._assert("quote before paid work")

    def test_job_ids(self):
        self._assert("job ids")

    def test_status_transitions(self):
        self._assert("status transitions")

    def test_real_error_messages(self):
        self._assert("real error messages")

    def test_cancellation(self):
        self._assert("cancellation")
