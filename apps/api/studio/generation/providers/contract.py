# SPDX-License-Identifier: AGPL-3.0-or-later
"""The provider contract. The definitions live in the MIT-licensed plugin SDK (packages/studio-plugin-sdk)
so plugins and the app share one source; this module re-exports them under the app's import path.

    estimate(req, acct)       -> Estimate   price and/or GPU time for the request, before anything runs
    generate(req, acct, ctx)  -> Handle     start the work; return a handle that status() understands
    status(handle, acct)      -> Status     state, progress, outputs, error, measured cost and time
    cancel(handle, acct)      -> None       optional; tell the vendor to stop
    test(acct)                -> TestResult does the configured account work?

See docs/plugins/provider-guide.md and docs/providers.md.
"""
from studio_plugin_sdk.contract import (  # noqa: F401
    FINAL_STATES, Account, CancelFn, Estimate, GenerationRequest, GenRequest, Handle, JobStatus, Kind, ModelSpec,
    Output, Provider, ProviderError, Quote, Reference, RunContext, State, Status, TestResult, supports_cancel)
