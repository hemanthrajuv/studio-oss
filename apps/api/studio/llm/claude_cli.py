# SPDX-License-Identifier: AGPL-3.0-or-later
"""The `claude -p` model source: the logged-in Claude Code CLI, one process per call.

Ported from prototype/server/engine.py. Isolation: no settings sources, no MCP servers, no tools,
no saved session, and a neutral working directory so no repo CLAUDE.md is picked up. Everything the
model should know is in the system prompt. Structured output uses --json-schema.
"""
from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Iterable
from decimal import Decimal

from studio.llm.base import LLMError, Request, Result, StreamFn

CWD = pathlib.Path(tempfile.gettempdir()) / "studio-writing-engine"
TIMEOUT_SECONDS = 1800


def claude_bin() -> str:
    return shutil.which("claude") or str(pathlib.Path.home() / ".local/bin/claude")


def build_command(req: Request, binary: str | None = None, tools: tuple[str, ...] = (),
                  add_dirs: tuple[str, ...] = ()) -> list[str]:
    """The argv for one call. The prompt itself goes on stdin."""
    tools, allowed = tuple(tools), tuple(tools)
    if req.web != "none" and req.web_domains:  # agent-security 4.2: web tools only for listed sites
        tools += ("WebSearch",) + (("WebFetch",) if "fetch" in req.web else ())
        allowed += ("WebSearch",) + (tuple(f"WebFetch(domain:{d})" for d in req.web_domains)
                                     if "fetch" in req.web else ())
    args = [binary or claude_bin(), "-p",
            "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--setting-sources", "", "--strict-mcp-config", "--tools", ",".join(tools),
            "--no-session-persistence", "--model", req.model,
            "--system-prompt", req.system]
    if tools:
        # only read-only tools are ever granted: Read (reference images), WebSearch, WebFetch
        args += ["--allowedTools", ",".join(allowed)]
    for d in add_dirs:
        args += ["--add-dir", str(d)]
    if req.effort:
        args += ["--effort", req.effort]
    if req.schema is not None:
        args += ["--json-schema", json.dumps(req.schema)]
    return args


@dataclasses.dataclass
class Parsed:
    text: str = ""                 # streamed text (or partial JSON for structured output)
    final_text: str | None = None  # the result event's text
    structured: object = None
    cost_usd: Decimal | None = None
    model: str | None = None
    error: str | None = None


def parse_stream(lines: Iterable[str], on_text: StreamFn | None = None) -> Parsed:
    """Read stream-json lines; pass text deltas to on_text as they arrive."""
    out = Parsed()
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            out.model = ev.get("model") or out.model
        elif t == "stream_event":
            e = ev.get("event", {})
            d = e.get("delta") or {}
            if e.get("type") == "content_block_delta":
                chunk = ""
                if d.get("type") == "text_delta":
                    chunk = d.get("text", "")
                elif d.get("type") == "input_json_delta":
                    chunk = d.get("partial_json", "")  # structured output arrives as tool input
                if chunk:
                    out.text += chunk
                    if on_text:
                        on_text(chunk)
        elif t == "result":
            cost = ev.get("total_cost_usd")
            out.cost_usd = Decimal(str(cost)) if cost is not None else None
            if ev.get("is_error"):
                out.error = str(ev.get("result") or ev.get("subtype"))[:600]
            out.structured = ev.get("structured_output")
            out.final_text = ev.get("result")
    return out


def clean(text: str) -> str:
    """Drop a wrapping code fence if the model fenced the whole document."""
    t = (text or "").strip()
    if t.startswith("```") and t.endswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = t.rsplit("```", 1)[0]
    return t.strip()


def picture_paths(images, directory: pathlib.Path) -> str:
    """Write the call's pictures as files (as the prototype did) and name them for the model."""
    lines = []
    for i, img in enumerate(images, 1):
        path = directory / f"picture-{i}{img.suffix}"
        path.write_bytes(img.data)
        lines.append(f"Picture {i}: {path}")
    return ("<reference_picture_files>\n" + "\n".join(lines) +
            "\nOpen each one with the Read tool and look at it before writing.\n</reference_picture_files>")


class ClaudeCLIAdapter:
    name = "claude_cli"

    def __init__(self, binary: str | None = None):
        self.binary = binary

    def complete(self, req: Request, stream: StreamFn | None) -> Result:
        CWD.mkdir(exist_ok=True)
        if not req.images:
            return self._run(req, build_command(req, self.binary), req.prompt, stream)
        with tempfile.TemporaryDirectory(prefix="studio-pictures-") as tmp:
            prompt = req.prompt + "\n\n" + picture_paths(req.images, pathlib.Path(tmp))
            args = build_command(req, self.binary, tools=("Read",), add_dirs=(tmp,))
            return self._run(req, args, prompt, stream)

    def _run(self, req: Request, args: list[str], prompt: str, stream: StreamFn | None) -> Result:
        try:
            proc = subprocess.Popen(args, cwd=CWD, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, bufsize=1, env=os.environ.copy())
        except OSError as e:
            raise LLMError(f"could not start the claude CLI ({args[0]}): {e}") from e
        timer = threading.Timer(TIMEOUT_SECONDS, proc.kill)
        timer.start()
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
            parsed = parse_stream(proc.stdout, stream)  # a raising stream callback stops the call
            proc.wait()
            stderr_tail = (proc.stderr.read() or "")[-600:]
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        return result_from(parsed, req, proc.returncode, stderr_tail)


def result_from(parsed: Parsed, req: Request, returncode: int | None, stderr_tail: str = "") -> Result:
    if parsed.error:
        raise LLMError(parsed.error)
    if returncode not in (0, None):
        raise LLMError(f"claude exited {returncode}: {stderr_tail.strip()}")
    if req.schema is not None:
        if parsed.structured is None:
            raise LLMError("the model did not return structured output")
        return Result(text=json.dumps(parsed.structured), data=parsed.structured,
                      model=parsed.model or req.model, cost_usd=parsed.cost_usd)
    text = clean(parsed.final_text if parsed.final_text else parsed.text)
    return Result(text=text, model=parsed.model or req.model, cost_usd=parsed.cost_usd)
