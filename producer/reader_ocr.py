"""Read the CFB score bug with Apple's Vision text reader. Free, on this Mac, about 0.2 s a frame.

Text comes from the text reader. The direction of the tiny triangle beside the ball
position, and a lone 0 score, come from pixel shapes.
"""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw

# The whole score bug, as fractions of the frame: left, top, right, bottom.
BUG_BOX = (0.19, 0.845, 0.81, 0.95)

# The center box of the bug, as fractions of the frame.
CENTER_BOX = (0.385, 0.845, 0.615, 0.95)
CENTER_W = 1080
# Inside the center box (fractions of it): the two corners that can hold the ball position.
CORNERS = {"away": (0.20, 0.08, 0.40, 0.36), "home": (0.60, 0.08, 0.80, 0.36)}
# The two score cells, as fractions of the frame.
SCORE_CELL = {"away": (0.386, 0.858, 0.436, 0.94), "home": (0.564, 0.858, 0.614, 0.94)}

# "2nd & Goal". The ordinal's digit is often misread ("and & Goal"), so the suffix decides the down.
DOWN_RE = re.compile(r"\b[0-9a-z]?(st|nd|rd|th)\s*[&8s$]\s*(\d{1,2}|goal|inches)\b", re.I)
DOWN_OF = {"st": 1, "nd": 2, "rd": 3, "th": 4}
CLOCK_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\b")
QUARTER_RE = re.compile(r"^(1st|2nd|3rd|4th|OT)$", re.I)
EMPTY = {k: None for k in ("away_team", "away_rank", "away_score", "home_team", "home_rank", "home_score",
                           "quarter", "clock", "down", "distance", "ball_on", "ball_arrow", "possession")}


def _ocr(im: Image.Image) -> list[tuple[str, float, float, float, float]]:
    """Text boxes as (text, x0, y0, x1, y1): fractions of the image, y from the top."""
    from ocrmac import ocrmac
    out = []
    for text, _conf, (x, y, w, h) in ocrmac.OCR(im, recognition_level="accurate", language_preference=["en-US"]).recognize():
        out.append((text.strip(), x, 1 - y - h, x + w, 1 - y))
    return out


def _crop(im: Image.Image, box, width: int) -> Image.Image:
    w, h = im.size
    c = im.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    return c.resize((width, round(c.height * width / c.width)), Image.LANCZOS)


def _team(text: str) -> tuple[str | None, int | None]:
    """Team name and ranking from the text of a name cell."""
    text = re.sub(r"[^A-Za-z0-9&' .-]", " ", text).strip()
    rank = None
    m = re.match(r"(\d{1,2})\s+(.+)", text)
    if m:
        rank, text = int(m.group(1)), m.group(2)
    words = text.split()
    # Names are in capitals. A leading single letter or lower-case word is a logo or a misread ranking.
    while len(words) > 1 and (len(words[0]) == 1 or words[0].islower()):
        words = words[1:]
    name = " ".join(words)
    return (name if len(re.sub(r"[^A-Za-z]", "", name)) >= 2 else None), rank


