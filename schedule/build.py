"""Turn the raw season read (week.py --season) into schedule.json for the page.

Fixes misread team names, removes duplicate rows, and keeps the games that
involve a user team. Reports anything it could not resolve.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
from collections import Counter
from pathlib import Path


def key(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def fix_reading(name: str) -> str:
    """Known misreads of the text reader: capital I read as lowercase l, & read as S."""
    name = re.sub(r"\bl(?=[a-z])", "I", name)
    name = re.sub(r"\bASM\b", "A&M", name)
    return {"FOS Fast": "FCS East"}.get(name, name)


def canonical_names(weeks: list[dict], min_count: int = 4) -> dict[str, str]:
    """Map every team name seen to its most common clean spelling."""
    count = Counter(g[s] for w in weeks for g in w["games"] for s in ("away", "home"))
    good = {n for n, c in count.items() if c >= min_count}
    fix = {}
    for name in count:
        if name in good:
            fix[name] = name
            continue
        k = key(name)
        # A logo read as text sits in front of the real name: prefer the longest good name at the end.
        tails = [g for g in good if k.endswith(key(g)) and len(key(g)) >= 3]
        if tails:
            fix[name] = max(tails, key=lambda g: len(key(g)))
            continue
        close = difflib.get_close_matches(k, [key(g) for g in good], n=1, cutoff=0.75)
        fix[name] = next(g for g in good if key(g) == close[0]) if close else name
    return fix


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--season", required=True, help="output of week.py --season")
    ap.add_argument("--update", nargs="*", default=[],
                    help="newer week.py outputs; their weeks replace the same weeks in --season, which is rewritten")
    ap.add_argument("--teams", required=True, help="JSON list of user teams: team, aliases, twitch")
    ap.add_argument("--out", required=True)
    ap.add_argument("--year", type=int)
    args = ap.parse_args()

    raw = json.loads(Path(args.season).read_text())
    for path in args.update:
        newer = json.loads(Path(path).read_text())
        fresh = {w["week"]: w for w in newer["weeks"]}
        raw["weeks"] = [fresh.pop(w["week"], w) for w in raw["weeks"]] + list(fresh.values())
        raw["captured"] = max(raw["captured"], newer["captured"])
    if args.update:
        Path(args.season).write_text(json.dumps(raw, indent=1))
    for w in raw["weeks"]:
        for g in w["games"]:
            g["away"], g["home"] = fix_reading(g["away"]), fix_reading(g["home"])
    teams = json.loads(Path(args.teams).read_text())
    user = {key(a): t for t in teams for a in [t["team"], *t.get("aliases", [])]}
    fix = canonical_names(raw["weeks"])
    changed = {a: b for a, b in fix.items() if a != b}
    unresolved = sorted(n for n, c in Counter(g[s] for w in raw["weeks"] for g in w["games"] for s in ("away", "home")).items()
                        if c < 4 and fix[n] == n)

    weeks_out, problems = [], []
    for w in raw["weeks"]:
        n = int(re.sub(r"\D", "", w["week"]) or -1)
        seen, games, all_playing = set(), [], Counter()
        for g in w["games"]:
            g = {**g, "away": fix[g["away"]], "home": fix[g["home"]]}
            k = (key(g["away"]), key(g["home"]))
            if k in seen:
                continue
            seen.add(k)
            for t in (g["away"], g["home"]):
                if not t.startswith("FCS"):
                    all_playing[t] += 1
            ua, uh = user.get(key(g["away"])), user.get(key(g["home"]))
            if not (ua or uh):
                continue
            out = {"away": ua["team"] if ua else g["away"], "home": uh["team"] if uh else g["home"]}
            for f in ("away_rank", "home_rank", "date", "time", "final"):
                if f in g:
                    out[f] = g[f]
            out["users"] = [s for s, u in (("away", ua), ("home", uh)) if u]
            for s, u in (("away", ua), ("home", uh)):
                if u and u.get("twitch"):
                    out[s + "_twitch"] = u["twitch"]
            games.append(out)
        playing = Counter(t for g in games for t in (g["away"], g["home"]) if key(t) in user)
        problems += [f"{w['week']}: {t} appears in {c} games" for t, c in all_playing.items() if c > 1]
        byes = sorted(t["team"] for t in teams if t["team"] not in playing)
        games.sort(key=lambda g: (len(g["users"]) < 2, g.get("date", ""), g["home"]))
        weeks_out.append({"week": n, "games": games, "byes": byes})

    # The week in play: the first one where a user game has no result yet.
    current = next((w["week"] for w in weeks_out if any("final" not in g for g in w["games"])), weeks_out[-1]["week"])
    weeks_out = [w for w in weeks_out if w["games"]]
    out = {"v": 1, "captured": raw["captured"], "year": args.year, "current": current, "weeks": weeks_out,
           "teams": [{"team": t["team"], **({"twitch": t["twitch"]} if t.get("twitch") else {})} for t in teams]}
    Path(args.out).write_text(json.dumps(out, indent=1))
    print(f"names fixed: {len(changed)} | unresolved rare names: {unresolved} | problems: {problems or 'none'}")
    for a, b in sorted(changed.items()):
        print(f"   {a!r} -> {b!r}")
    for w in weeks_out:
        uvu = [f"{g['away']} at {g['home']}" for g in w["games"] if len(g["users"]) == 2]
        print(f"week {w['week']:2d}: {len(w['games']):2d} user games, {len(w['byes'])} byes | user vs user: {uvu or '-'}")


if __name__ == "__main__":
    main()
