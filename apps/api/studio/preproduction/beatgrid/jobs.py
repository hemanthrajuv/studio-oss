# SPDX-License-Identifier: AGPL-3.0-or-later
"""The `beatgrid.analyze` job (pool `render`): measures a music track and stores the grid on it.

A file that cannot be analysed (unreadable, too short, no steady beat) marks the track failed with
the reason and ends the job without retrying; anything else fails the attempt and is retried.
"""
from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from studio.db import tenant_session
from studio.db.models import Asset
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.media.store import get_store
from studio.preproduction.beatgrid import analysis
from studio.preproduction.beatgrid.service import KIND, local_copy
from studio.preproduction.models import MusicTrack


class AnalyzeInput(BaseModel):
    track_id: uuid.UUID
    beats_per_bar: int = Field(default=4, ge=3, le=4)


def _set(company_id, track_id, **values) -> None:
    with tenant_session(company_id) as db:
        track = db.get(MusicTrack, track_id)
        for k, v in values.items():
            setattr(track, k, v)


@handler(KIND, pool="render", max_attempts=2, input_model=AnalyzeInput)
def analyze(ctx: JobContext) -> dict:
    args = AnalyzeInput(**ctx.input)
    with tenant_session(ctx.company_id) as db:
        track = db.get(MusicTrack, args.track_id)
        if track is None:
            raise RuntimeError("the music track no longer exists")
        key = db.get(Asset, track.media_id).key
        track.state, track.error = "analysing", None
    ctx.progress("Measuring tempo, bars and vocals")
    path, temporary = local_copy(get_store(), key)
    try:
        result = analysis.analyse(path, beats_per_bar=args.beats_per_bar)
    except analysis.AnalysisError as e:
        _set(ctx.company_id, args.track_id, state="failed", error=str(e))
        return {"track_id": str(args.track_id), "state": "failed", "error": str(e)}
    finally:
        if temporary:
            path.unlink(missing_ok=True)
    ctx.check()
    _set(ctx.company_id, args.track_id, state="ready", tempo_bpm=result.tempo_bpm,
         time_signature=result.time_signature, beats=result.beats, downbeats=result.downbeats,
         bar_count=result.bar_count, duration_s=result.duration_s, vocal_regions=result.vocal_regions,
         vocal_method=result.vocal_method, analysed_with=result.analysed_with)
    return {"track_id": str(args.track_id), "state": "ready", "tempo_bpm": result.tempo_bpm,
            "bar_count": result.bar_count, "vocal_method": result.vocal_method}
