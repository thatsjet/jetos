"""Tests for the Compass section of Ram's brief (ISA ISC-37): it exists only when compass.md does, holds at most
one item (the most overdue goal or area, with its last check-in date), and is absent when nothing is due."""
import datetime as dt
import json
import os
from unittest import mock

from helpers import RamCase
import brief as b
import common as c

FIXED_NOW = dt.datetime(2027, 1, 4, 14, 5, tzinfo=dt.timezone.utc)
COMPASS = """---
format: jetos-compass-1
---
# Compass

## Mission

Build things that last.

## Beliefs

- Slow is smooth.

## Goals

- **G1** · active · every 14d · Ship the kite kit
- **G2** · paused · every 7d · Learn the cello
- **O1** · active · every 30d · Keep the shop floor clear
## Areas
- **Home Life** · every 30d · A calm house.
- **Craft** · every 10d
"""


class CompassInBrief(RamCase):
    def setUp(self):
        super().setUp()
        self.clock = mock.patch.object(c, "now_utc", return_value=FIXED_NOW)
        self.clock.start()
        self.cal = self.write("calendar.json", [])

    def tearDown(self):
        self.clock.stop()
        super().tearDown()

    def write_compass(self, text=COMPASS, checkins=()):
        os.makedirs(self.compass, exist_ok=True)
        with open(os.path.join(self.compass, "compass.md"), "w", encoding="utf-8") as f:
            f.write(text)
        with open(os.path.join(self.compass, "checkins.jsonl"), "w", encoding="utf-8") as f:
            for item, day in checkins:
                f.write(json.dumps({"ts": f"{day}T08:00:00-08:00", "item": item, "status": "on-track",
                                    "note": "fine"}) + "\n")

    def brief(self):
        code, out, err = self.cli(b.main, "assemble", "--calendar-json", self.cal, "--as-of", "2027-01-04",
                                  "--stdout-only")
        self.assertEqual(code, 0, err)
        return out

    def section(self, out):
        if "## Compass" not in out:
            return None
        return out.split("## Compass\n\n", 1)[1].split("\n\n", 1)[0].splitlines()

    def test_no_compass_file_means_no_section(self):
        self.assertFalse(os.path.exists(os.path.join(self.compass, "compass.md")))
        self.assertIsNone(self.section(self.brief()))

    def test_nothing_due_means_no_section(self):
        self.write_compass(checkins=[("G1", "2027-01-01"), ("O1", "2026-12-30"), ("Home Life", "2027-01-02"),
                               ("Craft", "2027-01-03")])
        self.assertIsNone(self.section(self.brief()))

    def test_several_due_shows_only_the_most_overdue(self):
        # As of 2027-01-04: G1 is 6 days past its cadence, Craft 14, Home Life 2; O1 is fresh, G2 is paused.
        self.write_compass(checkins=[("G1", "2026-12-15"), ("Craft", "2026-12-11"), ("Home Life", "2026-12-03"),
                               ("O1", "2027-01-01"), ("G2", "2026-01-01")])
        out = self.brief()
        self.assertEqual(self.section(out), [
            "- **Craft** (area) · every 10d · last check-in 2026-12-11, 14d past cadence",
            "  - check in: `bin/jetos compass checkin Craft STATUS NOTE` (STATUS: on-track|at-risk|off-track|done)"])
        self.assertEqual(out.count("## Compass"), 1)
        for other in ("G1", "Home Life", "O1", "G2"):
            self.assertNotIn(f"**{other}**", out)
        self.assertLess(out.index("## Punch list"), out.index("## Compass"))
        self.assertLess(out.index("## Compass"), out.index("## Intake queue"))

    def test_never_checked_in_outranks_any_date_and_says_never(self):
        self.write_compass(checkins=[("Craft", "2026-01-01")])
        self.assertEqual(self.section(self.brief())[0],
                         "- **G1** (goal) · Ship the kite kit · every 14d · last check-in never")

    def test_a_name_with_spaces_is_quoted_in_the_command(self):
        self.write_compass(checkins=[("G1", "2027-01-04"), ("O1", "2027-01-04"), ("Craft", "2027-01-04")])
        self.assertIn("`bin/jetos compass checkin 'Home Life' STATUS NOTE`", self.section(self.brief())[1])

    def test_a_broken_compass_says_so_instead_of_going_quiet(self):
        self.write_compass(text=COMPASS.replace("every 14d", "fortnightly"))
        lines = self.section(self.brief())
        self.assertEqual(len(lines), 1)
        self.assertIn("⚠ No check-in today:", lines[0])
        self.assertIn("has 1 problem(s)", lines[0])
