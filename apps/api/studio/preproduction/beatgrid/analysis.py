# SPDX-License-Identifier: AGPL-3.0-or-later
"""Measure a song: tempo, beats, downbeats, bars and vocal regions.

- Tempo and beats: librosa's beat tracker; the reported tempo is 60 / the median beat interval (the
  tracker's own tempo estimate is kept in `analysed_with`).
- Downbeats: for a bar of N beats (4 for 4/4, 3 for 3/4) each of the N phases is scored by the summed
  low-frequency onset strength at its beats; the strongest phase is the first beat of the bar.
- Vocal regions: from a demucs vocal stem when demucs is installed (`vocal_method="stem"`), otherwise
  an estimate (`"estimate"`): energy of the harmonic part of the signal in the 300–3400 Hz voice band,
  thresholded, smoothed and kept as regions of at least one second.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import pathlib
import shutil
import subprocess
import sys
import tempfile

import numpy as np

SR = 22050
HOP = 256
FINE_HOP = 64
VOICE_BAND = (300.0, 3400.0)
MIN_REGION_S = 1.0


class AnalysisError(Exception):
    pass


@dataclasses.dataclass
class Analysis:
    tempo_bpm: float
    time_signature: str
    beats: list[float]
    downbeats: list[float]
    bar_count: int
    duration_s: float
    vocal_regions: list[dict]
    vocal_method: str
    analysed_with: dict

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


def demucs_available() -> bool:
    return importlib.util.find_spec("demucs") is not None


def _load(path: str | pathlib.Path):
    import librosa
    try:
        y, sr = librosa.load(str(path), sr=SR, mono=True)
    except Exception as e:  # soundfile/audioread raise many types for unreadable files
        raise AnalysisError("the file could not be read as audio") from e
    if y.size < SR:  # under a second
        raise AnalysisError("the track is too short to analyse")
    return y, sr


def _refine(y: np.ndarray, sr: int, times: np.ndarray) -> np.ndarray:
    """Move each tracked beat onto the nearest sharp onset within 70 ms, found at a finer hop, so
    beat times are not quantised to the tracker's frames."""
    import librosa
    onsets = librosa.onset.onset_detect(y=y, sr=sr, hop_length=FINE_HOP, backtrack=True, units="time")
    if len(onsets) == 0:
        return times
    idx = np.clip(np.searchsorted(onsets, times), 1, len(onsets) - 1)
    left, right = onsets[idx - 1], onsets[idx]
    nearest = np.where(np.abs(times - left) <= np.abs(right - times), left, right)
    return np.where(np.abs(nearest - times) <= 0.07, nearest, times)


def _tempo(times: np.ndarray) -> float:
    """60 / the beat period, fitted over the steady beats (intervals within 25% of the median)."""
    d = np.diff(times)
    med = float(np.median(d))
    steady = np.abs(d - med) <= 0.25 * med
    if steady.sum() < 3:
        return 60.0 / med
    # fit time = a + period * beat_index across the steady run, counting skipped beats
    idx = np.concatenate([[0], np.cumsum(np.maximum(1, np.round(d / med)))])
    keep = np.concatenate([[True], steady]) & np.concatenate([steady, [True]])
    period = np.polyfit(idx[keep], times[keep], 1)[0]
    return 60.0 / float(period)


def beats_and_tempo(y: np.ndarray, sr: int) -> tuple[float, list[float], float]:
    import librosa
    tracker_tempo, frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=HOP)
    times = librosa.frames_to_time(frames, sr=sr, hop_length=HOP)
    if len(times) < 4:
        raise AnalysisError("no steady beat was found in the track")
    times = np.sort(_refine(y, sr, times))
    return _tempo(times), [round(float(t), 4) for t in times], float(np.atleast_1d(tracker_tempo)[0])


def downbeats(y: np.ndarray, sr: int, beats: list[float], beats_per_bar: int) -> tuple[list[float], int]:
    """(downbeat times, the phase chosen)."""
    import librosa
    mel = librosa.feature.melspectrogram(y=y, sr=sr, hop_length=HOP, n_mels=64, fmax=500.0)
    strength = librosa.onset.onset_strength(S=librosa.power_to_db(mel), sr=sr, hop_length=HOP)
    frames = librosa.time_to_frames(np.array(beats), sr=sr, hop_length=HOP)
    frames = np.clip(frames, 0, len(strength) - 1)
    # the strongest value close to each beat (beat times can sit a frame or two off the onset)
    at_beat = np.array([strength[max(0, f - 2):f + 3].max() for f in frames])
    scores = [float(at_beat[p::beats_per_bar].mean()) for p in range(beats_per_bar)]
    phase = int(np.argmax(scores))
    return beats[phase::beats_per_bar], phase


