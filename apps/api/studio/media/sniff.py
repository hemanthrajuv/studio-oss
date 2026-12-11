# SPDX-License-Identifier: AGPL-3.0-or-later
"""Decide a file's type from its bytes, never from its name or the browser's claim.

Allowed: png, jpeg, webp, gif, mp4, mov, webm, wav, mp3, flac, pdf, plain text, json.
A filename extension, when given, must agree with the bytes (photo.png full of HTML is refused).
"""
from __future__ import annotations

import json
import pathlib

SNIFF_BYTES = 4096
TEXT_CONTROLS = {0x09, 0x0A, 0x0C, 0x0D, 0x1B}  # tab, newline, form feed, return, escape

# extension -> the type its bytes must sniff as
EXTENSIONS = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
    ".webm": "video/webm", ".wav": "audio/wav", ".mp3": "audio/mpeg", ".flac": "audio/flac",
    ".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/plain", ".fountain": "text/plain",
    ".srt": "text/plain", ".json": "application/json",
}
ALLOWED = set(EXTENSIONS.values())
MARKUP = (b"<!doctype", b"<html", b"<head", b"<body", b"<script", b"<svg", b"<?xml", b"<iframe",
          b"<object", b"<embed", b"<meta", b"<link", b"<style", b"<img", b"<a ")


def sniff(head: bytes, complete: bool = False) -> str | None:
    """The type of a file whose first bytes are `head` (complete=True if head is the whole file)."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head[4:8] == b"ftyp":
        return "video/quicktime" if head[8:12] == b"qt  " else "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "audio/mpeg"
    if head.startswith(b"fLaC"):
        return "audio/flac"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if _is_text(head, complete):
        lowered = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
        if any(m in lowered for m in MARKUP):
            return "text/html"  # never served as an upload
        return "text/plain"
    return None


def _is_text(head: bytes, complete: bool) -> bool:
    if not head or any(b < 0x20 and b not in TEXT_CONTROLS or b == 0x7F for b in head):
        return False  # binary (NUL, ELF's \x7f, other control bytes)
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as e:
        # a multi-byte character cut off by the sample boundary is still text
        if complete or e.start < len(head) - 3:
            return False
    return True


def decide(filename: str, head: bytes, complete: bool, read_all=None) -> str | None:
    """The stored content type, or None when the file must be refused.

    `read_all` returns the whole file; it is only called to confirm a .json file parses.
    """
    kind = sniff(head, complete)
    if kind is None or kind == "text/html":
        return None
    ext = pathlib.PurePosixPath(filename or "").suffix.lower()
    if ext:
        expected = EXTENSIONS.get(ext)
        if expected is None:
            return None
        if expected == "application/json":
            if kind != "text/plain" or read_all is None:
                return None
            try:
                json.loads(read_all())
            except ValueError:
                return None
            return "application/json"
        if expected != kind:
            return None
    return kind if kind in ALLOWED else None
