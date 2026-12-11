# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local ComfyUI provider: stored workflow templates run on a ComfyUI server (the dev box GPU).

The workspace's account holds `{"base_url": "http://127.0.0.1:8188"}` (no secret). Each template is a
model, `comfyui:<template>`: built-ins from workflows/*.json and the company's own from comfy_workflows.

A run: upload references -> queue the bound graph -> follow the WebSocket for progress while polling
/system_stats every second for the observed peak GPU memory -> read /history -> download outputs.
generate() starts that watch as tasks on the running event loop and status() reports from it, so the
worker drives a run inside one event loop (studio.generation.runner). If the watch is gone (a restarted
worker), status() falls back to /history and /queue.

Estimate: free; GPU seconds = mean of the template's last 10 measured runs (its default until then) × count.
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import logging
import random
import time
import uuid
from collections.abc import Callable

from studio.generation.providers.comfyui import templates
from studio.generation.providers.comfyui.client import ComfyClient, peak_used_mb
from studio.generation.providers.contract import (
    Account, Estimate, GenRequest, Handle, ModelSpec, Output, ProviderError, RunContext, Status, TestResult)

log = logging.getLogger("studio.providers.comfyui")
STATS_EVERY = 1.0
ROLLING_RUNS = 10
EXTENSION_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp",
                   "gif": "image/gif", "mp4": "video/mp4", "webm": "video/webm", "mov": "video/quicktime",
                   "mp3": "audio/mpeg", "wav": "audio/wav", "flac": "audio/flac", "ogg": "audio/ogg",
                   "opus": "audio/ogg"}


@dataclasses.dataclass
class _Watch:
    prompt_id: str
    client_id: str
    base_url: str
    started: float
    exec_started: float | None = None
    exec_finished: float | None = None
    progress: float | None = None
    message: str | None = None
    done: bool = False
    error: str | None = None
    interrupted: bool = False
    peak_mb: float | None = None
    tasks: list[asyncio.Task] = dataclasses.field(default_factory=list)


def _spec(t: templates.Template) -> ModelSpec:
    return ModelSpec(model_id=t.model_id, label=t.label or t.name, kind=t.kind, operations=[t.operation],
                     max_refs=t.max_refs, supports_seed=bool(t.bindings.seed), supports_cancel=True,
                     price_basis="local GPU time",
                     notes=f"ComfyUI template {t.name} v{t.version} ({t.origin}); about "
                           f"{t.default_gpu_seconds:.0f} s of GPU per item until measured.")


def _db_template(company_id: str | None, name: str) -> templates.Template | None:
    if not company_id:
        return None
    from sqlalchemy import select

    from studio.db import tenant_session
    from studio.generation.models import ComfyWorkflow
    with tenant_session(company_id) as db:
        row = db.scalar(select(ComfyWorkflow).where(ComfyWorkflow.company_id == uuid.UUID(company_id),
                                                    ComfyWorkflow.name == name))
        return templates.from_row(row) if row else None


def _db_recent_gpu_seconds(company_id: str | None, model_id: str) -> list[float]:
    """GPU seconds of the template's last measured runs in this company (newest first)."""
    if not company_id:
        return []
    from sqlalchemy import select

    from studio.db import tenant_session
    from studio.generation.models import GenerationRun
    with tenant_session(company_id) as db:
        rows = db.scalars(select(GenerationRun.gpu_seconds).where(
            GenerationRun.model_id == model_id, GenerationRun.state == "succeeded",
            GenerationRun.gpu_seconds.is_not(None)).order_by(GenerationRun.finished_at.desc()).limit(ROLLING_RUNS))
        return [float(x) for x in rows]


class ComfyUIProvider:
    id = "comfyui"
    label = "ComfyUI (local GPU)"
    requires_account = True

    def __init__(self, *, template_loader: Callable[[str | None, str], templates.Template | None] | None = None,
                 recent_gpu_seconds: Callable[[str | None, str], list[float]] | None = None,
                 transport=None, stats_every: float = STATS_EVERY):
        self._load_company_template = template_loader or _db_template
        self._recent = recent_gpu_seconds or _db_recent_gpu_seconds
        self._transport = transport  # tests pass an httpx mock transport
        self._stats_every = stats_every
        self._watches: dict[str, _Watch] = {}

    # --- catalogue -------------------------------------------------------------------------------------
    def models(self) -> list[ModelSpec]:
        return [_spec(t) for t in templates.builtins().values()]

    def company_models(self, db, company_id) -> list[ModelSpec]:
        from sqlalchemy import select

        from studio.generation.models import ComfyWorkflow
        rows = db.scalars(select(ComfyWorkflow).where(ComfyWorkflow.company_id == company_id)
                          .order_by(ComfyWorkflow.name))
        return [_spec(templates.from_row(r)) for r in rows]

    def template(self, company_id: str | None, model_id: str) -> templates.Template:
        name = model_id.split(":", 1)[-1]
        t = templates.builtins().get(name) or self._load_company_template(company_id, name)
        if t is None:
            raise ProviderError(f"No ComfyUI template named {name!r}.")
        return t

    def validate_config(self, config: dict) -> dict:
        """Called when an account is saved: the base URL must pass the outbound address check."""
        from studio.generation.providers import netguard
        url = str((config or {}).get("base_url") or "")
        vetted = netguard.vet(url)  # raises UnsafeURL with a message for the person who typed it
        return {**config, "base_url": vetted.url}

    def _client(self, acct: Account) -> ComfyClient:
        return ComfyClient(str(acct.config.get("base_url") or ""), transport=self._transport)

    # --- contract --------------------------------------------------------------------------------------
    async def estimate(self, req: GenRequest, acct: Account) -> Estimate:
        t = self.template(acct.company_id, req.model_id)
        recent = await asyncio.to_thread(self._recent, acct.company_id, req.model_id)
        if recent:
            per = sum(recent) / len(recent)
            basis = f"local GPU, average of the last {len(recent)} run(s): {per:.0f} s each"
        else:
            per = t.default_gpu_seconds
            basis = f"local GPU, template estimate {per:.0f} s each (no runs measured yet)"
        return Estimate(cost_usd=0.0, gpu_seconds=round(per * req.count, 3), basis=basis,
                        price_source="measured runs" if recent else "template default")

    async def generate(self, req: GenRequest, acct: Account, ctx: RunContext) -> Handle:
        t = self.template(acct.company_id, req.model_id)
        if req.count != 1:
            raise ProviderError("ComfyUI runs one item per job; queue one job per picture.")
        seed = req.seed if req.seed is not None else random.SystemRandom().randrange(0, 2**32)
        client = self._client(acct)
        try:
            names = []
            for i, ref in enumerate(req.references):
                data = ref.load()
                digest = ref.sha256 or hashlib.sha256(data).hexdigest()
                ext = (ref.content_type.split("/")[-1] or "png").replace("jpeg", "jpg")
                names.append(await client.upload_image(f"studio_{digest[:16]}_{i}.{ext}", data, ref.content_type))
                ctx.progress(f"Uploaded reference {i + 1} of {len(req.references)}", None)
            mask_name = None
            if req.mask is not None:
                data = req.mask.load()
                mask_name = await client.upload_image(f"studio_mask_{hashlib.sha256(data).hexdigest()[:16]}.png",
                                                      data, req.mask.content_type)
            try:
                graph = templates.apply(t, req, seed=seed, ref_names=names, mask_name=mask_name)
            except templates.TemplateError as e:
                raise ProviderError(str(e)) from e
            client_id = uuid.uuid4().hex
            prompt_id = await client.queue_prompt(graph, client_id)
        except BaseException:
            await client.aclose()
            raise
        w = _Watch(prompt_id=prompt_id, client_id=client_id, base_url=client.base_url, started=time.monotonic())
        self._watches[prompt_id] = w
        w.tasks = [asyncio.create_task(self._follow(client, w, ctx)),
                   asyncio.create_task(self._poll_stats(client, w))]
        ctx.progress("Queued on ComfyUI", 0.0)
        return Handle(id=prompt_id, data={"client_id": client_id, "seed": seed, "template": t.name,
                                          "template_version": t.version, "origin": t.origin,
                                          "output_node": t.bindings.output.node, "kind": t.kind})

    async def _follow(self, client: ComfyClient, w: _Watch, ctx: RunContext) -> None:
        def on(msg: dict) -> bool:
            kind, data = msg.get("type"), msg.get("data") or {}
            if data.get("prompt_id") not in (None, w.prompt_id):
                return False
            if kind == "execution_start":
                w.exec_started = time.monotonic()
                ctx.progress("Running", 0.0)
            elif kind == "progress":
                value, top = data.get("value") or 0, data.get("max") or 0
                if top:
                    w.progress = value / top
                    w.message = f"step {value} of {top}"
                    ctx.progress(w.message, w.progress)
            elif kind == "executing" and data.get("node") is None and data.get("prompt_id") == w.prompt_id:
                w.done = True
            elif kind == "execution_success":
                w.done = True
            elif kind == "execution_error":
                msg_text = str(data.get("exception_message") or "").strip()[:1000]
                node = data.get("node_type") or data.get("node_id")
                w.error = msg_text + (f" (in {node})" if node else "")
                w.done = True
            elif kind == "execution_interrupted":
                w.interrupted = w.done = True
            if w.done and w.exec_finished is None:
                w.exec_finished = time.monotonic()
            return w.done

        try:
            await client.follow(w.client_id, on)
        except ProviderError as e:
            log.warning("ComfyUI WebSocket for %s ended: %s (falling back to /history)", w.prompt_id, e)
        except asyncio.CancelledError:
            raise

    async def _poll_stats(self, client: ComfyClient, w: _Watch) -> None:
        while not w.done:
            try:
                mb = peak_used_mb(await client.system_stats())
                if mb is not None:
                    w.peak_mb = max(w.peak_mb or 0.0, mb)
            except ProviderError as e:
                log.debug("system_stats failed: %s", e)
            await asyncio.sleep(self._stats_every)

    async def _finish(self, w: _Watch) -> None:
        for task in w.tasks:
            task.cancel()
        await asyncio.gather(*w.tasks, return_exceptions=True)
        self._watches.pop(w.prompt_id, None)

    async def status(self, h: Handle, acct: Account) -> Status:
        w = self._watches.get(h.id)
        client = self._client(acct)
        try:
            if w is not None and not w.done:
                return Status(state="running" if w.exec_started else "queued", progress=w.progress,
                              message=w.message, peak_vram_mb=w.peak_mb,
                              wall_s=round(time.monotonic() - w.started, 3))
            hist = await client.history(h.id)
            if hist is None:
                if w is not None and w.error:
                    return await self._failed(w, w.error)
                if w is not None and w.interrupted:
                    await self._finish(w)
                    return Status(state="cancelled", message="Cancelled")
                q = await client.queue_state()
                running = any(item[1] == h.id for item in q.get("queue_running", []))
                pending = any(item[1] == h.id for item in q.get("queue_pending", []))
                if running or pending:
                    return Status(state="running" if running else "queued")
                if w is None:
                    return Status(state="failed", error=f"ComfyUI has no record of prompt {h.id} "
                                                        "(the server restarted?)")
                return Status(state="running")  # the history is not written yet
            st = hist.get("status") or {}
            if st.get("status_str") == "error" or (w is not None and w.error):
                error = w.error if w is not None and w.error else _history_error(st)
                return await self._failed(w, error)
            if (w is not None and w.interrupted) or _history_interrupted(st):
                if w is not None:
                    await self._finish(w)
                return Status(state="cancelled", message="Cancelled")
            outputs = await self._download(client, hist, h)
            wall = round(time.monotonic() - w.started, 3) if w is not None else None
            gpu = None
            if w is not None and w.exec_started is not None:
                gpu = round((w.exec_finished or time.monotonic()) - w.exec_started, 3)
            elif wall is not None:
                gpu = wall
            peak = w.peak_mb if w is not None else None
            if w is not None:
                await self._finish(w)
            return Status(state="succeeded", progress=1.0, outputs=outputs, cost_usd=0.0, gpu_seconds=gpu,
                          wall_s=wall, peak_vram_mb=round(peak, 1) if peak is not None else None, charged=False)
        finally:
            await client.aclose()

    async def _failed(self, w: _Watch | None, error: str) -> Status:
        wall = gpu = peak = None
        if w is not None:
            wall = round(time.monotonic() - w.started, 3)
            if w.exec_started is not None:
                gpu = round((w.exec_finished or time.monotonic()) - w.exec_started, 3)
            peak = w.peak_mb
            await self._finish(w)
        return Status(state="failed", error=error, wall_s=wall, gpu_seconds=gpu, peak_vram_mb=peak, charged=False)

    async def _download(self, client: ComfyClient, hist: dict, h: Handle) -> list[Output]:
        name = h.data.get("template") or ""
        node, kind = h.data.get("output_node"), h.data.get("kind")
        outs = hist.get("outputs") or {}
        nodes = [node] if node and node in outs else list(outs)
        files: list[dict] = []
        for nid in nodes:
            for key in ("images", "gifs", "videos", "audio", "video"):
                files += [f for f in outs.get(nid, {}).get(key, []) if isinstance(f, dict) and f.get("filename")]
        files = [f for f in files if f.get("type", "output") == "output"] or files
        if not files:
            raise ProviderError(f"ComfyUI finished prompt {h.id} but produced no output files.")
        result = []
        for f in files:
            data = await client.view(f["filename"], f.get("subfolder", ""), f.get("type", "output"))
            ext = f["filename"].rsplit(".", 1)[-1].lower()
            ctype = EXTENSION_TYPES.get(ext, "application/octet-stream")
            out_kind = kind or ctype.split("/")[0]
            result.append(Output(kind=out_kind if out_kind in ("image", "video", "audio") else "image",
                                 content_type=ctype, filename=f["filename"], data=data,
                                 meta={"seed": h.data.get("seed"), "template": name,
                                       "template_version": h.data.get("template_version")}))
        return result

    async def cancel(self, h: Handle, acct: Account) -> None:
        async with self._client(acct) as client:
            q = await client.queue_state()
            if any(item[1] == h.id for item in q.get("queue_pending", [])):
                await client.delete_queued([h.id])
            elif any(item[1] == h.id for item in q.get("queue_running", [])):
                await client.interrupt()
        w = self._watches.get(h.id)
        if w is not None:
            w.interrupted = w.done = True
            await self._finish(w)

    async def test(self, acct: Account) -> TestResult:
        try:
            async with self._client(acct) as client:
                stats = await client.system_stats()
        except ProviderError as e:
            return TestResult(ok=False, message=str(e))
        system = stats.get("system", {})
        gpus = ", ".join(f"{d.get('name', '?')} ({(d.get('vram_total') or 0) / 2**30:.0f} GB)"
                         for d in stats.get("devices", []) if d.get("type") != "cpu")
        version = system.get("comfyui_version") or "unknown version"
        return TestResult(ok=True, message=f"connected: ComfyUI {version}" + (f", {gpus}" if gpus else ""))


def _history_error(status: dict) -> str:
    for kind, data in status.get("messages") or []:
        if kind == "execution_error":
            node = data.get("node_type") or data.get("node_id")
            return str(data.get("exception_message") or "").strip()[:1000] + (f" (in {node})" if node else "")
    return "ComfyUI reported an error without a message."


def _history_interrupted(status: dict) -> bool:
    return any(kind == "execution_interrupted" for kind, _ in status.get("messages") or [])

