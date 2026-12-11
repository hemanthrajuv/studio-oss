# SPDX-License-Identifier: AGPL-3.0-or-later
"""Generated audio for beat-grid tests: click tracks and a sustained tone, never real music."""
from __future__ import annotations

import io

import numpy as np
import soundfile as sf

SR = 22050


def click_track(bpm: float = 120.0, beats_per_bar: int = 4, bars: int = 12, lead_in: float = 0.5,
                tone: tuple[float, float, float] | None = None, sr: int = SR) -> np.ndarray:
    """A click on every beat; the first beat of each bar is louder and lower (an accent).
    `tone` = (start_s, end_s, hz) adds a sustained, vibrato tone (a stand-in for a voice)."""
    period = 60.0 / bpm
    n_beats = bars * beats_per_bar
    total = lead_in + n_beats * period + 1.0
    y = np.zeros(int(total * sr), dtype=np.float32)
    t = np.arange(int(0.03 * sr)) / sr
    env = np.exp(-t * 120)
    accent = (0.9 * np.sin(2 * np.pi * 150 * t) + 0.3 * np.sin(2 * np.pi * 1000 * t)) * env
    plain = 0.35 * np.sin(2 * np.pi * 1600 * t) * env
    for i in range(n_beats):
        start = int((lead_in + i * period) * sr)
        click = accent if i % beats_per_bar == 0 else plain
        y[start:start + len(click)] += click.astype(np.float32)
    if tone:
        a, b, hz = tone
        idx = np.arange(int(a * sr), int(b * sr))
        tt = idx / sr
        vib = 6 * np.sin(2 * np.pi * 5 * tt)
        y[idx] += (0.25 * np.sin(2 * np.pi * (hz * tt + vib / 5)) + 0.08 * np.sin(4 * np.pi * hz * tt)).astype(np.float32)
    return y


def wav_bytes(y: np.ndarray, sr: int = SR) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, y, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()
