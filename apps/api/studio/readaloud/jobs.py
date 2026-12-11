# SPDX-License-Identifier: AGPL-3.0-or-later
"""The `readaloud.voice` job (pool `gen`): voices a document's paragraphs on the voice server.

Ported from the prototype's `Reading` (prototype/server/tts.py): paragraphs are voiced in batches of
four starting at the listener's paragraph and wrapping round to the beginning; each voiced paragraph is
cached by (voice, exact text) as an asset, so an unchanged paragraph is never voiced twice. When the
voice server reports its GPU is full the batch is halved, and at one paragraph the job waits and tries
again. Cancelling the job (a new reading by the same person) stops it after the batch in flight; what
was voiced stays cached.

Events: one `progress` {message, total, ready: [indexes already cached]}, then a `voiced`
{index, url, cached} per paragraph (cached ones first, at once), each URL a signed media URL.
Voice time is recorded as usage with zero cost and the clips' seconds as GPU seconds.
"""
from __future__ import annotations

import hashlib
import time
import uuid

from pydantic import BaseModel, Field
from sqlalchemy import text

from studio.db import tenant_session
from studio.db.models import Asset
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.media import signing
from studio.media.store import get_store
from studio.readaloud.voices import BATCH, GpuFull, VoiceAdapter, get_voice, wav_seconds

KIND = "readaloud.voice"
MAX_CHARS = 1800        # a paragraph longer than this is cut (prototype)
GPU_WAIT_SECONDS = 15.0


class VoiceInput(BaseModel):
    texts: list[str] = Field(min_length=1)
    start: int = Field(default=0, ge=0)
    doc_type: str
    doc_id: str


def cache_key(voice_key: str, text_: str) -> str:
    return hashlib.sha256(f"{voice_key}\n{text_}".encode()).hexdigest()


def reading_order(n: int, start: int) -> list[int]:
    start = min(max(start, 0), max(n - 1, 0))
    return list(range(start, n)) + list(range(0, start))


def cached(db, company_id, keys: list[str]) -> dict[str, uuid.UUID]:
    rows = db.execute(text("select key, asset_id from tts_cache where company_id = :c and key = any(:k)"),
                      {"c": company_id, "k": keys}).all()
    return {r.key: r.asset_id for r in rows}


def _store_clip(ctx: JobContext, voice: VoiceAdapter, key: str, text_: str, wav: bytes) -> tuple[uuid.UUID, float]:
    """Store one voiced paragraph as an asset and cache it. If another reading cached the same
    paragraph meanwhile, theirs is kept and this clip is discarded."""
    asset_id = uuid.uuid4()
    obj_key = f"{ctx.company_id}/{ctx.project_id}/{asset_id}"
    store = get_store()
    store.put(obj_key, wav, "audio/wav")
    seconds = wav_seconds(wav)
    with tenant_session(ctx.company_id) as db:
        db.add(Asset(id=asset_id, company_id=ctx.company_id, project_id=ctx.project_id, key=obj_key,
                     filename=f"reading-{key[:12]}.wav", content_type="audio/wav", size=len(wav),
                     sha256=hashlib.sha256(wav).hexdigest(), created_by=ctx.job.created_by))
        db.flush()
        kept = db.execute(text("""
            insert into tts_cache (company_id, key, voice, asset_id, chars, seconds)
            values (:c, :k, :v, :a, :n, :s)
            on conflict (company_id, key) do nothing
            returning asset_id"""), {"c": ctx.company_id, "k": key, "v": voice.voice_key(), "a": asset_id,
                                     "n": len(text_), "s": round(seconds, 3)}).scalar()
        if kept is None:  # lost the race: use the existing clip
            db.execute(text("delete from assets where id = :a"), {"a": asset_id})
            store.delete(obj_key)
            return cached(db, ctx.company_id, [key])[key], 0.0
    return asset_id, seconds


def _record_usage(ctx: JobContext, voice: VoiceAdapter, seconds: float) -> None:
    try:
        from studio import usage
    except ImportError:  # usage ledger not installed
        return
    with tenant_session(ctx.company_id) as db:
        usage.record(db, company_id=ctx.company_id, source="generation", provider=f"voice:{voice.name}",
                     model=voice.voice_key(), cost_usd=0, gpu_seconds=round(seconds, 3),
                     project_id=ctx.project_id, user_id=ctx.job.created_by,
                     ref_kind=KIND, ref_id=str(ctx.id))


@handler(KIND, pool="gen", max_attempts=2, input_model=VoiceInput)
def voice_reading(ctx: JobContext) -> dict:
    args = VoiceInput(**ctx.input)
    texts = [t.strip()[:MAX_CHARS] for t in args.texts]
    voice = get_voice()
    if not voice.server:
        raise RuntimeError("no voice server is configured; the browser reads this document")
    vkey = voice.voice_key()
    keys = [cache_key(vkey, t) for t in texts]
    with tenant_session(ctx.company_id) as db:
        have = cached(db, ctx.company_id, keys)
    ready = [i for i, k in enumerate(keys) if k in have]
    ctx.progress(f"{len(ready)} of {len(texts)} paragraphs already voiced", total=len(texts), ready=ready)
    for i in ready:
        url, _ = signing.sign(have[keys[i]])
        queue.emit(ctx.job, "voiced", {"index": i, "url": url, "cached": True})

    # Paragraphs with the same text are voiced once.
    todo = [i for i in reading_order(len(texts), args.start) if keys[i] not in have and texts[i]]
    done: dict[str, uuid.UUID] = dict(have)
    voiced_seconds, voiced_count = 0.0, 0
    batch = BATCH
    try:
        while todo:
            ctx.check()
            chunk: list[int] = []
            for i in todo:
                if keys[i] not in {keys[j] for j in chunk}:
                    chunk.append(i)
                if len(chunk) == batch:
                    break
            try:
                wavs = voice.speak([texts[i] for i in chunk])
            except GpuFull:
                if batch > 1:
                    batch //= 2  # the card is shared with image generation: ask for less
                    continue
                ctx.progress("The voice server's GPU is busy, waiting", total=len(texts))
                end = time.monotonic() + GPU_WAIT_SECONDS
                while time.monotonic() < end:
                    ctx.check()
                    time.sleep(0.5)
                continue
            for i, wav in zip(chunk, wavs):
                asset_id, secs = _store_clip(ctx, voice, keys[i], texts[i], wav)
                done[keys[i]] = asset_id
                voiced_seconds += secs
                voiced_count += 1
            ctx.check()
            for i in [j for j in todo if keys[j] in done]:
                url, _ = signing.sign(done[keys[i]])
                queue.emit(ctx.job, "voiced", {"index": i, "url": url, "cached": False})
            todo = [i for i in todo if keys[i] not in done]
    finally:
        if voiced_seconds:
            _record_usage(ctx, voice, voiced_seconds)
    return {"total": len(texts), "cached": len(ready), "voiced": voiced_count,
            "seconds": round(voiced_seconds, 3)}
