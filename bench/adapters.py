# SPDX-License-Identifier: AGPL-3.0-or-later
"""Benchmark adapters: each yields items `{id, prompt, refs?}` and scores pictures with the benchmark's own scorer.

An adapter also says how an item fills the Studio arm's library prompt (`variables`) and which preset chips the
Studio arm uses by default. Scoring is batched because real scorers (GenEval) run over a folder of pictures.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
from typing import Any

HERE = pathlib.Path(__file__).resolve().parent
PLAIN, STUDIO = "plain", "studio"


@dataclasses.dataclass(frozen=True)
class Item:
    id: str
    prompt: str
    variables: dict[str, Any] = dataclasses.field(default_factory=dict)
    refs: tuple[str, ...] = ()
    meta: dict[str, Any] = dataclasses.field(default_factory=dict)


# (item id, arm) -> picture path, and back to a score
Pictures = dict[tuple[str, str], pathlib.Path]
Scores = dict[tuple[str, str], float]


class Adapter:
    key: str = ""
    studio_prompt: str | None = None          # the library prompt key the Studio arm renders
    rubric: str = "keyframe-basics"           # the library rubric the Studio arm's judge reviews against
    default_presets: tuple[str, ...] = ()     # `<pack>/<entry>` chip keys
    scorer_version: str = ""

    def items(self, data: pathlib.Path | None, limit: int | None) -> list[Item]:
        raise NotImplementedError

    def variables(self, item: Item) -> dict[str, Any]:
        """What the item gives the library prompt's variables; a prompt variable it cannot fill stops the run."""
        return dict(item.variables)

    def score(self, pictures: Pictures, work: pathlib.Path, items: dict[str, Item]) -> Scores:
        raise NotImplementedError


def _limit(rows: list[Item], limit: int | None) -> list[Item]:
    return rows[:limit] if limit else rows


class Tiny(Adapter):
    """bench/fixtures/tiny: five items and a deterministic scorer, so the harness is tested without real models.
    The score is a fixed function of the picture's bytes: it measures nothing about quality."""
    key = "tiny"
    studio_prompt = "keyframe.still"
    default_presets = ("camera-presets/angle-eye", "camera-presets/lens-50")
    scorer_version = "tiny-sha256-v1"

    def items(self, data: pathlib.Path | None, limit: int | None) -> list[Item]:
        path = (data or HERE / "fixtures" / "tiny") / "items.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        return _limit([Item(id=r["id"], prompt=r["prompt"], variables=r.get("variables") or {}) for r in rows],
                      limit)

    def score(self, pictures: Pictures, work: pathlib.Path, items: dict[str, Item]) -> Scores:
        return {k: round(hashlib.sha256(p.read_bytes()).digest()[0] / 255, 4) for k, p in pictures.items()}


class GenEval(Adapter):
    """GenEval at the commit pinned in the register. `data` is a checkout of that commit (or BENCH_GENEVAL_DIR);
    the scorer is its own evaluation/evaluate_images.py, run in GenEval's environment (BENCH_GENEVAL_PYTHON, with
    mmdet) on the Mask2Former weights in BENCH_GENEVAL_MODELS. Nothing is downloaded by the harness."""
    key = "geneval"
    studio_prompt = "image.object-scene"   # written for this benchmark, with its own eval set (bench/object_scene.py)
    rubric = "object-scene-basics"
    default_presets = ()
    scorer_version = "geneval@af4902f evaluate_images.py"

    def _root(self, data: pathlib.Path | None) -> pathlib.Path:
        root = data or (pathlib.Path(os.environ["BENCH_GENEVAL_DIR"]) if os.environ.get("BENCH_GENEVAL_DIR")
                        else None)
        if root is None:
            raise ValueError("GenEval needs a local checkout of the pinned commit: --data <dir> or "
                             "BENCH_GENEVAL_DIR")
        return root

    def items(self, data: pathlib.Path | None, limit: int | None) -> list[Item]:
        path = self._root(data) / "prompts" / "evaluation_metadata.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        return _limit([Item(id=f"{n:05d}", prompt=r["prompt"], meta=r) for n, r in enumerate(rows)], limit)

    def variables(self, item: Item) -> dict[str, Any]:
        """The object-scene prompt's variables from GenEval's own metadata (objects, counts, colours, positions):
        the same facts the plain prompt states, said one per line. The subject is the benchmark's prompt."""
        from bench.object_scene import variables
        return variables(item.meta, subject=item.prompt)

    def layout(self, pictures: Pictures, items: dict[str, Item], work: pathlib.Path) -> pathlib.Path:
        """GenEval's folder layout: <arm>/<id>/metadata.jsonl and samples/0000.png, one folder per arm."""
        root = work / "geneval"
        for (iid, arm), pic in pictures.items():
            folder = root / arm / iid
            (folder / "samples").mkdir(parents=True, exist_ok=True)
            (folder / "metadata.jsonl").write_text(json.dumps(items[iid].meta) + "\n")
            shutil.copyfile(pic, folder / "samples" / "0000.png")
        return root

    @staticmethod
    def parse(results: pathlib.Path, arm: str) -> Scores:
        out: Scores = {}
        for line in results.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                iid = pathlib.Path(r["filename"]).parent.parent.name
                out[(iid, arm)] = 1.0 if r["correct"] else 0.0
        return out

    def score(self, pictures: Pictures, work: pathlib.Path, items: dict[str, Item]) -> Scores:
        repo = self._root(None)
        root = self.layout(pictures, items, work)
        python = os.environ.get("BENCH_GENEVAL_PYTHON", "python")
        models = os.environ.get("BENCH_GENEVAL_MODELS", "")
        out: Scores = {}
        for arm in sorted({a for _, a in pictures}):
            results = work / f"geneval-{arm}.jsonl"
            subprocess.run([python, str(repo / "evaluation" / "evaluate_images.py"), str(root / arm),
                            "--outfile", str(results), "--model-path", models], check=True)
            out.update(self.parse(results, arm))
        return out


class TinyGenEval(GenEval):
    """GenEval's item format and Studio arm (object-scene prompt and rubric) on bench/fixtures/tiny/geneval, scored
    by the tiny deterministic scorer, so the GenEval path runs end to end on the mock provider in tests."""
    key = "tiny-geneval"
    scorer_version = Tiny.scorer_version

    def _root(self, data: pathlib.Path | None) -> pathlib.Path:
        return data or HERE / "fixtures" / "tiny" / "geneval"

    def score(self, pictures: Pictures, work: pathlib.Path, items: dict[str, Item]) -> Scores:
        return Tiny().score(pictures, work, items)


ADAPTERS: dict[str, type[Adapter]] = {"tiny": Tiny, "geneval": GenEval, "tiny-geneval": TinyGenEval}


def get(name: str | None) -> Adapter:
    if not name or name not in ADAPTERS:
        raise ValueError(f"no harness adapter {name!r} yet: the register entry is recorded, but it cannot run")
    return ADAPTERS[name]()
