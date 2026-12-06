"""Read the poll from the dynasty Top 25 Rankings screen.

Start with the game on EA SPORTS Network > Top 25 and rp_server.py running.
The script presses only D-pad up and down (scroll). It checks before every press
that the Top 25 Rankings screen is showing, and stops if it is not.

Text is read on this Mac with Apple's Vision framework. No model calls.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from pathlib import Path

from screen import frame, ocr, press
from week import clean_team

ROW0_Y, ROW_H, ROWS = 0.302, 0.0517, 12
COL = {"rank": (0.035, 0.09), "lw": (0.09, 0.15), "name": (0.15, 0.30), "wl": (0.30, 0.355),
       "pts": (0.355, 0.41), "last": (0.41, 0.60), "next": (0.60, 0.73)}


def on_top25_screen(boxes) -> bool:
    top = " ".join(t.upper() for t, _, y0, _, _ in boxes if y0 < 0.10)
    head = " ".join(t.upper() for t, _, y0, _, y1 in boxes if 0.22 < (y0 + y1) / 2 < 0.275)
    return "TOP 25" in top and "RANK" in head and "PTS" in head


def poll_name(boxes) -> str:
    bar = sorted((x0, t) for t, x0, y0, x1, y1 in boxes if 0.165 < (y0 + y1) / 2 < 0.215 and 0.06 < x0 < 0.25)
    return " ".join(t for _, t in bar if t.upper() not in ("L2", "12")).strip()


def number(text: str) -> int | None:
    digits = re.sub(r"[^0-9]", "", text.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1"))
    return int(digits) if digits else None


def parse_rows(boxes) -> list[dict]:
    rows: dict[int, dict[str, list]] = {}
    for t, bx0, by0, bx1, by1 in boxes:
        yc = (by0 + by1) / 2
        k = round((yc - ROW0_Y) / ROW_H)
        if not 0 <= k < ROWS or abs(yc - (ROW0_Y + k * ROW_H)) > ROW_H * 0.45:
            continue
        for col, (c0, c1) in COL.items():
            if c0 <= bx0 < c1:
                rows.setdefault(k, {}).setdefault(col, []).append((bx0, t))
    out = []
    for k in sorted(rows):
        cell = {c: " ".join(t for _, t in sorted(v)).strip() for c, v in rows[k].items()}
        if "name" not in rows[k]:
            continue
        rank = number(cell.get("rank", ""))
        name = sorted(rows[k]["name"])[-1][1]
        votes = re.search(r"\((\d+)\)\s*$", name)
        team, _ = clean_team(re.sub(r"\s*\(\d+\)\s*$", "", name))
        row = {"k": k, "rank": rank, "team": team}
        lw = number(cell.get("lw", "")) if re.search(r"\d", cell.get("lw", "")) else None
        if lw:
            row["lw"] = lw
        if votes:
            row["votes"] = int(votes.group(1))
        wl = re.search(r"(\d{1,2})\s*-\s*(\d{1,2})", cell.get("wl", "").replace("O", "0"))
        if wl:
            row["record"] = f"{int(wl.group(1))}-{int(wl.group(2))}"
        pts = number(cell.get("pts", ""))
        if pts is not None:
            row["pts"] = pts
        for f in ("last", "next"):
            if cell.get(f) and re.search(r"[A-Za-z0-9]", cell[f]):
                row[f] = cell[f]
        out.append(row)
    # A lone digit in the rank column is sometimes not read. The rows are consecutive ranks,
    # so take each row's rank from its position and the ranks that were read.
    offs = Counter(r["rank"] - r["k"] for r in out if r["rank"])
    if not offs:
        return []
    off = offs.most_common(1)[0][0]
    for r in out:
        r["rank"] = r.pop("k") + off
    return [r for r in out if 1 <= r["rank"] <= 25]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--frames", help="folder to keep the captured frames")
    args = ap.parse_args()
    frames = Path(args.frames) if args.frames else None
    if frames:
        frames.mkdir(parents=True, exist_ok=True)

    for _ in range(2):                           # highlight to the first row
        if not on_top25_screen(ocr(frame())):
            raise SystemExit("not on the Top 25 Rankings screen; stopped without pressing")
        press("up", 15, 0.1)
    time.sleep(0.9)

    teams: dict[int, dict] = {}
    poll = ""
    for page in range(6):
        im = frame()
        boxes = ocr(im)
        if not on_top25_screen(boxes):
            raise SystemExit("not on the Top 25 Rankings screen; stopped without pressing")
        poll = poll or poll_name(boxes)
        if frames:
            im.save(frames / f"top25_{page}.jpg", quality=88)
        new = 0
        for row in parse_rows(boxes):
            if row["rank"] not in teams:
                teams[row["rank"]] = row
                new += 1
        if len(teams) >= 25 or (page and not new):
            break
        press("down", 10, 0.2)
        time.sleep(0.9)
    missing = [r for r in range(1, 26) if r not in teams]
    Path(args.out).write_text(json.dumps({"captured": int(time.time()), "poll": poll,
                                          "teams": [teams[r] for r in sorted(teams)]}, indent=1))
    print(f"poll: {poll!r} | teams read: {len(teams)} | missing ranks: {missing or 'none'}", flush=True)


if __name__ == "__main__":
    main()
