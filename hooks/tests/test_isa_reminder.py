"""Tests for the ISA code-sync flag's prompt half (ISA ISC-34): one short line on the next prompt."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.join(HERE, "..")
sys.path.insert(0, HOOKS)
sys.path.insert(0, HERE)
import isa_reminder  # noqa: E402
import isa_sync  # noqa: E402
from fake_transcript import Transcript  # noqa: E402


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

    def record(self, session, owed):
        isa_sync.save_state({session: {"owed": owed, "at": "2026-12-07T00:00:00Z"}})

    def test_an_owed_isa_gets_one_short_line(self):
        self.record("s1", {"/r/app/ISA.md": ["/r/app/src/main.py", "/r/app/src/cli.py"]})
        d = isa_reminder.check({"session_id": "s1", "prompt": "next"})
        self.assertEqual(d.action, "context")
        self.assertIn("/r/app/ISA.md (src/main.py, src/cli.py)", d.reason)
        self.assertLess(len(d.reason.split()), 40)

    def test_nothing_owed_adds_nothing(self):
        self.record("s1", {})
        self.assertIsNone(isa_reminder.check({"session_id": "s1"}))
        self.assertIsNone(isa_reminder.check({"session_id": "never-recorded"}))

    def test_another_sessions_record_is_not_mentioned(self):
        self.record("other", {"/r/app/ISA.md": ["/r/app/a.py"]})
        self.assertIsNone(isa_reminder.check({"session_id": "s1"}))

    def test_an_unreadable_record_never_blocks_the_prompt(self):
        with open(isa_sync.state_path(), "w") as f:
            f.write("{not json")
        self.assertIsNone(isa_reminder.check({"session_id": "s1"}))
        self.record("s1", {"/r/app/ISA.md": "not a list"})
        self.assertIsNone(isa_reminder.check({"session_id": "s1"}))
        with mock.patch.object(isa_sync, "load_state", side_effect=OSError("disk")):
            self.assertIsNone(isa_reminder.check({"session_id": "s1"}))

    def test_headless_runs_get_nothing(self):
        self.record("s1", {"/r/app/ISA.md": ["/r/app/a.py"]})
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            self.assertIsNone(isa_reminder.check({"session_id": "s1"}))

    def test_stop_then_prompt_as_claude_code_runs_them(self):
        repo = os.path.join(os.path.realpath(self.tmp.name), "repo")
        os.makedirs(os.path.join(repo, ".git"))
        with open(os.path.join(repo, "ISA.md"), "w") as f:
            f.write("# ISA\n")
        transcript = Transcript().edit(os.path.join(repo, "app.py")).save(self.tmp.name)

        def hook(name, event):
            return subprocess.run([sys.executable, os.path.join(HOOKS, name)], input=json.dumps(event),
                                  capture_output=True, text=True, timeout=30, env={**os.environ})

        stop = hook("isa_sync.py", {"hook_event_name": "Stop", "session_id": "s1", "transcript_path": transcript})
        self.assertEqual((stop.returncode, stop.stdout), (0, ""))
        prompt = hook("isa_reminder.py", {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "go"})
        line = json.loads(prompt.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f"{os.path.join(repo, 'ISA.md').replace(os.path.expanduser('~'), '~', 1)} (app.py)", line)

    def test_garbage_input_blocks_like_every_prompt_hook(self):
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "isa_reminder.py")], input="not json", timeout=30,
                           capture_output=True, text=True, env={**os.environ})
        self.assertEqual(json.loads(p.stdout)["decision"], "block")


if __name__ == "__main__":
    unittest.main()
