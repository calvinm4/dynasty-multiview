"""Turn a sequence of score-bug reads for one channel into game events.

The tracker keeps the last trusted state, emits events when it changes, and
rates how interesting the game is right now (used for automatic switching).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

SIDES = ("away", "home")
RED_ZONE_GAP = 120          # seconds between red-zone alerts for one channel
QUARTER_NUM = {"1st": 1, "2nd": 2, "3rd": 3, "4th": 4, "OT": 5}


def clock_seconds(clock: str | None) -> int | None:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", clock or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _norm(name: str | None) -> str:
    return re.sub(r"[^a-z]", "", (name or "").lower())


def _close(a: str | None, b: str | None) -> bool:
    """Same school, allowing for a few misread letters."""
    a, b = _norm(a), _norm(b)
    return a == b or (bool(a) and bool(b) and SequenceMatcher(None, a, b).ratio() >= 0.75)


# School names that are written in capitals.
ACRONYMS = {
    "BYU", "FAU", "FIU", "LSU", "NC", "SMU", "TCU", "UAB", "UCF", "UCLA", "UCONN", "ULM", "UMASS",
    "UNLV", "USC", "USF", "UTEP", "UTSA",
}


def title(name: str | None) -> str:
    """One spelling per team: 'WAKE FOREST' -> 'Wake Forest', 'unlv' -> 'UNLV'."""
    words = []
    for w in (name or "").strip().split():
        if w.upper() in ACRONYMS or "&" in w:
            words.append(w.upper())
        elif "'" in w:                      # Hawai'i: keep the letter after the mark lower-case
            words.append(w[0].upper() + w[1:].lower())
        else:
            words.append(w.capitalize())
    return " ".join(words)


def in_red_zone(s: dict) -> bool:
    return s.get("ball_arrow") == "up" and isinstance(s.get("ball_on"), int) and s["ball_on"] <= 20


def situation(s: dict) -> tuple[str | None, int]:
    """A key moment in the current read: (label for the tile, weight for the rating)."""
    down, dist = s.get("down"), s.get("distance")
    goal = dist == "Goal"
    yards = 0 if dist == "Inches" else int(dist) if isinstance(dist, str) and dist.isdigit() else None
    if down == 4 and (goal or (yards is not None and yards <= 3)):
        return ("4TH & GOAL" if goal else "4TH & INCHES" if dist == "Inches" else f"4TH & {yards}"), 45
    if goal:
        return "GOAL TO GO", 40
    if in_red_zone(s):
        return "RED ZONE", 35
    if down == 3 and yards is not None and yards >= 8:
        return f"3RD & {yards}", 30
    if down == 4:
        return None, 10                  # 4th and long is most often a punt
    return None, 0


@dataclass
class Tracker:
    login: str
    state: dict | None = None          # last trusted read with a visible bug
    pending: dict | None = None        # score change waiting for one more read
    candidate: dict | None = None      # different matchup seen once, not yet trusted
    flags: set = field(default_factory=set)   # one-time events already sent for this game
    last_seen: float = 0.0
    last_red_zone: float = -1e9
    names: dict = field(default_factory=dict)  # side -> Counter of the names read this game

    # ---- helpers -------------------------------------------------------------
    def _same_game(self, s: dict) -> bool:
        p = self.state
        return bool(p) and _close(p["away_team"], s["away_team"]) and _close(p["home_team"], s["home_team"])

    def _vote_names(self, s: dict) -> None:
        """Count this read's team names and give the read the names seen most often."""
        for side in SIDES:
            votes = self.names.setdefault(side, Counter())
            votes[s[f"{side}_team"]] += 1
            s[f"{side}_team"] = votes.most_common(1)[0][0]

    def _usable(self, s: dict) -> bool:
        return bool(
            s.get("bug_visible") and s.get("away_team") and s.get("home_team")
            and isinstance(s.get("away_score"), int) and isinstance(s.get("home_score"), int)
        )

    def _ev(self, kind: str, s: dict, **extra) -> dict:
        return {
            "type": kind, "login": self.login,
            "away": title(s["away_team"]), "home": title(s["home_team"]),
            "away_score": s["away_score"], "home_score": s["home_score"],
            "quarter": s.get("quarter"), "clock": s.get("clock"), **extra,
        }

    # ---- main entry ----------------------------------------------------------
    def update(self, s: dict, now: float) -> list[dict]:
        """Feed one read. Returns the events it caused, oldest first."""
        if not self._usable(s):
            return []
        self.last_seen = now
        s = dict(s)
        out: list[dict] = []

        if not self._same_game(s):
            # A new matchup must be read twice in a row, so one misread name
            # does not restart the game.
            c = self.candidate
            if self.state and not (c and _norm(c["away_team"]) == _norm(s["away_team"])
                                   and _norm(c["home_team"]) == _norm(s["home_team"])):
                self.candidate = s
                return out
            self.candidate = None
            prev = self.state
            if prev and "final" not in self.flags and QUARTER_NUM.get(prev.get("quarter"), 0) >= 4:
                out.append(self._ev("final", prev))
            self.state, self.pending, self.flags, self.names = s, None, set(), {}
            self._vote_names(s)
            out.append(self._ev("game_on", s))
            return out

        self.candidate = None
        self._vote_names(s)
        if s.get("quarter") is None:             # one missed read: the quarter has not changed
            s["quarter"] = self.state.get("quarter")
        p = self.state
        da, dh = s["away_score"] - p["away_score"], s["home_score"] - p["home_score"]

        # A score that drops, or jumps by an impossible amount, is a misread: skip it.
        if da < 0 or dh < 0 or da > 8 or dh > 8 or (da and dh):
            return out

        if da or dh:
            side, delta = ("away", da) if da else ("home", dh)
            recent_td = self.pending and self.pending["side"] == side
            if recent_td and delta in (1, 2):
                # Extra point or two-point try after a touchdown already seen at +6.
                out.append(self._score_event(self.pending["before"], s, side, 6 + delta))
                self.pending = None
            elif delta == 6:
                # Wait one read for the extra point before announcing.
                self.pending = {"side": side, "before": p, "at": now}
            else:
                out.append(self._score_event(p, s, side, delta))
                self.pending = None
        elif self.pending:
            # No extra point showed up: announce the touchdown as it stands.
            out.append(self._score_event(self.pending["before"], s, self.pending["side"], 6))
            self.pending = None

        # Turnover: the ball changed hands on 1st or 2nd down with no score.
        if (
            not (da or dh) and not out
            and p.get("possession") in SIDES and s.get("possession") in SIDES
            and p["possession"] != s["possession"]
            and p.get("down") in (1, 2) and p.get("quarter") == s.get("quarter")
        ):
            out.append(self._ev("turnover", s, team=title(s[f"{s['possession']}_team"]),
                                lost_by=title(s[f"{p['possession']}_team"])))

        # One alert per trip: a single misread arrow must not fire it again.
        if (in_red_zone(s) and not in_red_zone(p) and s.get("possession") in SIDES
                and now - self.last_red_zone > RED_ZONE_GAP):
            self.last_red_zone = now
            other = "home" if s["possession"] == "away" else "away"
            out.append(self._ev("red_zone", s, team=title(s[f"{s['possession']}_team"]),
                                ball_on=s["ball_on"], down=s.get("down"), distance=s.get("distance"),
                                spot=f"the {title(s[f'{other}_team'])} {s['ball_on']}-yard line"))

        if s.get("quarter") != p.get("quarter") and s.get("quarter") in QUARTER_NUM:
            q = s["quarter"]
            if q == "3rd" and "half" not in self.flags:
                self.flags.add("half")
                out.append(self._ev("second_half", s))
            elif q == "OT" and "ot" not in self.flags:
                self.flags.add("ot")
                out.append(self._ev("overtime", s))

        if self._crunch(s) and "crunch" not in self.flags:
            self.flags.add("crunch")
            out.append(self._ev("crunch_time", s))

        if self._is_final(s) and "final" not in self.flags:
            self.flags.add("final")
            out.append(self._ev("final", s))

        self.state = s
        return out

    def _score_event(self, before: dict, s: dict, side: str, points: int) -> dict:
        kind = {3: "field_goal", 2: "safety", 1: "extra_point"}.get(points, "touchdown")
        other = "home" if side == "away" else "away"
        was = before[f"{side}_score"] - before[f"{other}_score"]
        now_m = s[f"{side}_score"] - s[f"{other}_score"]
        swing = "takes_lead" if was <= 0 < now_m else "ties" if was < 0 and now_m == 0 else None
        return self._ev(kind, s, team=title(s[f"{side}_team"]), points=points, swing=swing)

    @staticmethod
    def _crunch(s: dict) -> bool:
        q, secs = s.get("quarter"), clock_seconds(s.get("clock"))
        margin = abs(s["away_score"] - s["home_score"])
        return q == "OT" or (q == "4th" and secs is not None and secs <= 300 and margin <= 8)

    @staticmethod
    def _is_final(s: dict) -> bool:
        if s.get("quarter") == "Final":
            return True
        return s.get("quarter") in ("4th", "OT") and clock_seconds(s.get("clock")) == 0 and s["away_score"] != s["home_score"]

    # ---- how interesting is this game right now (0-100) ----------------------
    def excitement(self) -> int:
        s = self.state
        if not s or "final" in self.flags:
            return 0
        q = QUARTER_NUM.get(s.get("quarter"), 1)
        margin = abs(s["away_score"] - s["home_score"])
        score = 10 + q * 5                       # later quarters matter more
        score += max(0, 16 - margin)             # close games matter more
        if self._crunch(s):
            score += 35
        weight = situation(s)[1]
        if margin >= 25 and q >= 3:              # a late blowout: key downs matter less
            weight //= 2
        return max(0, min(100, score + weight))