def _regions(active: np.ndarray, times: np.ndarray, min_len: float = MIN_REGION_S) -> list[dict]:
    out, start = [], None
    for i, on in enumerate(active):
        if on and start is None:
            start = times[i]
        elif not on and start is not None:
            if times[i] - start >= min_len:
                out.append({"start": round(float(start), 2), "end": round(float(times[i]), 2)})
            start = None
    if start is not None and times[-1] - start >= min_len:
        out.append({"start": round(float(start), 2), "end": round(float(times[-1]), 2)})
    return out


def vocal_estimate(y: np.ndarray, sr: int) -> list[dict]:
    import librosa
    import scipy.ndimage
    harmonic = librosa.effects.harmonic(y, margin=4.0)
    spec = np.abs(librosa.stft(harmonic, hop_length=HOP)) ** 2
    freqs = librosa.fft_frequencies(sr=sr)
    band = spec[(freqs >= VOICE_BAND[0]) & (freqs <= VOICE_BAND[1])].sum(axis=0)
    total = spec.sum(axis=0) + 1e-12
    full = np.abs(librosa.stft(y, hop_length=HOP)) ** 2
    loud = full.sum(axis=0)
    floor = np.percentile(loud, 95) * 1e-3
    ratio = band / (full.sum(axis=0) + 1e-12)
    active = (ratio > 0.25) & (band / total > 0.5) & (loud > floor)
    win = max(1, int(0.5 * sr / HOP))
    active = scipy.ndimage.median_filter(active.astype(np.uint8), size=win) > 0
    times = librosa.frames_to_time(np.arange(len(active)), sr=sr, hop_length=HOP)
    return _regions(active, times)


def vocal_stem(path: str | pathlib.Path) -> list[dict]:
    """Vocal regions from a demucs vocal stem (only when demucs is installed)."""
    import librosa
    out = pathlib.Path(tempfile.mkdtemp(prefix="studio-demucs-"))
    try:
        subprocess.run([sys.executable, "-m", "demucs", "--two-stems=vocals", "-o", str(out), str(path)],
                       check=True, capture_output=True, timeout=1800)
        stem = next(out.rglob("vocals.wav"))
        v, sr = librosa.load(str(stem), sr=SR, mono=True)
        rms = librosa.feature.rms(y=v, hop_length=HOP)[0]
        active = rms > max(np.percentile(rms, 95) * 0.1, 1e-4)
        times = librosa.frames_to_time(np.arange(len(active)), sr=sr, hop_length=HOP)
        return _regions(active, times)
    finally:
        shutil.rmtree(out, ignore_errors=True)


def analyse(path: str | pathlib.Path, beats_per_bar: int = 4, use_stems: bool | None = None) -> Analysis:
    import librosa
    if beats_per_bar not in (3, 4):
        raise AnalysisError("time signature must be 3/4 or 4/4")
    y, sr = _load(path)
    tempo, beats, tracker_tempo = beats_and_tempo(y, sr)
    downs, phase = downbeats(y, sr, beats, beats_per_bar)
    use_stems = demucs_available() if use_stems is None else use_stems
    method, regions = "estimate", None
    if use_stems:
        try:
            regions, method = vocal_stem(path), "stem"
        except Exception:  # separation failing must not lose the analysis
            regions = None
    if regions is None:
        regions, method = vocal_estimate(y, sr), "estimate"
    return Analysis(
        tempo_bpm=round(tempo, 2), time_signature=f"{beats_per_bar}/4", beats=beats, downbeats=downs,
        bar_count=len(downs), duration_s=round(float(len(y) / sr), 3), vocal_regions=regions,
        vocal_method=method,
        analysed_with={"librosa": librosa.__version__, "tracker_tempo": round(tracker_tempo, 2),
                       "bar_phase": phase, "sample_rate": sr, "hop": HOP,
                       "demucs": demucs_available()})
