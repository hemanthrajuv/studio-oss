# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fixture clips for salvage tests, made with ffmpeg's test sources (no binary files in the repo)."""
from __future__ import annotations

import hashlib
import pathlib
import shutil
import subprocess

import pytest

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                  reason="ffmpeg is not installed")


def make_clip(path: pathlib.Path, seconds: float = 4.0, fps: int = 25, size: str = "320x180") -> pathlib.Path:
    """Black frames with a white bar on the left quarter: a flip moves it to the right."""
    w, h = (int(x) for x in size.split("x"))
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", f"color=c=black:s={size}:r={fps}:d={seconds}",
                    "-vf", f"drawbox=x=0:y=0:w={w // 4}:h={h}:color=white:t=fill",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def gray_frame(path: pathlib.Path, index: int = 0) -> tuple[int, int, bytes]:
    """One frame of a clip (or a PNG) as 8-bit gray rows."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "csv=p=0", str(path)],
                         capture_output=True, check=True).stdout.decode().strip().split(",")
    w, h = int(out[0]), int(out[1])
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path),
                          "-vf", f"select=eq(n\\,{index})", "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    return w, h, raw


def side_means(path: pathlib.Path, index: int = 0) -> tuple[float, float]:
    """Mean brightness of the left and right quarter of a frame."""
    w, h, raw = gray_frame(path, index)
    q = w // 4
    left = right = 0
    for y in range(h):
        row = raw[y * w:(y + 1) * w]
        left += sum(row[:q])
        right += sum(row[w - q:])
    n = q * h
    return left / n, right / n


def sha(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
