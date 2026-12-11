# SPDX-License-Identifier: AGPL-3.0-or-later
"""The render worker's client for the `blender-sandbox` service (apps/blender-sandbox), and a fake
sandbox for tests.

The sandbox runs with no network at all. The worker and the sandbox share one volume (the jobs folder,
`STUDIO_BLOCKING_JOBS`): the worker writes `<id>/script.py` and then `<id>/job.json`, polls for
`<id>/result.json` until its timeout, reads `<id>/out/`, and deletes the job folder. The protocol is
described in apps/blender-sandbox/runner.py. The worker never runs Blender itself or mounts the Docker
socket. In tests (STUDIO_ENV=test) `get_sandbox()` returns the module's `FAKE`.

Standard library only, so the live tests can load this file on a host without the API's dependencies.
"""
from __future__ import annotations

import base64
import dataclasses
import json
import os
import pathlib
import shutil
import struct
import time
import uuid
import zlib
from typing import Any, Protocol

CLIENT_TIMEOUT_S = 240          # above the sandbox's own 180 s wall limit, so it reports the timeout
HEARTBEAT_STALE_S = 30          # the runner beats every 2 s while idle; a busy job holds it at most wall_s
POLL_S = 0.25
OUTPUT_TYPES = {"still.png": "image/png", "animatic.mp4": "video/mp4"}


class SandboxUnavailable(RuntimeError):
    """No sandbox is configured or it cannot be reached; the run fails with this text."""


@dataclasses.dataclass(frozen=True)
class SandboxOutput:
    name: str
    content_type: str
    data: bytes


@dataclasses.dataclass(frozen=True)
class SandboxResult:
    state: str                    # ok | failed | timed_out
    outputs: list[SandboxOutput]
    log: str = ""
    error: str | None = None
    wall_s: float = 0.0


class Sandbox(Protocol):
    def run(self, script: str, *, render_kind: str = "still", fps: int = 24) -> SandboxResult: ...


class VolumeSandbox:
    """Queue a job in the shared jobs folder and wait for its result."""

    def __init__(self, jobs: str | os.PathLike, timeout: float = CLIENT_TIMEOUT_S, wall_s: int | None = None):
        self.jobs = pathlib.Path(jobs)
        self.timeout = timeout
        self.wall_s = wall_s

    def alive(self, busy_grace_s: float = CLIENT_TIMEOUT_S) -> bool:
        """The runner wrote its heartbeat recently (or is inside a job, which can last up to its wall)."""
        try:
            at = json.loads((self.jobs / ".runner").read_text())["at"]
        except (OSError, ValueError, KeyError, TypeError):
            return False
        return time.time() - float(at) < max(HEARTBEAT_STALE_S, busy_grace_s)

    def submit(self, script: str, *, render_kind: str = "still", fps: int = 24,
               inputs: dict[str, bytes] | None = None) -> pathlib.Path:
        if not self.jobs.is_dir():
            raise SandboxUnavailable(f"the blocking jobs folder {self.jobs} does not exist")
        if not self.alive():
            raise SandboxUnavailable("the blocking sandbox is not running")
        d = self.jobs / uuid.uuid4().hex
        try:
            d.mkdir()
            os.chmod(d, 0o2770)                   # the runner reads and writes through the shared group
            (d / "script.py").write_text(script, "utf-8")
            if inputs:
                (d / "inputs").mkdir()
                os.chmod(d / "inputs", 0o2770)
                for name, data in inputs.items():
                    (d / "inputs" / name).write_bytes(data)
            spec: dict[str, Any] = {"version": 1, "render_kind": render_kind, "fps": fps}
            if self.wall_s:
                spec["timeout_s"] = int(self.wall_s)
            (d / ".job.json.tmp").write_text(json.dumps(spec))
            os.replace(d / ".job.json.tmp", d / "job.json")   # last: the runner picks up only complete jobs
        except OSError as e:
            shutil.rmtree(d, ignore_errors=True)
            raise SandboxUnavailable(f"the blocking job could not be queued: {type(e).__name__}") from e
        return d

    def wait(self, d: pathlib.Path) -> SandboxResult:
        deadline = time.monotonic() + self.timeout
        try:
            while not (d / "result.json").exists():
                if time.monotonic() > deadline:
                    raise SandboxUnavailable("the blocking sandbox did not answer in time")
                time.sleep(POLL_S)
            res = json.loads((d / "result.json").read_text())
            outs = []
            for o in res.get("outputs") or []:
                name = o.get("name") if isinstance(o, dict) else None
                if name not in OUTPUT_TYPES:          # only known files, typed here, not by the sandbox
                    continue
                f = d / "out" / name
                if f.is_symlink() or not f.is_file():
                    continue
                outs.append(SandboxOutput(name, OUTPUT_TYPES[name], f.read_bytes()))
            state = res.get("state") or "failed"
            if state == "refused":                    # the sandbox's own allowlist check said no
                state = "failed"
            return SandboxResult(state=state, outputs=outs, log=res.get("log") or "", error=res.get("error"),
                                 wall_s=float(res.get("wall_s") or 0))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def run(self, script: str, *, render_kind: str = "still", fps: int = 24) -> SandboxResult:
        return self.wait(self.submit(script, render_kind=render_kind, fps=fps))


def tiny_png(width: int = 96, height: int = 54, shade: int = 128) -> bytes:
    """A valid grey PNG (the fake sandbox's still)."""
    row = b"\x00" + bytes([shade]) * width
    raw = row * height

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class FakeSandbox:
    """Programmable stand-in. `mode`: ok (a still, plus an animatic when asked), timed_out, failed."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.mode = "ok"
        self.calls: list[dict[str, Any]] = []

    def run(self, script: str, *, render_kind: str = "still", fps: int = 24) -> SandboxResult:
        self.calls.append({"script": script, "render_kind": render_kind, "fps": fps})
        if self.mode == "timed_out":
            return SandboxResult("timed_out", [], "killed at the wall limit", "timed out", 180.0)
        if self.mode == "failed":
            return SandboxResult("failed", [], "Traceback: boom", "blender exited with code 3", 1.0)
        if self.mode == "unavailable":
            raise SandboxUnavailable("the blocking sandbox cannot be reached: ConnectError")
        outs = [SandboxOutput("still.png", "image/png", tiny_png())]
        if render_kind == "animatic":
            from studio.generation.providers.mock import FIXTURES
            outs.insert(0, SandboxOutput("animatic.mp4", "video/mp4", (FIXTURES / "mock_video.mp4").read_bytes()))
        return SandboxResult("ok", outs, "Blender quit", None, 2.0)


FAKE = FakeSandbox()


def get_sandbox() -> Sandbox:
    from studio.config import get_settings
    if get_settings().is_test:
        return FAKE
    jobs = os.environ.get("STUDIO_BLOCKING_JOBS", "").strip()
    if not jobs:
        raise SandboxUnavailable("blocking needs the blender-sandbox service (STUDIO_BLOCKING_JOBS is not set)")
    return VolumeSandbox(jobs)
