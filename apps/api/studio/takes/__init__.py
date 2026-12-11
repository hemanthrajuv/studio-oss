# SPDX-License-Identifier: AGPL-3.0-or-later
"""Takes and the cheap ways to fix them (takes-and-edits).

    ops.py          free salvage ops on files: retrim, punch-in, flip, frame grab (ffmpeg)
    ladder.py       the salvage menu order: an installed `salvage_ladder` pack entry or the built-in order
    continuity.py   rules that block flip (text, one-sided lock features, screen direction)
    allowlist.py    static check of LLM-written Blender scripts (defence in depth before the sandbox)
    sandbox.py      the blender-sandbox client, and a fake sandbox for tests
    blocking.py     `blocking.script` / `blocking.render` jobs and the brief
"""
