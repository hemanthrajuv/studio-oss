# SPDX-License-Identifier: MIT
"""The provider contract, as checks a plugin must pass.

Rules (each reported by name):

  no network                 every case runs with the network blocked and answers from its cassette
  quote before paid work     estimate() answers for every case; a request that is not free is refused by
                             generate() while ctx.quote_id is None, without any paid call
  job ids                    generate() returns a Handle with a non-empty id, different per run
  status transitions         status() moves forward only (queued -> running -> final), reaches a final
                             state, and a success carries non-empty outputs
  real error messages        a failing case ends failed (or raises ProviderError) with the vendor's words
  cancellation               when the provider supports cancel(), a cancelled run ends `cancelled`

`check(provider, cases)` runs every rule and returns a Report; ContractTests turns it into pytest tests.
"""
from __future__ import annotations

import asyncio
import dataclasses
import pathlib
from typing import Any, Literal

from studio_plugin_sdk.contract import (
    FINAL_STATES, Account, Estimate, GenRequest, Handle, ProviderError, RunContext, Status, supports_cancel)
from studio_plugin_sdk.testing.netblock import no_network
from studio_plugin_sdk.testing.recorded import Recorder, recorded_http

RULES = ("no network", "quote before paid work", "job ids", "status transitions", "real error messages",
         "cancellation")
ORDER = {"queued": 0, "running": 1, "succeeded": 2, "failed": 2, "cancelled": 2}
GENERIC = {"", "error", "failed", "failure", "unknown error", "something went wrong", "internal error"}
MAX_POLLS = 200


@dataclasses.dataclass
class Case:
    """One request to run through the provider, with the recorded HTTP that answers it."""

    request: GenRequest
    cassette: str | pathlib.Path | dict | list | None = None
    account: Account | None = None
    expect: Literal["succeeded", "failed"] = "succeeded"
    error_contains: str = ""         # for a failing case: words of the vendor's error that must come through
    cancel: bool = False             # cancel right after generate()
    name: str = ""


@dataclasses.dataclass
class RuleResult:
    rule: str
    ok: bool
    details: list[str]


@dataclasses.dataclass
class Report:
    results: dict[str, RuleResult]

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results.values())

    def failed(self) -> list[str]:
        return [r.rule for r in self.results.values() if not r.ok]

    def __str__(self) -> str:
        lines = []
        for r in self.results.values():
            lines.append(f"{'PASS' if r.ok else 'FAIL'} {r.rule}")
            lines += [f"     {d}" for d in r.details]
        return "\n".join(lines)


class _Run:
    def __init__(self):
        self.fail: dict[str, list[str]] = {r: [] for r in RULES}

    def bad(self, rule: str, case: Case, msg: str) -> None:
        self.fail[rule].append(f"{case.name or case.request.model_id}: {msg}")


def _account(provider: Any, case: Case) -> Account:
    return case.account or Account(provider_id=getattr(provider, "id", "plugin"), config={}, secret="test-key")


async def _poll(provider: Any, h: Handle, acct: Account) -> list[Status]:
    seen: list[Status] = []
    for _ in range(MAX_POLLS):
        st = await provider.status(h, acct)
        seen.append(st)
        if st.state in FINAL_STATES:
            break
    return seen


async def _case(provider: Any, case: Case, run: _Run, handles: list[str]) -> None:
    acct = _account(provider, case)
    req = case.request

    # quote before paid work: an estimate first, then generate() without a quote must not spend money
    try:
        est = await provider.estimate(req, acct)
    except Exception as e:  # noqa: BLE001
        run.bad("quote before paid work", case, f"estimate() failed: {type(e).__name__}: {e}")
        est = None
    if est is not None and not isinstance(est, Estimate):
        run.bad("quote before paid work", case, f"estimate() returned {type(est).__name__}, not Estimate")
        est = None
    with recorded_http(case.cassette) as rec:
        paid_case = bool(est and est.cost_usd > 0) or any(i.get("paid") for i in rec.interactions)
        if paid_case:
            try:
                await provider.generate(req, acct, RunContext(quote_id=None))
                if est is None or est.cost_usd <= 0:
                    run.bad("quote before paid work", case,
                            "paid work started but estimate() did not quote a cost for it")
                else:
                    run.bad("quote before paid work", case, "generate() ran without an accepted quote")
            except ProviderError:
                pass
            except Exception as e:  # noqa: BLE001
                run.bad("quote before paid work", case,
                        f"generate() without a quote raised {type(e).__name__}, not ProviderError: {e}")
            if rec.paid_calls:
                run.bad("quote before paid work", case,
                        f"made a paid call without a quote: {rec.paid_calls[0].method} {rec.paid_calls[0].url}")

        _unrecorded(rec, case, run)

    # the real run, with an accepted quote
    with recorded_http(case.cassette) as rec:
        await _real_run(provider, case, acct, rec, run, handles)
        _unrecorded(rec, case, run)


