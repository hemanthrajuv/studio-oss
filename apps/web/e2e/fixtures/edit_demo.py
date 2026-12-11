# SPDX-License-Identifier: AGPL-3.0-or-later
"""Seed a small cut for the edit-and-delivery web e2e: six shots of "The Count" (10A 11B 12B 12C 13A 13E), each
with an approved take made by ffmpeg (`testsrc2` plus a tone, a second longer than the shot so there is room to
trim), two voice lines and a music bed. Uses the API's own test fixtures (apps/api/tests/editfixtures.py);
no model and no paid provider is involved.

    cd apps/api && uv run python <this file> <company_id> <project_id> <user_id>   -> prints JSON {takes: {code: take_id}, voice: [{clip_id, asset_id, frames, text}]}
"""
import json
import pathlib
import sys
import types

sys.path.insert(0, str(pathlib.Path.cwd() / "tests"))
from editfixtures import approve, audio_clip, lavfi_asset, shot, take, tone_asset  # noqa: E402

SHOTS = [("10A", 3.2), ("11B", 4.0), ("12B", 2.6), ("12C", 2.1), ("13A", 3.4), ("13E", 5.0)]


def main() -> None:
    company_id, project_id, user_id = sys.argv[1:4]
    person = types.SimpleNamespace(company_id=company_id, me={"user": {"id": user_id}})
    takes = {}
    for i, (code, seconds) in enumerate(SHOTS):
        sid = shot(person, project_id, code, i + 1, seconds)
        media = lavfi_asset(person, project_id, seconds=seconds + 1, tone_hz=None)
        tid = take(person, project_id, sid, media, seconds=seconds + 1)
        approve(person, project_id, tid)
        takes[code] = tid
    voice = []
    for seconds, freq, line in ((4.0, 330, "We count them in, we count them out."),
                                (3.0, 262, "Nobody comes up short on my shift.")):
        asset = tone_asset(person, project_id, seconds=seconds, freq=freq)
        voice.append({"clip_id": audio_clip(person, project_id, asset, "voice", seconds, line), "asset_id": asset,
                      "frames": int(seconds * 24), "text": line})
    audio_clip(person, project_id, tone_asset(person, project_id, seconds=24.0, freq=196, volume_db=-20), "music", 24.0)
    print(json.dumps({"takes": takes, "voice": voice}))


if __name__ == "__main__":
    main()
