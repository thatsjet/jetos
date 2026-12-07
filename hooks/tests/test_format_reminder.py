"""Tests for the next-prompt format reminder (ISA ISC-31)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import format_reminder as fr  # noqa: E402
import reply_format as rf  # noqa: E402


class Reminder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JETOS_STATE_DIR": self.tmp.name})
        self.env.start()
        os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
        os.environ.pop("JETOS_HEADLESS", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def record(self, session, breaks):
        rf.save_state({session: {"breaks": breaks, "at": "2026-12-06T00:00:00Z"}})

    def test_a_broken_last_reply_gets_one_short_line(self):
        self.record("s1", ["closer 122 chars (spoken cap 110)", "3 em-dashes (max 2)"])
        d = fr.check({"session_id": "s1", "prompt": "next"})
        self.assertEqual(d.action, "context")
        self.assertIn("closer 122 chars (spoken cap 110); 3 em-dashes (max 2)", d.reason)
        self.assertIn(rf.RULE, d.reason)
        self.assertLessEqual(len(d.reason.split()), 60)

    def test_a_clean_last_reply_adds_nothing(self):
        self.record("s1", [])
        self.assertIsNone(fr.check({"session_id": "s1"}))

    def test_another_sessions_breaks_are_not_mentioned(self):
        self.record("other", ["no 🗣️ closer"])
        self.assertIsNone(fr.check({"session_id": "s1"}))

    def test_an_unreadable_record_never_blocks_the_prompt(self):
        with open(rf.state_path(), "w") as f:
            f.write("{not json")
        self.assertIsNone(fr.check({"session_id": "s1"}))
        with mock.patch.object(rf, "load_state", side_effect=OSError("disk")):
            self.assertIsNone(fr.check({"session_id": "s1"}))

    def test_headless_runs_get_nothing(self):
        self.record("s1", ["no 🗣️ closer"])
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            self.assertIsNone(fr.check({"session_id": "s1"}))

    def test_stop_then_prompt_as_claude_code_runs_them(self):
        def hook(name, event):
            return subprocess.run([sys.executable, os.path.join(HOOKS, name)], input=json.dumps(event),
                                  capture_output=True, text=True, timeout=30, env={**os.environ})
        hook("reply_format.py", {"hook_event_name": "Stop", "session_id": "s7", "last_assistant_message": "Done."})
        p = hook("format_reminder.py", {"hook_event_name": "UserPromptSubmit", "session_id": "s7", "prompt": "hi"})
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "UserPromptSubmit")
        self.assertIn("no 🗣️ closer", out["additionalContext"])


if __name__ == "__main__":
    unittest.main()
