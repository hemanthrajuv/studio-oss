# SPDX-License-Identifier: AGPL-3.0-or-later
"""The GenEval adapter without GenEval: its item list, its folder layout and reading the scorer's results, with a
stand-in for evaluate_images.py (the real scorer needs mmdet and the weights, and runs only in 8.4)."""
from __future__ import annotations

import json
import sys

from bench import adapters

STAND_IN = '''
import json, os, sys
root, out = sys.argv[1], sys.argv[sys.argv.index("--outfile") + 1]
with open(out, "w") as fp:
    for folder in sorted(os.listdir(root)):
        meta = json.loads(open(os.path.join(root, folder, "metadata.jsonl")).read())
        path = os.path.join(root, folder, "samples", "0000.png")
        fp.write(json.dumps({"filename": path, "correct": "cow" in meta["prompt"], "tag": meta["tag"]}) + "\\n")
'''


def test_geneval_items_layout_and_scores(tmp_path, monkeypatch):
    repo = tmp_path / "geneval"
    (repo / "prompts").mkdir(parents=True)
    (repo / "evaluation").mkdir()
    rows = [{"tag": "single_object", "include": [{"class": c, "count": 1}], "prompt": f"a photo of a {c}"}
            for c in ("bench", "cow", "dog")]
    (repo / "prompts" / "evaluation_metadata.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (repo / "evaluation" / "evaluate_images.py").write_text(STAND_IN)
    monkeypatch.setenv("BENCH_GENEVAL_DIR", str(repo))
    monkeypatch.setenv("BENCH_GENEVAL_PYTHON", sys.executable)

    g = adapters.get("geneval")
    items = g.items(None, 2)
    assert [(i.id, i.prompt) for i in items] == [("00000", "a photo of a bench"), ("00001", "a photo of a cow")]
    assert g.variables(items[1])["subject"] == "A photo of a cow"

    pics = {}
    for i in items:
        for arm in (adapters.PLAIN, adapters.STUDIO):
            p = tmp_path / "images" / f"{i.id}-{arm}.png"
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b"png")
            pics[(i.id, arm)] = p
    scores = g.score(pics, tmp_path / "work", {i.id: i for i in items})
    assert scores == {("00000", "plain"): 0.0, ("00000", "studio"): 0.0,
                      ("00001", "plain"): 1.0, ("00001", "studio"): 1.0}
    meta = json.loads((tmp_path / "work" / "geneval" / "studio" / "00001" / "metadata.jsonl").read_text())
    assert meta == rows[1]