def _dark_columns(im: Image.Image):
    """Dark-on-light glyph mask of a small crop: (mask rows, width, height), or None when flat."""
    g = im.convert("L")
    w, h = g.size
    data = sorted(g.getdata())
    lo, light = data[len(data) // 50], data[len(data) * 3 // 4]      # darkest glyph tone, box tone
    if light - lo < 40:
        return None
    cut = lo + (light - lo) * 0.5
    px = g.load()
    rows = [[px[x, y] < cut for x in range(w)] for y in range(h)]
    # A row that is dark almost all the way across is the edge of the box, not a glyph.
    rows = [r if sum(r) < 0.7 * w else [False] * w for r in rows]
    return rows, w, h


def _ball_glyphs(crop: Image.Image) -> tuple[str | None, str | None, int]:
    """From a tight crop of the ball position ("12" and a triangle, in either order):
    which end holds the triangle ("first" or "last"), where it points ("up" or "down"),
    and how many digits the number has.

    The triangle is shorter than the digits. It is wider at the bottom when it points up.
    The text reader sometimes reads the triangle as a digit, so the digit count comes from the width.
    """
    m = _dark_columns(crop)
    if not m:
        return None, None, 0
    dark, w, h = m
    cols = [sum(dark[y][x] for y in range(h)) for x in range(w)]
    runs, start = [], None
    for x in range(w + 1):
        on = x < w and cols[x] > 0
        if on and start is None:
            start = x
        elif not on and start is not None:
            if x - start >= 3:
                runs.append((start, x))
            start = None
    if len(runs) < 2:
        return None, None, 0

    def rows_of(run):
        rows = [(y, sum(dark[y][run[0]:run[1]])) for y in range(h)]
        return [(y, n) for y, n in rows if n > 0]

    first, last = rows_of(runs[0]), rows_of(runs[-1])
    if not first or not last:
        return None, None, 0
    tall = max(len(rows_of(r)) for r in runs)
    hf, hl = len(first), len(last)
    if min(hf, hl) > tall * 0.85:                # both ends are as tall as a digit: no triangle seen
        return None, None, 0
    where, rows = ("first", first) if hf < hl else ("last", last)
    number = runs[1:] if where == "first" else runs[:-1]
    digits = 1 if number[-1][1] - number[0][0] < 1.1 * tall else 2
    third = max(1, len(rows) // 3)
    top = sum(n for _, n in rows[:third]) / third
    bottom = sum(n for _, n in rows[-third:]) / third
    if abs(top - bottom) < 0.25 * max(top, bottom):
        return where, None, digits
    return where, ("up" if bottom > top else "down"), digits


def _is_zero(cell: Image.Image) -> bool:
    """True when a score cell holds one bright ring: the digit 0, which the text reader skips."""
    g = cell.convert("L")
    w, h = g.size
    data = sorted(g.getdata())
    dark, hi = data[len(data) // 2], data[-max(1, len(data) // 100)]
    if hi - dark < 70:
        return False
    cut = dark + (hi - dark) * 0.6
    bright = Image.eval(g, lambda v: 255 if v >= cut else 0)
    # Keep the tallest band of rows with bright pixels: the digit. A small mark sits under it.
    px = bright.load()
    lit = [any(px[x, y] for x in range(w)) for y in range(h)]
    bands, start = [], None
    for y in range(h + 1):
        on = y < h and lit[y]
        if on and start is None:
            start = y
        elif not on and start is not None:
            bands.append((start, y))
            start = None
    if not bands:
        return False
    y0, y1 = max(bands, key=lambda b: b[1] - b[0])
    bright = bright.crop((0, y0, w, y1))
    g, h = bright, y1 - y0
    box = bright.getbbox()
    if not box:
        return False
    bw, bh = box[2] - box[0], box[3] - box[1]
    if not (bh >= 0.3 * cell.height and 0.45 <= bw / bh <= 1.0):
        return False
    # Fill the outside of the glyph from the border. What stays unfilled and dark is a hole.
    work = Image.new("L", (w + 2, h + 2), 0)
    work.paste(bright, (1, 1))
    ImageDraw.floodfill(work, (0, 0), 128)
    holes = Image.eval(work, lambda v: 255 if v == 0 else 0)
    hb = holes.getbbox()
    if not hb:
        return False
    hole_h, hole_cy = hb[3] - hb[1], (hb[1] + hb[3]) / 2 - 1
    glyph_cy = (box[1] + box[3]) / 2
    area = sum(1 for v in holes.getdata() if v) / (bw * bh)
    return hole_h >= 0.5 * bh and abs(hole_cy - glyph_cy) <= 0.1 * bh and area >= 0.12


def read_ocr(frame_path: Path) -> dict:
    im = Image.open(frame_path).convert("RGB")
    state = {"bug_visible": False, **EMPTY}

    # ---- wide pass: team names and scores -----------------------------------
    bug = _ocr(_crop(im, BUG_BOX, 1500))
    names = {"away": [], "home": []}
    for text, x0, y0, x1, y1 in bug:
        yc = (y0 + y1) / 2
        if re.fullmatch(r"\d{1,2}\s*-\s*\d{0,2}", text) or not re.search(r"[A-Za-z]{2}", text):
            continue                                        # a record under the name, or no letters
        if 0.10 <= x0 < 0.31 and yc < 0.75:
            names["away"].append((x0, text))
        elif 0.64 <= x0 < 0.88 and yc < 0.75:
            names["home"].append((x0, text))
    for side in ("away", "home"):
        if names[side]:
            state[f"{side}_team"], state[f"{side}_rank"] = _team(" ".join(t for _, t in sorted(names[side])))
    for text, x0, y0, x1, y1 in bug:
        if not re.fullmatch(r"\d{1,3}", text) or (y1 - y0) < 0.30:      # scores are the tall digits
            continue
        xc = (x0 + x1) / 2
        if 0.30 <= xc < 0.385:
            state["away_score"] = int(text)
        elif 0.615 <= xc < 0.70:
            state["home_score"] = int(text)

    # ---- center pass: quarter, clock, down and distance, ball position ------
    center_im = _crop(im, CENTER_BOX, CENTER_W)
    center = _ocr(center_im)
    for text, x0, y0, x1, y1 in center:
        xc, yc = (x0 + x1) / 2, (y0 + y1) / 2
        d = DOWN_RE.search(text)
        if d and yc > 0.55:
            state["down"] = DOWN_OF[d.group(1).lower()]
            dist = d.group(2)
            state["distance"] = dist.capitalize() if dist.isalpha() else str(int(dist))
            continue
        q = text.replace(" ", "")
        if QUARTER_RE.match(q) and xc < 0.40 and 0.25 < yc < 0.65:
            state["quarter"] = "OT" if q.upper() == "OT" else q.lower()
            continue
        c = CLOCK_RE.search(text)
        if c and 0.35 < xc < 0.70 and 0.25 < yc < 0.65 and int(c.group(2)) < 60:
            state["clock"] = f"{int(c.group(1))}:{c.group(2)}"
    # Ball position: small print in a top corner. Left corner = away has the ball.
    w, h = center_im.size
    for side, (cx0, cy0, cx1, cy1) in CORNERS.items():
        boxes = sorted(
            (x0, y0, x1, y1, text) for text, x0, y0, x1, y1 in center
            if cx0 <= (x0 + x1) / 2 <= cx1 and cy0 <= (y0 + y1) / 2 <= cy1 and (y1 - y0) <= 0.26
        )
        if not boxes:
            continue
        # The number and its triangle may come back as one text box or two.
        x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        crop = center_im.crop((int((x0 - 0.006) * w), int((y0 - 0.015) * h), int((x1 + 0.006) * w), int((y1 + 0.015) * h)))
        where, arrow, n = _ball_glyphs(crop)
        digits = re.sub(r"[^0-9]", "", "".join(b[4] for b in boxes).replace("O", "0"))
        if where is None or not digits:
            continue                                  # no triangle seen: do not trust the number
        if len(digits) > n:                           # the triangle was read as a digit: drop it
            digits = digits[-n:] if where == "first" else digits[:n]
        if len(digits) != n or not 1 <= int(digits) <= 50:
            continue
        state["ball_on"], state["ball_arrow"], state["possession"] = int(digits), arrow, side
        break

    # A lone 0 is not read as text: look for its shape in an empty score cell.
    for side, box in SCORE_CELL.items():
        if state[f"{side}_score"] is None and _is_zero(_crop(im, box, 220)):
            state[f"{side}_score"] = 0

    ok = state["away_team"] and state["home_team"] and state["away_score"] is not None and state["home_score"] is not None
    if not ok:
        return {"bug_visible": False, **EMPTY}
    state["bug_visible"] = True
    return state


if __name__ == "__main__":
    import json
    import sys
    import time

    for p in sys.argv[1:]:
        t0 = time.time()
        s = read_ocr(Path(p))
        print(f"{Path(p).name:26s} {time.time() - t0:.2f}s {json.dumps(s)}")
