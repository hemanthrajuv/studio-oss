# SPDX-License-Identifier: AGPL-3.0-or-later
"""Voice adapters (7.1): the http adapter against a local stub of the prototype's voice server,
the fake adapter, adapter selection, and GET /readaloud/config."""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from studio.readaloud import voices
from studio.readaloud.speed import get_read_speed, set_read_speed
from studio.readaloud.voices import (FakeVoice, GpuFull, HttpVoice, VoiceError, VoiceUnavailable,
                                     silent_wav, wav_seconds)


class Stub(BaseHTTPRequestHandler):
    """The prototype's Qwen3-TTS server contract (prototype/server/tts.py)."""
    calls: list = []
    gpu_full = False

    def log_message(self, *a):  # quiet
        pass

    def _send(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        Stub.calls.append(("GET", self.path, None))
        self._send(200, {"ok": True}) if self.path == "/health" else self._send(404, {"error": "no"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Stub.calls.append(("POST", self.path, body))
        if self.path == "/voice":
            assert set(body) == {"instruct", "language", "sample_text"}
            self._send(200, {"voice_id": "v-123"})
        elif self.path == "/speak_batch":
            if Stub.gpu_full:
                return self._send(503, {"error": "GPU is full, try fewer"})
            if body.get("voice_id") != "v-123":
                return self._send(400, {"error": "unknown voice"})
            wavs = [base64.b64encode(silent_wav(0.01 * len(t))).decode() for t in body["texts"]]
            self._send(200, {"wavs": wavs})
        else:
            self._send(404, {"error": "no such route"})


@pytest.fixture
def stub():
    Stub.calls, Stub.gpu_full = [], False
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_http_adapter_follows_the_prototype_contract(stub):
    v = HttpVoice(stub, instruct="calm narrator", language="English")
    v.health()
    wavs = v.speak(["One.", "Two two."])
    assert len(wavs) == 2 and all(w[:4] == b"RIFF" for w in wavs)
    assert wav_seconds(wavs[1]) == pytest.approx(0.08, abs=0.01)
    # The voice is designed once, then reused for every batch.
    v.speak(["Three."])
    posts = [(p, b) for m, p, b in Stub.calls if m == "POST"]
    assert [p for p, _ in posts] == ["/voice", "/speak_batch", "/speak_batch"]
    assert posts[0][1]["instruct"] == "calm narrator" and posts[0][1]["language"] == "English"
    assert posts[1][1] == {"voice_id": "v-123", "language": "English", "texts": ["One.", "Two two."]}
    assert v.server and v.voice_key().startswith("http:")


def test_http_adapter_errors(stub):
    v = HttpVoice(stub, "calm", "English")
    Stub.gpu_full = True
    with pytest.raises(GpuFull):
        v.speak(["x"])
    with pytest.raises(VoiceUnavailable):
        HttpVoice("http://127.0.0.1:9", "calm", "English", timeout=2).speak(["x"])
    assert issubclass(VoiceUnavailable, VoiceError)


def test_voice_key_changes_with_the_voice(stub):
    assert HttpVoice(stub, "calm", "English").voice_key() != HttpVoice(stub, "bright", "English").voice_key()


def test_fake_adapter_records_what_it_voiced():
    f = FakeVoice()
    out = f.speak(["a", "b"])
    assert len(out) == 2 and f.spoken == ["a", "b"] and f.server


def test_adapter_selection(monkeypatch, stub):
    monkeypatch.delenv("STUDIO_VOICE_URL", raising=False)
    monkeypatch.setenv("STUDIO_VOICE_ADAPTER", "auto")
    voices.set_voice(None)
    assert voices.get_voice().name == "browser" and not voices.get_voice().server
    with pytest.raises(VoiceError):
        voices.get_voice().speak(["x"])
    monkeypatch.setenv("STUDIO_VOICE_URL", stub)
    voices.set_voice(None)
    assert voices.get_voice().name == "http"
    monkeypatch.setenv("STUDIO_VOICE_ADAPTER", "fake")
    voices.set_voice(None)
    assert voices.get_voice().name == "fake"
    monkeypatch.delenv("STUDIO_VOICE_URL")
    monkeypatch.delenv("STUDIO_VOICE_ADAPTER")
    voices.set_voice(None)


def test_config_reports_browser_voice_and_speed(person, monkeypatch):
    monkeypatch.delenv("STUDIO_VOICE_URL", raising=False)
    monkeypatch.setenv("STUDIO_VOICE_ADAPTER", "browser")
    voices.set_voice(None)
    r = person.client.get("/api/readaloud/config")
    assert r.status_code == 200, r.text
    assert r.json() == {"voice": "browser", "server_voice": False, "read_speed": 1.0,
                        "min_speed": 0.5, "max_speed": 2.0, "batch": 4}
    voices.set_voice(None)


def test_read_speed_is_stored_per_person(person, database):
    from sqlalchemy.orm import Session
    from studio.db import owner_engine
    user_id = person.me["user"]["id"]
    with Session(owner_engine()) as db, db.begin():
        assert get_read_speed(db, user_id) == 1.0
        assert set_read_speed(db, user_id, 1.3) == 1.3
        assert set_read_speed(db, user_id, 1.27) == 1.25  # stored to the nearest 0.05
        with pytest.raises(ValueError):
            set_read_speed(db, user_id, 2.5)
        set_read_speed(db, user_id, 1.3)
    assert person.client.get("/api/readaloud/config").json()["read_speed"] == 1.3


def test_config_needs_sign_in(database):
    from fastapi.testclient import TestClient
    from studio.main import app
    assert TestClient(app).get("/api/readaloud/config").status_code == 401
