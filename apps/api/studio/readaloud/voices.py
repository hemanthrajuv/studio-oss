# SPDX-License-Identifier: AGPL-3.0-or-later
"""Voice adapters: who turns a paragraph into sound.

  browser  the default. Nothing runs on the server; the web app speaks with `speechSynthesis`
           at the person's read speed.
  http     a self-hosted voice server with the prototype's Qwen3-TTS contract
           (prototype/server/tts.py):
             GET  /health                                      -> 200 when up
             POST /voice       {instruct, language, sample_text} -> {"voice_id"}
             POST /speak_batch {voice_id, language, texts[]}     -> {"wavs": [base64 WAV, ...]}
           Errors answer non-2xx with {"error": "..."}; "GPU is full" asks the caller to send less.
  fake     tests: a tiny deterministic WAV per text, and a count of what was voiced.

Chosen by STUDIO_VOICE_ADAPTER (auto | browser | http | fake). With auto, http is used when
STUDIO_VOICE_URL is set and browser otherwise.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import io
import json
import threading
import urllib.error
import urllib.request
import wave
from typing import Literal, Protocol

from pydantic_settings import BaseSettings, SettingsConfigDict

from studio.config import REPO_ROOT

BATCH = 4  # paragraphs per request to the voice server (prototype BATCH)
SAMPLE_TEXT = ("The light comes in low across the table. She counts the cars, one by one, and "
               "writes each one down. Nobody asks her why, and she has stopped expecting anyone to.")


class VoiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STUDIO_VOICE_", env_file=REPO_ROOT / ".env",
                                      extra="ignore", case_sensitive=False)

    adapter: Literal["auto", "browser", "http", "fake"] = "auto"
    url: str | None = None
    instruct: str = "A warm, calm narrator reading a screenplay aloud, unhurried and clear."
    language: str = "English"
    timeout_seconds: float = 600.0


class VoiceError(Exception):
    """The voice server answered with an error."""


class VoiceUnavailable(VoiceError):
    """The voice server could not be reached."""


class GpuFull(VoiceError):
    """The voice server's GPU is busy: ask for fewer paragraphs, or wait."""


class VoiceAdapter(Protocol):
    name: str
    server: bool  # True when paragraphs are voiced on the server (and cached)

    def voice_key(self) -> str:
        """Identifies the voice; part of the cache key, so a new voice re-voices everything."""
        ...

    def speak(self, texts: list[str]) -> list[bytes]:
        """One WAV per text, in order."""
        ...


class BrowserVoice:
    name = "browser"
    server = False

    def voice_key(self) -> str:
        return "browser"

    def speak(self, texts: list[str]) -> list[bytes]:
        raise VoiceError("the browser voice speaks in the browser, not on the server")


class HttpVoice:
    """The prototype's voice server contract."""

    name = "http"
    server = True

    def __init__(self, url: str, instruct: str, language: str, timeout: float = 600.0):
        self.url = url.rstrip("/")
        self.instruct, self.language, self.timeout = instruct, language, timeout
        self._voice_id: str | None = None
        self._lock = threading.Lock()

    def _call(self, path: str, body: dict | None = None, timeout: float | None = None) -> bytes:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data,
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error")
            except (ValueError, AttributeError):
                msg = None
            msg = msg or f"voice server answered {e.code}"
            raise (GpuFull if "GPU is full" in msg else VoiceError)(msg) from None
        except (urllib.error.URLError, OSError) as e:
            raise VoiceUnavailable(f"can't reach the voice server: {getattr(e, 'reason', e)}") from None

    def health(self) -> None:
        self._call("/health", timeout=5)

    def voice_key(self) -> str:
        return "http:" + hashlib.sha256(f"{self.url}\n{self.instruct}\n{self.language}".encode()).hexdigest()[:16]

    def voice_id(self) -> str:
        with self._lock:
            if self._voice_id is None:
                raw = self._call("/voice", {"instruct": self.instruct, "language": self.language,
                                            "sample_text": SAMPLE_TEXT})
                try:
                    self._voice_id = json.loads(raw)["voice_id"]
                except (ValueError, KeyError, TypeError):
                    raise VoiceError("the voice server did not return a voice id") from None
            return self._voice_id

    def speak(self, texts: list[str]) -> list[bytes]:
        raw = self._call("/speak_batch", {"voice_id": self.voice_id(), "language": self.language,
                                          "texts": texts})
        try:
            wavs = [base64.b64decode(b) for b in json.loads(raw)["wavs"]]
        except (ValueError, KeyError, TypeError):
            raise VoiceError("the voice server returned an unreadable answer") from None
        if len(wavs) != len(texts):
            raise VoiceError(f"the voice server returned {len(wavs)} clips for {len(texts)} paragraphs")
        return wavs


def silent_wav(seconds: float = 0.1, rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def wav_seconds(data: bytes) -> float:
    try:
        with wave.open(io.BytesIO(data)) as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except (wave.Error, EOFError):
        return 0.0


class FakeVoice:
    """Deterministic and offline: 0.05 s of silence per 10 characters; remembers what it voiced."""

    name = "fake"
    server = True

    def __init__(self, fail: Exception | None = None):
        self.spoken: list[str] = []
        self.fail = fail

    def voice_key(self) -> str:
        return "fake"

    def speak(self, texts: list[str]) -> list[bytes]:
        if self.fail:
            raise self.fail
        self.spoken.extend(texts)
        return [silent_wav(max(0.05, len(t) / 200)) for t in texts]


@functools.lru_cache
def voice_settings() -> VoiceSettings:
    return VoiceSettings()


_adapter: VoiceAdapter | None = None


def get_voice() -> VoiceAdapter:
    """The configured adapter (one per process, so the http voice id is designed once)."""
    global _adapter
    if _adapter is None:
        s = voice_settings()
        kind = s.adapter
        if kind == "auto":
            kind = "http" if s.url else "browser"
        if kind == "http":
            if not s.url:
                raise RuntimeError("STUDIO_VOICE_ADAPTER=http needs STUDIO_VOICE_URL")
            _adapter = HttpVoice(s.url, s.instruct, s.language, s.timeout_seconds)
        elif kind == "fake":
            _adapter = FakeVoice()
        else:
            _adapter = BrowserVoice()
    return _adapter


def set_voice(adapter: VoiceAdapter | None) -> None:
    """Replace the adapter (tests), or reset it to be read from settings again (None)."""
    global _adapter
    _adapter = adapter
    voice_settings.cache_clear()
