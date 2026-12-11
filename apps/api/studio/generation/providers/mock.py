# SPDX-License-Identifier: AGPL-3.0-or-later
"""The mock provider: deterministic pictures, a short clip and a tone, with no network and no GPU.

Used by tests and demos (listed only when STUDIO_ENV is dev or test, or STUDIO_ENABLE_MOCK=1).
The same prompt, seed and references always give byte-identical output.

Request params it understands (all optional):
    mock_price_usd  a price per item, so quotes and budgets can be tested (default 0)
    mock_fail       fail with this text instead of producing output
    mock_charged    with mock_fail: the failure still cost money (default false)
    mock_steps      polls before the work finishes (default 0: done on the first status call)
"""
from __future__ import annotations

import hashlib
import io
import pathlib
import threading
import uuid

from studio.generation.providers.contract import (
    Account, Estimate, GenRequest, Handle, ModelSpec, Output, RunContext, Status, TestResult)

FIXTURES = pathlib.Path(__file__).with_name("fixtures")
GPU_SECONDS_PER_ITEM = 2.0


def _digest(req: GenRequest) -> bytes:
    refs = "|".join(f"{r.name}:{r.sha256 or ''}:{r.role}" for r in req.references)
    key = f"{req.model_id}\n{req.operation}\n{req.prompt}\n{req.seed}\n{req.width}x{req.height}\n{refs}"
    return hashlib.sha256(key.encode()).digest()


def render_png(req: GenRequest, index: int = 0) -> bytes:
    """A PNG whose colours come from the request's hash, with the prompt written on it."""
    from PIL import Image, ImageDraw

    d = hashlib.sha256(_digest(req) + index.to_bytes(4, "big")).digest()
    w = max(16, min(int(req.width or 512), 2048))
    h = max(16, min(int(req.height or 512), 2048))
    img = Image.new("RGB", (w, h), (d[0], d[1], d[2]))
    draw = ImageDraw.Draw(img)
    for i in range(4):  # a few blocks so different seeds look different, not just tinted
        x, y = d[3 + i] * w // 256, d[7 + i] * h // 256
        draw.rectangle([x, y, x + w // 4, y + h // 4], fill=(d[11 + i], d[15 + i], d[19 + i]))
    text = f"mock seed={req.seed}\n{req.prompt[:200]}"
    lines, line = [], ""
    for word in text.replace("\n", " \n ").split(" "):
        if word == "\n" or len(line) + len(word) > max(10, w // 7):
            lines.append(line)
            line = "" if word == "\n" else word
        else:
            line = f"{line} {word}".strip()
    lines.append(line)
    draw.multiline_text((8, 8), "\n".join(lines[: h // 12]), fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


class MockProvider:
    id = "mock"
    label = "Mock (tests and demos)"
    requires_account = False

    def __init__(self):
        self._runs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def models(self) -> list[ModelSpec]:
        common = dict(supports_seed=True, supports_cancel=True, price_basis="free (test price optional)",
                      notes="Deterministic test output; no network or GPU.")
        return [
            ModelSpec(model_id="mock:image", label="Mock image", kind="image",
                      operations=["image.generate", "image.edit"], max_refs=4, **common),
            ModelSpec(model_id="mock:video", label="Mock video", kind="video",
                      operations=["video.i2v", "video.t2v"], max_refs=2, **common),
            ModelSpec(model_id="mock:video-region", label="Mock video region edit", kind="video",
                      operations=["video.region_edit"], max_refs=2,
                      region_edit={"mask": True, "time_range": True, "max_range_s": 5.0}, **common),
            ModelSpec(model_id="mock:video-upscale", label="Mock video upscale", kind="video",
                      operations=["video.upscale"], max_refs=1, **common),
            ModelSpec(model_id="mock:audio", label="Mock audio", kind="audio",
                      operations=["audio.music", "audio.voice", "audio.voice_design", "audio.voice_clone"],
                      max_refs=1, **common),
        ]

    async def estimate(self, req: GenRequest, acct: Account) -> Estimate:
        price = float(req.params.get("mock_price_usd") or 0)
        return Estimate(cost_usd=round(price * req.count, 6), gpu_seconds=GPU_SECONDS_PER_ITEM * req.count,
                        basis=f"{req.count} × {'$%.2f' % price if price else 'free'} (mock)",
                        price_source="mock provider")

    def _outputs(self, req: GenRequest) -> list[Output]:
        kind = req.model_id.split(":", 1)[-1].split("-", 1)[0]  # mock:video-region makes video
        meta = {"seed": req.seed, "mock": True}
        outs = []
        for i in range(req.count):
            if kind == "video":
                outs.append(Output(kind="video", content_type="video/mp4", filename=f"mock_{i}.mp4",
                                   data=(FIXTURES / "mock_video.mp4").read_bytes(), meta=meta))
            elif kind == "audio":
                outs.append(Output(kind="audio", content_type="audio/wav", filename=f"mock_{i}.wav",
                                   data=(FIXTURES / "mock_audio.wav").read_bytes(), meta=meta))
            else:
                outs.append(Output(kind="image", content_type="image/png", filename=f"mock_{i}.png",
                                   data=render_png(req, i), meta=meta))
        return outs

    async def generate(self, req: GenRequest, acct: Account, ctx: RunContext) -> Handle:
        hid = uuid.uuid4().hex
        with self._lock:
            self._runs[hid] = {"req": req, "polls": 0, "cancelled": False}
        ctx.progress("Mock run started", 0.0)
        return Handle(id=hid, data={"model_id": req.model_id})

    async def status(self, h: Handle, acct: Account) -> Status:
        with self._lock:
            run = self._runs.get(h.id)
            if run is None:
                return Status(state="failed", error=f"mock run {h.id} is unknown (the worker restarted?)")
            run["polls"] += 1
            polls, cancelled = run["polls"], run["cancelled"]
        req: GenRequest = run["req"]
        steps = int(req.params.get("mock_steps") or 0)
        if cancelled:
            return Status(state="cancelled", message="Cancelled", wall_s=0.0)
        if polls <= steps:
            return Status(state="running", progress=polls / (steps + 1), message=f"step {polls} of {steps + 1}")
        price = float(req.params.get("mock_price_usd") or 0) * req.count
        gpu = GPU_SECONDS_PER_ITEM * req.count
        if req.params.get("mock_fail"):
            charged = bool(req.params.get("mock_charged"))
            return Status(state="failed", error=str(req.params["mock_fail"]), charged=charged,
                          cost_usd=price if charged else 0.0, gpu_seconds=gpu, wall_s=0.01)
        return Status(state="succeeded", progress=1.0, outputs=self._outputs(req), cost_usd=price,
                      gpu_seconds=gpu, wall_s=0.01, peak_vram_mb=0.0, charged=price > 0)

    async def cancel(self, h: Handle, acct: Account) -> None:
        with self._lock:
            if h.id in self._runs:
                self._runs[h.id]["cancelled"] = True

    async def test(self, acct: Account) -> TestResult:
        return TestResult(ok=True, message="connected (mock provider)")
