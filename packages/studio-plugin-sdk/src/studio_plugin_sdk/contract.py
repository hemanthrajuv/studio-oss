# SPDX-License-Identifier: MIT
"""The provider contract: what every image, video or audio vendor implements to plug into Studio.

A provider is a plain object with an `id`, a list of the models it offers, and four async methods:

    estimate(req, acct)       -> Estimate   price and/or GPU time for the request, before anything runs
    generate(req, acct, ctx)  -> Handle     start the work; return a handle that status() understands
    status(handle, acct)      -> Status     state, progress, outputs, error, measured cost and time
    cancel(handle, acct)      -> None       optional; tell the vendor to stop
    test(acct)                -> TestResult does the configured account work?

The worker calls generate() once and then status() every second or two until the state is final.
Operations are open strings (`image.generate`, `image.edit`, `video.i2v`, `audio.music`, ...), so later
changes add operations without changing this contract. See docs/plugins/provider-guide.md for a worked
example.

These are the definitions the Studio app itself uses (it imports them from this package), so a plugin built
against this SDK and the app always agree. MIT-licensed so a plugin can carry any licence its author picks.

Paid work: the worker passes `ctx.quote_id` once the person accepted a quote for the run. A provider whose
estimate for the request is not free must not start paid work when `ctx.quote_id` is None; it raises
ProviderError instead (the conformance kit's "quote before paid work" rule).
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

Kind = Literal["image", "video", "audio"]
State = Literal["queued", "running", "succeeded", "failed", "cancelled"]
FINAL_STATES: frozenset[str] = frozenset({"succeeded", "failed", "cancelled"})


class ModelSpec(BaseModel):
    """One model a provider offers. `model_id` is global: `<provider>:<name>`."""

    model_id: str
    label: str
    kind: Kind
    operations: list[str]
    max_refs: int = 0
    supports_seed: bool = True
    supports_cancel: bool = False
    price_basis: str = "free"  # e.g. "free", "local GPU time", "$0.04 per image"
    notes: str = ""
    # video models that can fix part of a clip (takes-and-edits, region edit):
    # {"mask": bool, "time_range": bool, "max_range_s": float | None}; None when the model cannot
    region_edit: dict[str, Any] | None = None


class Reference(BaseModel):
    """A reference picture (or clip) sent with a request. `url` is a signed URL the provider may
    fetch; providers that upload files themselves (ComfyUI) call `load()` for the bytes."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    role: str = "style"
    media_id: str | None = None  # project media the bytes come from (the worker wires the loader)
    url: str | None = None
    sha256: str | None = None
    content_type: str = "image/png"
    loader: Callable[[], bytes] | None = Field(default=None, exclude=True, repr=False)

    def load(self) -> bytes:
        if self.loader is None:
            raise ValueError(f"reference {self.name!r} has no byte loader")
        return self.loader()


class GenRequest(BaseModel):
    """The work to do. Stored verbatim (minus loaders) on quotes and runs, so it never holds secrets."""

    model_id: str
    operation: str
    prompt: str = ""
    negative: str = ""
    references: list[Reference] = []
    seed: int | None = None
    width: int | None = None
    height: int | None = None
    seconds: float | None = None
    fps: int | None = None
    count: int = 1
    mask: Reference | None = None
    params: dict[str, Any] = {}

    @property
    def model_name(self) -> str:
        return self.model_id.split(":", 1)[1] if ":" in self.model_id else self.model_id


class Account(BaseModel):
    """A company's configured account with a provider. `secret` is decrypted only inside the worker or
    the test endpoint and is never serialised."""

    provider_id: str
    company_id: str | None = None
    config: dict[str, Any] = {}
    secret: str | None = Field(default=None, exclude=True, repr=False)


class Estimate(BaseModel):
    cost_usd: float = 0.0
    gpu_seconds: float = 0.0
    basis: str = ""  # how it was worked out, shown on the quote ("10 runs averaged", "list price")
    price_source: str = ""  # where the price came from (URL or "provider API")
    fetched_at: dt.datetime = Field(default_factory=lambda: dt.datetime.now(dt.UTC))


class Handle(BaseModel):
    """What generate() returns; stored on the run so status/cancel can find the work again."""

    id: str
    data: dict[str, Any] = {}


class Output(BaseModel):
    kind: Kind
    content_type: str
    filename: str
    data: bytes = Field(repr=False)
    meta: dict[str, Any] = {}


class Status(BaseModel):
    state: State
    progress: float | None = None  # 0..1 when known
    message: str | None = None
    outputs: list[Output] = []
    error: str | None = None  # the provider's own words, kept verbatim
    cost_usd: float | None = None
    gpu_seconds: float | None = None
    wall_s: float | None = None
    peak_vram_mb: float | None = None
    charged: bool = False

    @property
    def final(self) -> bool:
        return self.state in FINAL_STATES


class TestResult(BaseModel):
    __test__ = False  # not a pytest class
    ok: bool
    message: str


class RunContext(BaseModel):
    """What the worker hands generate(): who the run is for and a way to report progress."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    run_id: str | None = None
    job_id: str | None = None
    quote_id: str | None = None  # the accepted quote this run belongs to; None: no paid work may start
    company_id: str | None = None
    project_id: str | None = None
    progress: Callable[[str, float | None], None] = Field(default=lambda message, fraction=None: None,
                                                         exclude=True)
    cancelled: Callable[[], bool] = Field(default=lambda: False, exclude=True)


class ProviderError(Exception):
    """A provider failure whose message is the vendor's own text. `charged` says money was spent."""

    def __init__(self, message: str, *, charged: bool = False):
        super().__init__(message)
        self.charged = charged


@runtime_checkable
class Provider(Protocol):
    id: str
    label: str
    requires_account: bool  # True when nothing runs until an account (key or URL) is saved

    def models(self) -> list[ModelSpec]: ...

    async def estimate(self, req: GenRequest, acct: Account) -> Estimate: ...

    async def generate(self, req: GenRequest, acct: Account, ctx: RunContext) -> Handle: ...

    async def status(self, h: Handle, acct: Account) -> Status: ...

    async def test(self, acct: Account) -> TestResult: ...


def supports_cancel(p: Any) -> bool:
    return callable(getattr(p, "cancel", None))


CancelFn = Callable[[Handle, Account], Awaitable[None]]


# Names used in the SDK guide; the same classes under the app's names.
GenerationRequest = GenRequest
Quote = Estimate
JobStatus = Status
