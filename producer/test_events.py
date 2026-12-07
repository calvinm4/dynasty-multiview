"""Checks for the event tracker. Run: .venv/bin/python -m unittest producer/test_events.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from events import Tracker, situation  # noqa: E402


def read(away=0, home=0, q="1st", clock="10:00", down=1, dist="10", on=25, arrow="down", poss="home",
         teams=("Arizona", "Ohio")):
    return {
        "bug_visible": True, "away_team": teams[0], "away_rank": None, "away_score": away,
        "home_team": teams[1], "home_rank": None, "home_score": home, "quarter": q, "clock": clock,
        "down": down, "distance": dist, "ball_on": on, "ball_arrow": arrow, "possession": poss,
    }


def types(events):
    return [e["type"] for e in events]


class TrackerTest(unittest.TestCase):
    def setUp(self):
        self.t = Tracker("chan")
        self.now = 0.0

    def feed(self, **kw):
        self.now += 15
        return self.t.update(read(**kw), self.now)

    def test_first_read_announces_the_game(self):
        self.assertEqual(types(self.feed()), ["game_on"])

    def test_touchdown_waits_for_extra_point(self):
        self.feed()
        self.assertEqual(self.feed(home=6), [])            # held one read
        ev = self.feed(home=7)
        self.assertEqual(types(ev), ["touchdown"])
        self.assertEqual((ev[0]["points"], ev[0]["team"], ev[0]["swing"]), (7, "Ohio", "takes_lead"))

    def test_touchdown_without_extra_point_is_still_announced(self):
        self.feed()
        self.feed(home=6)
        ev = self.feed(home=6)
        self.assertEqual((types(ev), ev[0]["points"]), (["touchdown"], 6))

    def test_seven_at_once_and_tying_score(self):
        self.feed(away=14, home=21, q="4th", clock="9:00")
        ev = self.feed(away=21, home=21, q="4th", clock="8:40")
        self.assertEqual((types(ev), ev[0]["swing"]), (["touchdown"], "ties"))

    def test_field_goal(self):
        self.feed()
        self.assertEqual(types(self.feed(away=3)), ["field_goal"])

    def test_misread_score_is_ignored(self):
        self.feed(away=14, home=21)
        self.assertEqual(self.feed(away=74, home=21), [])  # impossible jump
        self.assertEqual(self.feed(away=14, home=2), [])   # score went down
        self.assertEqual(self.t.state["away_score"], 14)

    def test_one_misread_team_name_does_not_restart_the_game(self):
        self.feed()
        self.assertEqual(self.feed(teams=("Arizone", "Ohio")), [])
        self.assertEqual(self.feed(), [])
        # A real new matchup is accepted on its second read.
        self.assertEqual(self.feed(teams=("Akron", "Baylor")), [])
        self.assertEqual(types(self.feed(teams=("Akron", "Baylor"))), ["game_on"])

    def test_red_zone_entry_fires_once(self):
        self.feed(on=30, arrow="up")
        self.assertEqual(types(self.feed(on=18, arrow="up")), ["red_zone"])
        self.assertEqual(self.feed(on=12, arrow="up", down=2, dist="4"), [])
        # Own 18 is not the red zone.
        t2 = Tracker("b")
        t2.update(read(on=30, arrow="down"), 1)
        self.assertEqual(t2.update(read(on=18, arrow="down"), 2), [])

    def test_turnover_only_on_early_downs(self):
        self.feed(down=2, poss="home")
        ev = self.feed(down=1, poss="away")
        self.assertEqual(types(ev), ["turnover"])
        self.assertEqual((ev[0]["lost_by"], ev[0]["team"]), ("Ohio", "Arizona"))
        t2 = Tracker("b")
        t2.update(read(down=4, poss="home"), 1)
        self.assertEqual(t2.update(read(down=1, poss="away"), 2), [])   # a punt, most likely

    def test_crunch_time_once_and_excitement_rises(self):
        self.feed(away=20, home=21, q="4th", clock="6:00")
        calm = self.t.excitement()
        self.assertEqual(types(self.feed(away=20, home=21, q="4th", clock="4:50")), ["crunch_time"])
        self.assertEqual(self.feed(away=20, home=21, q="4th", clock="4:30"), [])
        self.assertGreater(self.t.excitement(), calm)

    def test_misread_name_keeps_the_game_and_the_usual_name(self):
        for _ in range(3):
            self.feed(teams=("Boise State", "Fresno State"), home=7)
        events = self.feed(teams=("Boise State", "Fred State"), home=7, down=4, dist="1")
        self.assertEqual(events, [])
        self.assertEqual(self.t.state["home_team"], "Fresno State")     # the name read most often
        self.assertEqual(self.t.state["down"], 4)                        # the read itself still counts

    def test_key_situations(self):
        cases = [
            (dict(down=4, dist="1", on=40), "4TH & 1"),
            (dict(down=4, dist="Inches", on=40), "4TH & INCHES"),
            (dict(down=4, dist="Goal", on=2, arrow="up"), "4TH & GOAL"),
            (dict(down=1, dist="Goal", on=5, arrow="up"), "GOAL TO GO"),
            (dict(down=2, dist="6", on=18, arrow="up"), "RED ZONE"),
            (dict(down=3, dist="9", on=30), "3RD & 9"),
            (dict(down=3, dist="2", on=30), None),            # 3rd and short is routine
            (dict(down=4, dist="12", on=30), None),           # 4th and long: a punt
            (dict(down=1, dist="10", on=18, arrow="down"), None),   # own 18 is not the red zone
        ]
        for kw, label in cases:
            self.assertEqual(situation(read(**kw))[0], label, kw)

    def test_key_situation_raises_the_rating(self):
        self.feed(away=7, home=7, q="2nd", down=1, dist="10", on=40)
        plain = self.t.excitement()
        self.feed(away=7, home=7, q="2nd", down=4, dist="1", on=40)
        short = self.t.excitement()
        self.feed(away=7, home=7, q="2nd", down=3, dist="12", on=40)
        long = self.t.excitement()
        self.assertGreaterEqual(short - plain, 40)
        self.assertGreaterEqual(long - plain, 25)

    def test_late_blowout_counts_key_downs_less(self):
        self.feed(away=7, home=7, q="4th", clock="9:00", down=2, dist="5", on=10, arrow="up")
        close = self.t.excitement()
        t2 = Tracker("other")
        t2.update(read(away=45, home=7, q="4th", clock="9:00", down=2, dist="5", on=10, arrow="up"), 15)
        self.assertGreater(close, t2.excitement() + 20)

    def test_final(self):
        self.feed(away=20, home=21, q="4th", clock="0:20")
        ev = self.feed(away=20, home=21, q="4th", clock="0:00")
        self.assertIn("final", types(ev))
        self.assertEqual(self.t.excitement(), 0)
        final = next(e for e in ev if e["type"] == "final")
        self.assertEqual((final["away_score"], final["home_score"]), (20, 21))

    def test_unreadable_frames_change_nothing(self):
        self.feed(away=7)
        self.assertEqual(self.t.update({"bug_visible": False}, 99), [])
        self.assertEqual(self.t.state["away_score"], 7)


if __name__ == "__main__":
    unittest.main()
