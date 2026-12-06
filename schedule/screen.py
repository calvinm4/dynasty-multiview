"""Shared helpers: talk to rp_server.py and read text from a frame.

Text is read on this Mac with Apple's Vision framework (ocrmac). No model calls.
"""
from __future__ import annotations

import io
import re
import urllib.request
from pathlib import Path

from ocrmac import ocrmac
from PIL import Image

BASE = "http://127.0.0.1:8793"
TOKEN_FILE = Path.home() / ".pyremoteplay" / "rp_server.token"

DATE_RE = re.compile(r"(Sun|Mon|Tue|Wed|Thu|Fri|Sat),?\s*([A-Z][a-z]{2})\s*(\d{1,2})")
TIME_RE = re.compile(r"(\d{1,2})[:.](\d{2})\s*([AP])M", re.I)


def _req(path: str, method: str = "GET") -> bytes:
    r = urllib.request.Request(BASE + path, method=method, headers={"X-RP-Token": TOKEN_FILE.read_text().strip()})
    with urllib.request.urlopen(r, timeout=60) as resp:
        return resp.read()


def frame() -> Image.Image:
    return Image.open(io.BytesIO(_req("/frame"))).convert("RGB")


def press(button: str, n: int = 1, gap: float = 0.3) -> None:
    _req(f"/press?b={button}&n={n}&gap={gap}", "POST")


def ocr(im: Image.Image) -> list[tuple[str, float, float, float, float]]:
    """Text boxes as (text, x0, y0, x1, y1), fractions of the frame with y from the top."""
    out = []
    for text, _conf, (x, y, w, h) in ocrmac.OCR(im, recognition_level="accurate", language_preference=["en-US"]).recognize():
        out.append((text.strip(), x, 1 - y - h, x + w, 1 - y))
    return out


def key(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.upper())
