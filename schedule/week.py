"""Read the games from the dynasty Scores / Schedules screen.

Start with the game on EA SPORTS Network > Scores / Schedules, the filter on
NATIONAL, and rp_server.py running. One week by default; --season reads every
week from the one on screen to the last.

The script presses only D-pad up and down (scroll) and L2 (next week). It checks
before every press that the Scores / Schedules screen is showing, and stops if
it is not. Nothing on that screen changes the league.

Text is read on this Mac with Apple's Vision framework. No model calls.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from screen import DATE_RE, TIME_RE, frame, key, ocr, press

ROW0_Y, ROW_H, ROWS = 0.302, 0.0517, 12
COL = {"away": (0.04, 0.20), "at": (0.20, 0.235), "home": (0.235, 0.395),
       "date": (0.395, 0.485), "time": (0.485, 0.61), "play": (0.655, 0.70)}
SCORE_RE = re.compile(r"([A-Z&']{2,5})\s*(\d{1,3})\s*,\s*([A-Z&']{2,5})\s*(\d{1,3})")


def on_scores_screen(boxes) -> bool:
    # The table header is not drawn when a filter has no games, so check the title and the week bar.
    top = " ".join(t.upper() for t, _, y0, _, _ in boxes if y0 < 0.10)
    bar = " ".join(t.upper() for t, x0, y0, _, y1 in boxes if 0.165 < (y0 + y1) / 2 < 0.215 and x0 < 0.25)
    return "SCORES" in top and "SCHEDULES" in top and "WEEK" in bar


def header(boxes) -> tuple[str, str]:
    """(week label, filter label) from the bar above the table."""
    bar = sorted((x0, t) for t, x0, y0, x1, y1 in boxes if 0.165 < (y0 + y1) / 2 < 0.215)
    week = next((t for x, t in bar if x < 0.25 and "WEEK" in t.upper()), "")
    filt = next((t for x, t in reversed(bar) if 0.5 < x < 0.70 and t.upper() not in ("R2", "RZ")), "")
    return week, filt


def clean_team(text: str) -> tuple[str, int | None]:
    """Team name and ranking from a cell. Drops text read from the logo left of the name."""
    text = re.split(r"[^A-Za-z0-9 &'().-]", text)[-1].strip()
    m = re.search(r"(?:^|\s)(\d{1,2})\s+([A-Z].*)$", text)
    rank = None
    if m:
        text, rank = m.group(2).strip(), int(m.group(1))
    # Logo lettering read as a word before an all-capitals name: "TNLY UNLV" -> "UNLV".
    parts = text.split()
    if len(parts) == 2 and all(re.fullmatch(r"[A-Z]{2,5}", x) for x in parts):
        text = parts[1]
    return text, rank


def is_abbr(abbr: str, name: str) -> bool:
    """True when the letters of `abbr` appear in order in `name` (TLSA in Tulsa, ZONA in Arizona)."""
    it = iter(key(name))
    return all(ch in it for ch in key(abbr))


def abbr_score(abbr: str, name: str) -> int:
    """How well a scoreboard abbreviation fits a team name. KSU fits Kansas State better than Kansas."""
    a, initials = key(abbr), "".join(w[0] for w in re.findall(r"[A-Za-z]+", name)).upper()
    if a == initials or a == initials + "U" or (a.endswith("U") and a[:-1] == initials):
        return 3
    if is_abbr(a, name):
        return 2
    return 1 if is_abbr(a.replace("U", ""), name) else 0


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
        cells = rows[k]
        if "away" not in cells or "home" not in cells:
            continue
        away, away_rank = clean_team(sorted(cells["away"])[-1][1])
        home, home_rank = clean_team(sorted(cells["home"])[-1][1])
        if not away or not home:
            continue
        g = {"away": away, "home": home}
        if away_rank:
            g["away_rank"] = away_rank
        if home_rank:
            g["home_rank"] = home_rank
        d = DATE_RE.search(" ".join(t for _, t in sorted(cells.get("date", []))))
        if d:
            g["date"] = f"{d.group(1)}, {d.group(2)} {int(d.group(3))}"
        cell = " ".join(t for _, t in sorted(cells.get("time", [])))
        tm, sc = TIME_RE.search(cell), SCORE_RE.search(cell.upper())
        if sc:
            a1, s1, a2, s2 = sc.group(1), int(sc.group(2)), sc.group(3), int(sc.group(4))
            straight = abbr_score(a1, away) + abbr_score(a2, home)
            swapped = abbr_score(a1, home) + abbr_score(a2, away)
            if straight > swapped:
                g["final"] = {"away": s1, "home": s2}
            elif swapped > straight:
                g["final"] = {"away": s2, "home": s1}
            else:
                g["final_raw"] = cell
        elif tm:
            g["time"] = f"{int(tm.group(1))}:{tm.group(2)} {tm.group(3).upper()}M"
        out.append(g)
    return out


def week_label(text: str) -> str:
    """Normalise the week label. The text reader returns the digit 0 as the letter O."""
    m = re.fullmatch(r"WEEK\s*([0-9OIl]{1,2})", text.strip().upper())
    if m:
        return "WEEK " + str(int(m.group(1).replace("O", "0").replace("I", "1").replace("L", "1")))
    return text.strip().upper()


def scroll_to_top() -> None:
    """Move the highlight to the first row. A week can hold about 80 games."""
    for _ in range(5):
        if not on_scores_screen(ocr(frame())):
            raise SystemExit("not on the Scores / Schedules screen; stopped without pressing")
        press("up", 20, 0.1)
    time.sleep(0.9)


def read_week(frames: Path | None, max_pages: int) -> tuple[str, str, list[dict]]:
    """Scroll the visible week from the top to the bottom and return (week, filter, games)."""
    games: dict[tuple[str, str], dict] = {}
    week = filt = ""
    stale = 0
    for page in range(max_pages):
        im = frame()
        boxes = ocr(im)
        if not on_scores_screen(boxes):
            raise SystemExit("not on the Scores / Schedules screen; stopped without pressing")
        w, f = header(boxes)
        w = week_label(w)
        if page == 0:
            week, filt = w, f
        elif w != week:
            raise SystemExit(f"week changed from {week!r} to {w!r}; stopped")
        if frames:
            im.save(frames / f"{key(week) or 'week'}_{page:02d}.jpg", quality=88)
        new = 0
        for g in parse_rows(boxes):
            k = (key(g["away"]), key(g["home"]))
            if k not in games:
                games[k] = g
                new += 1
        stale = stale + 1 if new == 0 else 0
        if stale >= 2:
            break
        press("down", ROWS - 2, 0.2)
        time.sleep(0.9)
    return week, filt, list(games.values())


def next_week(prev: str, timeout: float = 8.0) -> str | None:
    """Tap L2 once and wait for the week label to change. None when it does not."""
    press("l2")
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(0.6)
        boxes = ocr(frame())
        if not on_scores_screen(boxes):
            continue
        w = week_label(header(boxes)[0])
        if w and w != prev:
            time.sleep(0.8)                  # let the table finish drawing
            return w
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--frames", help="folder to keep the captured frames")
    ap.add_argument("--max-pages", type=int, default=16)
    ap.add_argument("--season", action="store_true",
                    help="after each week tap L2 for the next one, until the last week")
    ap.add_argument("--max-weeks", type=int, default=26)
    args = ap.parse_args()
    frames = Path(args.frames) if args.frames else None
    if frames:
        frames.mkdir(parents=True, exist_ok=True)

    scroll_to_top()
    weeks, seen = [], set()
    while len(weeks) < args.max_weeks:
        week, filt, games = read_week(frames, args.max_pages)
        if key(filt) != "NATIONAL":
            raise SystemExit(f"filter is {filt!r}, not NATIONAL; stopped")
        weeks.append({"week": week, "games": games})
        seen.add(week)
        print(f"{week}: {len(games)} games", flush=True)
        Path(args.out).write_text(json.dumps({"captured": int(time.time()), "weeks": weeks}, indent=1))
        if not args.season:
            break
        nxt = next_week(week)
        if nxt is None:
            print("no week after this one", flush=True)
            break
        if nxt in seen:
            print(f"back at {nxt}; done", flush=True)
            break
    print(f"saved {len(weeks)} weeks, {sum(len(w['games']) for w in weeks)} games", flush=True)


if __name__ == "__main__":
    main()
