# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core 4.1 and 4.2: ComfyUI templates and bindings, and the client against a recorded fixture
server (HTTP via respx, the WebSocket via a local fake server). No real ComfyUI or GPU."""
import asyncio
import json
import pathlib

import pytest
import respx
import websockets

from studio.generation.providers import netguard
from studio.generation.providers.comfyui import ComfyUIProvider, templates
from studio.generation.providers.contract import Account, GenRequest, ProviderError, Reference, RunContext

FIX = pathlib.Path(__file__).parent / "fixtures" / "comfyui"
PROMPT_ID = "5c0f6a1e-rec0-4b7e-9d3a-0c1f2e3d4a5b"
PNG = b"\x89PNG\r\n\x1a\n" + b"recorded-output"


def fixture(name):
    return json.loads((FIX / name).read_text())


# --- 4.1 templates and bindings ---------------------------------------------------------------------

def test_builtins_cover_image_edit_video_audio():
    b = templates.builtins()
    assert {t.operation for t in b.values()} >= {"image.generate", "image.edit", "video.i2v", "audio.music"}
    assert {m.model_id for m in ComfyUIProvider().models()} == {f"comfyui:{n}" for n in b}


def test_bindings_write_prompt_seed_size_and_references():
    t = templates.builtins()["qwen-image-edit"]
    req = GenRequest(model_id="comfyui:qwen-image-edit", operation="image.edit", prompt="she turns to the window",
                     negative="blurry", width=1024, height=576)
    g = templates.apply(t, req, seed=1234, ref_names=["studio_aa_0.png", "studio_bb_1.png"])
    assert g["111"]["inputs"]["prompt"] == "she turns to the window"
    assert g["110"]["inputs"]["prompt"] == "blurry"
    assert g["3"]["inputs"]["seed"] == 1234
    assert g["78"]["inputs"]["image"] == "studio_aa_0.png" and g["106"]["inputs"]["image"] == "studio_bb_1.png"
    assert g["108"]["inputs"]["image"] == "studio_aa_0.png"  # optional slot reuses the first reference
    assert t.graph["78"]["inputs"]["image"] == "placeholder.png"  # the template itself is untouched

    img = templates.apply(templates.builtins()["qwen-image"],
                          GenRequest(model_id="comfyui:qwen-image", operation="image.generate", prompt="p",
                                     width=1024, height=576, params={"steps": 8}), seed=9, ref_names=[])
    assert (img["58"]["inputs"]["width"], img["58"]["inputs"]["height"]) == (1024, 576)
    assert img["3"]["inputs"]["steps"] == 8 and img["6"]["inputs"]["text"] == "p"


def test_video_length_in_frames_and_fps():
    t = templates.builtins()["wan-i2v"]
    g = templates.apply(t, GenRequest(model_id="comfyui:wan-i2v", operation="video.i2v", prompt="p", seconds=5,
                                      fps=16), seed=1, ref_names=["start.png"])
    assert g["55"]["inputs"]["length"] == 81  # 5 s × 16 fps = 80 → 4n+1
    assert g["57"]["inputs"]["fps"] == 16 and g["56"]["inputs"]["image"] == "start.png"


def test_reference_counts_enforced():
    t = templates.builtins()["wan-i2v"]
    req = GenRequest(model_id="comfyui:wan-i2v", operation="video.i2v")
    with pytest.raises(templates.TemplateError, match="needs 1"):
        templates.apply(t, req, seed=1, ref_names=[])
    with pytest.raises(templates.TemplateError, match="at most 1"):
        templates.apply(t, req, seed=1, ref_names=["a.png", "b.png"])


def test_template_validation_names_the_bad_binding():
    t = templates.builtins()["qwen-image"].model_copy(deep=True)
    t.bindings.seed = [templates.Target(node="999", input="seed")]
    with pytest.raises(templates.TemplateError, match="node 999"):
        t.validate_graph()
    t = templates.builtins()["qwen-image"].model_copy(deep=True)
    t.bindings.width = [templates.Target(node="3", input="width")]
    with pytest.raises(templates.TemplateError, match="no input 'width'"):
        t.validate_graph()


def test_company_workflow_crud(person):
    tpl = json.loads((pathlib.Path(templates.WORKFLOWS) / "qwen-image.json").read_text())
    body = {**tpl, "name": "house-look", "label": "House look"}
    r = person.client.post("/api/providers/comfyui/workflows", json=body)
    assert r.status_code == 201, r.text
    wf = r.json()
    assert wf["model_id"] == "comfyui:house-look" and wf["origin"] == "company" and wf["version"] == 1
    assert person.client.post("/api/providers/comfyui/workflows", json=body).status_code == 409
    assert person.client.post("/api/providers/comfyui/workflows",
                              json={**tpl, "name": "qwen-image"}).status_code == 409  # built-in name
    bad = {**body, "name": "broken", "bindings": {**tpl["bindings"], "seed": [{"node": "404", "input": "seed"}]}}
    r = person.client.post("/api/providers/comfyui/workflows", json=bad)
    assert r.status_code == 422 and "node 404" in r.json()["detail"]
    r = person.client.patch(f"/api/providers/comfyui/workflows/{wf['id']}", json={"label": "Renamed"})
    assert r.json()["version"] == 1 and r.json()["label"] == "Renamed"
    graph = tpl["graph"] | {"3": {**tpl["graph"]["3"], "inputs": {**tpl["graph"]["3"]["inputs"], "steps": 8}}}
    r = person.client.patch(f"/api/providers/comfyui/workflows/{wf['id']}", json={"graph": graph})
    assert r.json()["version"] == 2
    listed = person.client.get("/api/providers/comfyui/workflows").json()
    assert [w["name"] for w in listed if w["origin"] == "builtin"] and "house-look" in [w["name"] for w in listed]


# --- 4.2 client against the recorded fixture server --------------------------------------------------

class FakeComfy:
    """The WebSocket half of the recorded server; respx serves the HTTP half on the same port."""

    def __init__(self, messages, delay=0.02):
        self.messages, self.delay = messages, delay
        self.server = None
        self.connected = asyncio.Event()

    async def handler(self, ws):
        self.connected.set()
        for m in self.messages:
            await asyncio.sleep(self.delay)
            await ws.send(json.dumps(m))
        await ws.wait_closed()

    async def __aenter__(self):
        self.server = await websockets.serve(self.handler, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.base = f"http://127.0.0.1:{self.port}"
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()


@pytest.fixture(autouse=True)
def allow_local(monkeypatch):
    monkeypatch.setenv(netguard.ENV, "127.0.0.1")


def _http(mock, base, *, history, stats=None):
    mock.post(f"{base}/upload/image").respond(json=fixture("upload.json"))
    prompt = mock.post(f"{base}/prompt").respond(json=fixture("prompt.json"))
    mock.get(f"{base}/history/{PROMPT_ID}").respond(json=history)
    mock.get(f"{base}/view").respond(content=PNG, headers={"content-type": "image/png"})
    mock.get(f"{base}/queue").respond(json={"queue_running": [], "queue_pending": []})
    mock.get(f"{base}/system_stats").mock(side_effect=[
        respx.MockResponse(json=s) for s in (stats or fixture("system_stats.json"))] + [
        respx.MockResponse(json=fixture("system_stats.json")[-1])] * 500)
    return prompt


async def _drive(p, req, acct, events):
    ctx = RunContext(progress=lambda m, f=None: events.append((m, f)))
    h = await p.generate(req, acct, ctx)
    for _ in range(500):
        s = await p.status(h, acct)
        if s.final:
            return h, s
        await asyncio.sleep(0.02)
    raise AssertionError("run never finished")


def _provider():
    return ComfyUIProvider(recent_gpu_seconds=lambda c, m: [], stats_every=0.01)


def test_run_records_progress_wall_time_and_peak_memory():
    async def go():
        async with FakeComfy(fixture("ws_success.json")) as srv:
            with respx.mock(assert_all_called=False) as mock:
                mock.route(host="127.0.0.1", port=srv.port, path="/ws").pass_through()
                prompt = _http(mock, srv.base, history=fixture("history_success.json"))
                events = []
                ref = Reference(name="lock", role="identity", sha256="ab" * 32, loader=lambda: b"\x89PNGref")
                req = GenRequest(model_id="comfyui:qwen-image-edit", operation="image.edit", prompt="hello",
                                 seed=42, references=[ref])
                h, s = await _drive(_provider(), req, Account(provider_id="comfyui", config={"base_url": srv.base}),
                                    events)
                sent = json.loads(prompt.calls.last.request.content)
                return h, s, events, sent
    h, s, events, sent = asyncio.run(go())
    assert s.state == "succeeded" and s.outputs[0].data == PNG and s.outputs[0].content_type == "image/png"
    assert s.outputs[0].meta["seed"] == 42 and h.data["seed"] == 42
    assert sent["prompt"]["3"]["inputs"]["seed"] == 42
    assert sent["prompt"]["78"]["inputs"]["image"] == fixture("upload.json")["name"]
    steps = [m for m, _ in events if m.startswith("step ")]
    assert steps == ["step 1 of 4", "step 2 of 4", "step 3 of 4", "step 4 of 4"]
    assert s.wall_s is not None and s.wall_s > 0 and s.gpu_seconds is not None and s.gpu_seconds > 0
    peak = (33667612672 - 6823571456) / (1024 * 1024)
    assert s.peak_vram_mb == pytest.approx(peak, abs=0.1)
    assert s.charged is False and s.cost_usd == 0


def test_execution_error_kept_verbatim():
    async def go():
        async with FakeComfy(fixture("ws_error.json")) as srv:
            with respx.mock(assert_all_called=False) as mock:
                mock.route(host="127.0.0.1", port=srv.port, path="/ws").pass_through()
                _http(mock, srv.base, history=fixture("history_error.json"))
                req = GenRequest(model_id="comfyui:qwen-image", operation="image.generate", prompt="x", seed=1)
                return await _drive(_provider(), req, Account(provider_id="comfyui", config={"base_url": srv.base}), [])
    _, s = asyncio.run(go())
    assert s.state == "failed" and s.error.startswith("CUDA out of memory. Tried to allocate 2.25 GiB")
    assert "(in KSampler)" in s.error and s.charged is False


def test_history_fallback_without_websocket():
    """A restarted worker has no watch: status() reads /history."""
    async def go():
        base = "http://127.0.0.1:18188"
        with respx.mock(assert_all_called=False) as mock:
            _http(mock, base, history=fixture("history_success.json"))
            from studio.generation.providers.contract import Handle
            h = Handle(id=PROMPT_ID, data={"seed": 5, "template": "qwen-image", "output_node": "60", "kind": "image"})
            return await _provider().status(h, Account(provider_id="comfyui", config={"base_url": base}))
    s = asyncio.run(go())
    assert s.state == "succeeded" and s.outputs[0].data == PNG


def test_unreachable_server_fails_with_connection_error_and_no_charge():
    req = GenRequest(model_id="comfyui:qwen-image", operation="image.generate", prompt="x", seed=1)
    acct = Account(provider_id="comfyui", config={"base_url": "http://127.0.0.1:9"})
    with pytest.raises(ProviderError) as e:
        asyncio.run(_provider().generate(req, acct, RunContext()))
    assert "Cannot reach ComfyUI at http://127.0.0.1:9" in str(e.value) and e.value.charged is False
    t = asyncio.run(_provider().test(acct))
    assert t.ok is False and "Cannot reach ComfyUI" in t.message


def test_cancel_interrupts_running_and_deletes_queued():
    from studio.generation.providers.contract import Handle
    base = "http://127.0.0.1:18189"
    acct = Account(provider_id="comfyui", config={"base_url": base})
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{base}/queue").mock(side_effect=[
            respx.MockResponse(json={"queue_running": [[1, PROMPT_ID, {}, {}, []]], "queue_pending": []}),
            respx.MockResponse(json={"queue_running": [], "queue_pending": [[2, "other-id", {}, {}, []]]}),
        ])
        interrupt = mock.post(f"{base}/interrupt").respond(json={})
        delete = mock.post(f"{base}/queue").respond(json={})
        asyncio.run(_provider().cancel(Handle(id=PROMPT_ID), acct))
        asyncio.run(_provider().cancel(Handle(id="other-id"), acct))
    assert interrupt.call_count == 1
    assert json.loads(delete.calls.last.request.content) == {"delete": ["other-id"]}


def test_estimate_uses_rolling_mean_then_default():
    req = GenRequest(model_id="comfyui:qwen-image", operation="image.generate")
    acct = Account(provider_id="comfyui", config={"base_url": "http://127.0.0.1:1"})
    fresh = asyncio.run(ComfyUIProvider(recent_gpu_seconds=lambda c, m: []).estimate(req, acct))
    assert fresh.cost_usd == 0 and fresh.gpu_seconds == templates.builtins()["qwen-image"].default_gpu_seconds
    measured = asyncio.run(ComfyUIProvider(recent_gpu_seconds=lambda c, m: [10.0, 20.0, 30.0]).estimate(
        req.model_copy(update={"count": 2}), acct))
    assert measured.gpu_seconds == pytest.approx(40.0) and "last 3" in measured.basis


def test_invalid_workflow_names_nodes_not_bodies():
    async def go():
        base = "http://127.0.0.1:18190"
        with respx.mock(assert_all_called=False) as mock:
            mock.post(f"{base}/prompt").respond(400, json={
                "error": {"type": "prompt_outputs_failed_validation", "message": "Prompt outputs failed validation"},
                "node_errors": {"37": {"class_type": "UNETLoader", "errors": [
                    {"message": "Value not in list", "details": "unet_name: 'secret_internal.safetensors' not in []"}]}}})
            req = GenRequest(model_id="comfyui:qwen-image", operation="image.generate", prompt="x", seed=1)
            await _provider().generate(req, Account(provider_id="comfyui", config={"base_url": base}), RunContext())
    with pytest.raises(ProviderError) as e:
        asyncio.run(go())
    assert "37 (UNETLoader)" in str(e.value) and "secret_internal" not in str(e.value)
