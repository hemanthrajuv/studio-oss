# SPDX-License-Identifier: AGPL-3.0-or-later
"""Recordings for the offline harness: the fake adapter's replay mode (evals-and-arena 2.1).

A recording is one JSON file, `library/recordings/<set>/<case>/<digest>.json`, holding what a model answered:
- a model call: keyed by sha256 of (prompt version id, model, rendered messages (system and prompt), output
  schema), so any change to what the model would see is a different key;
- a judge call on a generated output: keyed by sha256 of (the generation request digest, the rubric version,
  the judge model), where the generation request digest covers the prompt text, seed, size, settings and
  references but not the provider: the judge's verdict recorded on a real provider is replayed for the same
  request run on the mock provider.

`Replayer` answers from the files (installed as `FAKE.replay` by `replaying(...)`); a call without a recording
raises `MissingRecording` naming the case, the prompt version and the command that records it. `Recorder` is the
record mode's adapter: it forwards to a real adapter and writes each answer.
"""
from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import pathlib
from decimal import Decimal
from typing import Any

from studio.llm.base import Request, Result

JUDGE_FEATURES = frozenset({"evals.score", "review.judge", "evals.offline.judge"})
RECORD_COMMAND = "python -m studio.evals offline --set {set} --record --provider <name>"


class MissingRecording(LookupError):
    def __init__(self, set_key: str, case: str, version: str, path: pathlib.Path):
        self.set_key, self.case, self.version, self.path = set_key, case, version, path
        super().__init__(f"missing recording: eval set {set_key}, case {case}, prompt version {version} "
                         f"({path.name}); record it with `{RECORD_COMMAND.format(set=set_key)}`")


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def model_key(prompt_version_id: str, req: Request) -> str:
    return _sha({"kind": "model", "prompt_version_id": str(prompt_version_id), "model": req.model,
                 "messages": [{"role": "system", "content": req.system}, {"role": "user", "content": req.prompt}],
                 "schema": req.schema})


def generation_digest(gen_request) -> str:
    """The provider-independent digest of a generation request (prompt text, settings, references)."""
    d = gen_request.model_dump() if hasattr(gen_request, "model_dump") else dict(gen_request)
    params = {k: v for k, v in (d.get("params") or {}).items() if not str(k).startswith("mock_")}
    return _sha({"operation": d.get("operation"), "prompt": d.get("prompt"), "negative": d.get("negative"),
                 "seed": d.get("seed"), "width": d.get("width"), "height": d.get("height"),
                 "seconds": d.get("seconds"), "fps": d.get("fps"), "params": params,
                 "references": [{"name": r.get("name"), "sha256": r.get("sha256"), "role": r.get("role")}
                                for r in d.get("references") or []]})


def judge_key(gen_digest: str, rubric_version_id: str, judge_model: str) -> str:
    return _sha({"kind": "judge", "generation": gen_digest, "rubric_version_id": str(rubric_version_id),
                 "judge_model": judge_model})


@dataclasses.dataclass
class Context:
    """What the harness is running right now: names recordings and the missing-recording message."""
    set_key: str = ""
    case: str = ""
    version: str = ""                 # prompt version label, for messages
    prompt_version_id: str = ""
    gen_digest: str | None = None     # set while judging a generated output
    rubric_version_id: str = ""


class _Base:
    def __init__(self, root: pathlib.Path):
        self.root = pathlib.Path(root)
        self.ctx = Context()

    def key_for(self, req: Request) -> str:
        if req.feature in JUDGE_FEATURES and self.ctx.gen_digest:
            return judge_key(self.ctx.gen_digest, self.ctx.rubric_version_id, req.model)
        return model_key(self.ctx.prompt_version_id, req)

    def path_for(self, req: Request) -> pathlib.Path:
        return self.root / self.ctx.set_key / self.ctx.case / f"{self.key_for(req)}.json"


class Replayer(_Base):
    """Answers from recordings; never calls a model."""

    def __init__(self, root: pathlib.Path):
        super().__init__(root)
        self.used: list[pathlib.Path] = []

    def __call__(self, req: Request, stream=None) -> Result:
        path = self.path_for(req)
        if not path.is_file():
            raise MissingRecording(self.ctx.set_key, self.ctx.case, self.ctx.version, path)
        rec = json.loads(path.read_text(encoding="utf-8"))
        self.used.append(path)
        if stream and rec.get("text"):
            stream(rec["text"])
        cost = rec.get("cost_usd")
        return Result(text=rec.get("text") or "", data=rec.get("data"), model=rec.get("model") or req.model,
                      cost_usd=Decimal(str(cost)) if cost is not None else None)


class Recorder(_Base):
    """Forwards to a real adapter and writes each answer as a recording (record mode only)."""

    def __init__(self, root: pathlib.Path, adapter):
        super().__init__(root)
        self.adapter = adapter
        self.written: list[pathlib.Path] = []
        self.cost = Decimal(0)

    def __call__(self, req: Request, stream=None) -> Result:
        result = self.adapter.complete(req, stream)
        path = self.path_for(req)
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"kind": "judge" if req.feature in JUDGE_FEATURES and self.ctx.gen_digest else "model",
               "set": self.ctx.set_key, "case": self.ctx.case, "prompt_version": self.ctx.version,
               "feature": req.feature, "model": result.model or req.model, "text": result.text,
               "data": result.data, "cost_usd": str(result.cost_usd) if result.cost_usd is not None else None}
        path.write_text(json.dumps(rec, sort_keys=True, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        self.written.append(path)
        self.cost += result.cost_usd or 0
        return result

    def complete(self, req: Request, stream=None) -> Result:
        return self(req, stream)


@contextlib.contextmanager
def replaying(root: pathlib.Path):
    """Install a Replayer as the fake adapter's replay mode for the duration."""
    from studio.llm.fake import FAKE
    r = Replayer(root)
    before, FAKE.replay = FAKE.replay, r
    try:
        yield r
    finally:
        FAKE.replay = before