def _unrecorded(rec: Recorder, case: Case, run: _Run) -> None:
    for c in rec.unrecorded:
        run.bad("no network", case, f"request not in the cassette (it would go to the network): {c.method} {c.url}")


async def _real_run(provider: Any, case: Case, acct: Account, rec: Recorder, run: _Run, handles: list[str]) -> None:
    req = case.request
    try:
        h = await provider.generate(req, acct, RunContext(quote_id="kit-quote", run_id="kit-run"))
    except ProviderError as e:
        if case.expect == "failed":
            _check_error(str(e), case, run)
        else:
            run.bad("status transitions", case, f"generate() failed: {e}")
        return
    except Exception as e:  # noqa: BLE001
        run.bad("real error messages", case, f"generate() raised {type(e).__name__} instead of ProviderError: {e}")
        return
    if not isinstance(h, Handle) or not str(getattr(h, "id", "")).strip():
        run.bad("job ids", case, f"generate() returned {h!r}: a Handle with a non-empty id is required")
        return
    if h.id in handles:
        run.bad("job ids", case, f"handle id {h.id!r} was already returned for another run")
    handles.append(h.id)

    if case.cancel:
        if not supports_cancel(provider):
            return
        try:
            await provider.cancel(h, acct)
        except Exception as e:  # noqa: BLE001
            run.bad("cancellation", case, f"cancel() raised {type(e).__name__}: {e}")
            return
        seen = await _poll(provider, h, acct)
        if not seen or seen[-1].state != "cancelled":
            run.bad("cancellation", case, f"after cancel() the run ended {seen[-1].state if seen else 'nowhere'}")
        return

    try:
        seen = await _poll(provider, h, acct)
    except ProviderError as e:
        if case.expect == "failed":
            _check_error(str(e), case, run)
        else:
            run.bad("status transitions", case, f"status() failed: {e}")
        return
    states = [s.state for s in seen]
    for a, b in zip(states, states[1:]):
        if ORDER.get(b, -1) < ORDER.get(a, -1):
            run.bad("status transitions", case, f"status went back from {a} to {b}")
            break
    if not states or states[-1] not in FINAL_STATES:
        run.bad("status transitions", case, f"never reached a final state in {MAX_POLLS} polls: {states[-3:]}")
        return
    final = seen[-1]
    if case.expect == "succeeded":
        if final.state != "succeeded":
            run.bad("status transitions", case, f"ended {final.state}: {final.error}")
        elif not final.outputs or any(not o.data for o in final.outputs):
            run.bad("status transitions", case, "succeeded without outputs")
    else:
        if final.state != "failed":
            run.bad("real error messages", case, f"expected a failure, the run ended {final.state}")
        else:
            _check_error(final.error or "", case, run)


def _check_error(text: str, case: Case, run: _Run) -> None:
    if text.strip().lower().rstrip(".") in GENERIC:
        run.bad("real error messages", case, f"error {text!r} does not say what went wrong")
    elif case.error_contains and case.error_contains.lower() not in text.lower():
        run.bad("real error messages", case,
                f"error {text!r} does not carry the vendor's words {case.error_contains!r}")


def check(provider: Any, cases: list[Case]) -> Report:
    """Run every rule over the cases, with the network blocked."""
    run = _Run()
    handles: list[str] = []
    with no_network() as attempts:
        for case in cases:
            try:
                asyncio.run(_case(provider, case, run, handles))
            except Exception as e:  # noqa: BLE001 - a crash is a finding, not a kit error
                run.bad("status transitions", case, f"crashed: {type(e).__name__}: {e}")
    for a in attempts:
        run.fail["no network"].append(f"tried to reach the network: {a}")
    if not any(c.cancel for c in cases) and supports_cancel(provider):
        run.fail["cancellation"].append("the provider supports cancel() but no case has cancel=True")
    if not any(c.expect == "failed" for c in cases):
        run.fail["real error messages"].append("no failing case: add one with expect='failed' and its cassette")
    return Report({r: RuleResult(r, not run.fail[r], run.fail[r]) for r in RULES})

