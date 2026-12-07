"""Tests for Ram's daily brief (ISA ISC-32): calendar sorting, the prep radar, punch list, inbox and intake."""
import datetime as dt
import json
import os
from unittest import mock

from helpers import RamCase
import brief as b
import common as c
import ledger as lg

CALENDAR = [
    {"id": "e1", "summary": "Design review", "start": {"dateTime": "2027-01-04T17:00:00Z"},
     "end": {"dateTime": "2027-01-04T18:00:00Z"}, "calendarId": "primary"},
    {"id": "e2", "summary": "Dentist", "start": "2027-01-04T08:30:00-08:00", "end": "2027-01-04T09:15:00-08:00"},
    {"id": "e3", "summary": "Lunch with Alex", "start": {"dateTime": "2027-01-04T12:00:00"},
     "attendees": ["a@example.com", "b@example.com"]},
    {"summary": "bin day", "start": {"date": "2027-01-04"}},
    {"summary": "Anniversary of nothing", "start": {"date": "2027-01-04"}, "attendees": 3},
    {"id": "e6", "summary": "Tomorrow's thing", "start": "2027-01-05T10:00:00-08:00"},
    {"id": "e7", "summary": "  ", "start": "next tuesday-ish"},
    {"id": "e8"},
]
PUNCH = """# Punch list

## Pulled Today

- Finish the fence quote

---

## Active

| Item | Why |
|---|---|
| Fix the gate | it squeaks |
| — | — |
| Call the plumber | leak |

## Someday
- Learn the banjo
"""
MAIL = {"triage_counts": {"needs-jet-decision": 2, "needs-reply": "1", "keep-inbox": 0, "junk": "lots"},
        "needs_reply": [{"threadId": "t2", "sender": "Sam Rivera ", "subject": "Can you look?", "draft_status": "created"},
                        {"subject": "No sender"}]}
FIXED_NOW = dt.datetime(2027, 1, 4, 14, 5, tzinfo=dt.timezone.utc)


