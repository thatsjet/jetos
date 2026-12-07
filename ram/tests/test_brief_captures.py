"""Tests for the Captures section of Ram's brief (ISA ISC-27, ISC-32): it exists only when the inbox folder does and
something is waiting, says how many, lists the oldest 3 at most with their age, marks any over 24 hours overdue, and
never counts a probe or a triaged capture. Every capture here is invented."""
import datetime as dt
import json
import os
from unittest import mock

from helpers import RamCase
import brief as b
import common as c

FIXED_NOW = dt.datetime(2027, 1, 4, 14, 5, tzinfo=dt.timezone.utc)


class CapturesInBrief(RamCase):
    def setUp(self):
        super().setUp()
        self.clock = mock.patch.object(c, "now_utc", return_value=FIXED_NOW)
        self.clock.start()
        self.cal = self.write("calendar.json", [])

    def tearDown(self):
        self.clock.stop()
        super().tearDown()

    def capture(self, hours_ago, suffix, text="Buy more kite string before the weekend", title=None, tags=None):
        """A capture file shaped like capture/server.py's render_note, captured hours_ago before FIXED_NOW."""
        at = FIXED_NOW - dt.timedelta(hours=hours_ago)
        receipt = f"cap-{at:%Y%m%d-%H%M%S}-{suffix}"
        lines = ["---", f"id: {receipt}", f"captured_at: {at:%Y-%m-%dT%H:%M:%SZ}", "source: claude-connector"]
        if title:
            lines.append(f"title: {json.dumps(title)}")
        if tags:
            lines.append(f"tags: {json.dumps(tags)}")
        path = os.path.join(self.inbox, f"{at:%Y}", f"{at:%m}", f"{at:%d}", f"{receipt}.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines + ["---", "", text, ""]))
        return receipt

    def triaged(self, *receipts):
        path = os.path.join(self.config, "inbox", "ledger.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            for receipt in receipts:
                f.write(json.dumps({"ts": "2027-01-04T10:00:00Z", "receipt": receipt, "outcome": "task",
                                    "detail": "punch list"}) + "\n")

    def brief(self):
        code, out, err = self.cli(b.main, "assemble", "--calendar-json", self.cal, "--as-of", "2027-01-04",
                                  "--stdout-only")
        self.assertEqual(code, 0, err)
        return out

    def section(self, out):
        if "## Captures" not in out:
            return None
        return out.split("## Captures\n\n", 1)[1].split("\n\n", 1)[0].splitlines()

    def test_no_inbox_folder_means_no_section(self):
        self.assertFalse(os.path.exists(self.inbox))
        self.assertIsNone(self.section(self.brief()))

    def test_nothing_waiting_means_no_section(self):
        os.makedirs(self.inbox)
        self.assertIsNone(self.section(self.brief()))
        self.triaged(self.capture(30, "aaaaa1"), self.capture(2, "aaaaa2"))
        self.assertIsNone(self.section(self.brief()))

    def test_waiting_shows_the_count_and_the_oldest_three(self):
        self.capture(1, "bbbbb1", title="Newest idea")
        self.capture(5, "bbbbb2", text="one two three four five six seven eight nine ten")
        self.capture(3, "bbbbb3", title="Middle idea")
        self.capture(4, "bbbbb4", title="Second oldest")
        self.triaged(self.capture(6, "bbbbb5", title="Already a task"))
        out = self.brief()
        self.assertEqual(self.section(out), [
            "- 4 waiting · triage: `bin/jetos inbox list --untriaged`",
            "  - one two three four five six seven eight … · 5h",
            "  - Second oldest · 4h",
            "  - Middle idea · 3h"])
        self.assertNotIn("Newest idea", out)
        self.assertNotIn("Already a task", out)
        self.assertNotIn("overdue", out)
        self.assertLess(out.index("## Punch list"), out.index("## Captures"))
        self.assertLess(out.index("## Captures"), out.index("## Intake queue"))

    def test_over_24_hours_is_marked_overdue(self):
        self.capture(50, "ccccc1", title="Old idea")
        self.capture(24, "ccccc2", title="Exactly a day")
        self.capture(23, "ccccc3", title="Fresh idea")
        self.assertEqual(self.section(self.brief()), [
            "- 3 waiting · triage: `bin/jetos inbox list --untriaged`",
            "  - Old idea · 2d 2h · ⚠ overdue",
            "  - Exactly a day · 1d 0h",
            "  - Fresh idea · 23h"])

    def test_probes_are_ignored(self):
        self.capture(72, "ddddd1", text="JetOS probe 1234", tags=["probe"])
        self.assertIsNone(self.section(self.brief()))
        self.capture(2, "ddddd2", title="Real one")
        self.assertEqual(self.section(self.brief()), [
            "- 1 waiting · triage: `bin/jetos inbox list --untriaged`",
            "  - Real one · 2h"])

    def test_an_unreadable_capture_says_so_instead_of_going_quiet(self):
        os.makedirs(os.path.join(self.inbox, "2027", "01", "04"))
        with open(os.path.join(self.inbox, "2027", "01", "04", "cap-20270104-100000-eeeee1.md"), "w") as f:
            f.write("no frontmatter here\n")
        lines = self.section(self.brief())
        self.assertEqual(len(lines), 1)
        self.assertIn("⚠ 1 problem(s)", lines[0])
        self.assertIn("bin/jetos inbox lint", lines[0])