class Brief(RamCase):
    def setUp(self):
        super().setUp()
        self.clock = mock.patch.object(c, "now_utc", return_value=FIXED_NOW)
        self.clock.start()
        self.cal = self.write("calendar.json", CALENDAR)

    def tearDown(self):
        self.clock.stop()
        super().tearDown()

    def assemble(self, *extra):
        return self.cli(b.main, "assemble", "--calendar-json", self.cal, "--as-of", "2027-01-04", *extra)

    def test_the_whole_brief(self):
        self.write("data/PunchList.md", PUNCH)
        lg.save({"rules": [{"id": "gift", "name": "Buy a gift", "date": "01-09", "lead_days": 7, "prep": ["wrap it"],
                            "recurrence": "annual"},
                           {"id": "trip", "name": "Plan a trip", "date": None, "lead_days": 0, "prep": [],
                            "recurrence": "once"}], "instances": []})
        mail = self.write("mail.json", MAIL)
        code, out, err = self.assemble("--mail-json", mail)
        self.assertEqual(code, 0, err)
        expected = """# Ram's brief — Monday, 2027-01-04

Assembled 2027-01-04 06:05 PST · timezone America/Los_Angeles · ready by 06:30 · quiet 21:30–06:30

## Must-attend today

- **9:00 AM–10:00 AM** Design review — primary
- **12:00 PM** Lunch with Alex — 2 attendees

**All-day**

- Anniversary of nothing — 3 attendees

## Also on the calendar

- **8:30 AM–9:15 AM** Dentist
- **unparsed time (next tuesday-ish)** (untitled)
- **no start time** (untitled)

**All-day**

- bin day

_1 event(s) in the feed fall outside 2027-01-04 and were omitted._

## Prep radar

- **Buy a gift** — 2027-01-09 · in 5 days · new
  - [ ] wrap it

## Punch list

**Pulled Today**

- Finish the fence quote

**Active** (first 5)

| Item | Why |
|---|---|
| Fix the gate | it squeaks |
| Call the plumber | leak |

## Inbox

needs-jet-decision 2 · needs-reply 1 · keep-inbox 0 — 3 total

**Needs reply (2)**

- **Sam Rivera** — Can you look? · draft: created `t2`
- **unknown sender** — No sender · draft: no draft

## Intake queue

- ⚠ date needed — **Plan a trip** · confirm with `bin/jetos ram ledger set-date --id trip --date YYYY-MM-DD`
"""
        self.assertEqual(out, expected)
        self.assertEqual(self.read("state", "ram", "brief-2027-01-04.md"), expected)
        saved = json.loads(self.read("data", "ledger.json"))["instances"]
        self.assertEqual(saved, [{"rule_id": "gift", "occurs_on": "2027-01-09", "surface_from": "2027-01-02",
                                  "status": "surfaced"}])

    def test_same_inputs_same_brief(self):
        first = self.assemble("--stdout-only")[1]
        self.assertEqual(self.assemble("--stdout-only")[1], first)
        self.assertFalse(os.path.exists(os.path.join(self.state, "ram", "brief-2027-01-04.md")))

    def test_empty_inputs_say_so(self):
        self.cal = self.write("calendar.json", {"events": []})
        out = self.assemble("--stdout-only")[1]
        for line in ("- Nothing that requires you specifically.", "- Clear.",
                     "- Nothing coming up inside its lead time.", "- No punch list yet — create",
                     "- Nothing waiting on a date."):
            self.assertIn(line, out)
        self.assertNotIn("## Inbox", out)

    def test_no_mark_leaves_the_ledger_alone(self):
        lg.save({"rules": [{"id": "gift", "name": "Gift", "date": "2027-01-05", "lead_days": 3, "prep": [],
                            "recurrence": "once"}], "instances": []})
        before = self.read("data", "ledger.json")
        self.assertIn("Gift", self.assemble("--no-mark", "--stdout-only")[1])
        self.assertEqual(self.read("data", "ledger.json"), before)

    def test_punch_list_shapes(self):
        self.write("data/PunchList.md", "## Active\n- one\n- two\n* three\n1. four\n+ five\n- six\n")
        out = self.assemble("--stdout-only")[1]
        self.assertIn('- No "Pulled Today" section in PunchList.md.', out)
        self.assertIn("+ five", out)
        self.assertNotIn("- six", out)
        self.write("data/PunchList.md", "## Pulled Today\n\n## Active\nnothing listed\n")
        out = self.assemble("--stdout-only")[1]
        self.assertIn("- (section is empty)", out)
        self.assertIn("- (no items)", out)

    def test_bad_input_names_the_fix(self):
        self.write("cal-bad.json", {"items": []})
        cases = [((), "--calendar-json FILE is required"),
                 (("--calendar-json", os.path.join(self.tmp.name, "cal-bad.json")), "must be an array of events"),
                 (("--calendar-json", os.path.join(self.tmp.name, "nope.json")), "calendar-json not found"),
                 (("--calendar-json", self.cal, "--mail-json", self.write("m.json", "{oops")), "mail-json is not valid")]
        for extra, message in cases:
            code, _, err = self.cli(b.main, "assemble", "--as-of", "2027-01-04", "--stdout-only", *extra)
            self.assertEqual(code, 1, extra)
            self.assertIn(message, err)
        self.assertEqual(self.cli(b.main, "print")[0], 1)
        self.assertIn("ram brief assemble", self.cli(b.main)[1])


class Pieces(RamCase):
    def test_timezone_moves_the_day_and_the_clock(self):
        event = b.normalize_event({"summary": "Late call", "start": "2027-01-05T06:30:00Z"}, 0, "America/Los_Angeles")
        self.assertEqual((event["day"], event["time"]), ("2027-01-04", "10:30 PM"))
        event = b.normalize_event({"summary": "Late call", "start": "2027-01-05T06:30:00Z"}, 0, "America/Phoenix")
        self.assertEqual(event["time"], "11:30 PM")

    def test_must_attend_rules(self):
        def ev(summary, attendees=0):
            return b.normalize_event({"summary": summary, "start": "2027-01-04", "attendees": attendees}, 0, "UTC")
        self.assertTrue(b.must_attend(ev("Weekly 1:1")))
        self.assertTrue(b.must_attend(ev("Coffee", 2)))
        self.assertFalse(b.must_attend(ev("Coffee", 1)))
        self.assertFalse(b.must_attend(ev("Gym")))
