"""Tests for per-prompt memory pointers (ISA ISC-29)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import memory_recall as mr  # noqa: E402
import jetos_memory  # noqa: E402  (memory_recall put memory/ on the path)

SENTINEL = ('---\ntitle: "Always-on topology: Garage mini plus one read-only Pi sentinel"\n---\n\n'
            "The Garage mini is the engine room. One Raspberry Pi with a read-only SD card sits on the "
            "Garage network as a sentinel, watching the mini and waking it.")
FILLER = ["# Pool controller\n\nPentair ScreenLogic pool control and freeze watch.",
          "# Outbox drainer\n\nThe outbox drainer sends queued email for the app.",
          "# Pricing\n\nPrice by safety team size, not congregation size.",
          "# Ham radio\n\nRepeater Scout confirms live repeaters on a drive."]


class RecallHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        notes = os.path.join(self.tmp.name, "notes")
        os.makedirs(notes)
        for i, text in enumerate([SENTINEL, *FILLER]):
            with open(os.path.join(notes, f"note-{i}.md"), "w") as f:
                f.write(text)
        self.env = mock.patch.dict(os.environ, {"JETOS_MEMORY_DIR": self.tmp.name, "JETOS_STATE_DIR": self.tmp.name})
        self.env.start()
        self.floor = mock.patch.object(jetos_memory, "RECALL_MIN_SCORE", 1.0)
        self.floor.start()

    def tearDown(self):
        self.floor.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_a_strong_match_gets_a_short_pointer(self):
        d = mr.check({"prompt": "is the pi in garage still watching the mini?"})
        self.assertEqual(d.action, "context")
        self.assertIn("Always-on topology", d.reason)
        self.assertIn(os.path.join(self.tmp.name, "notes", "note-0.md"), d.reason)
        self.assertIn("The Garage mini is the engine room.", d.reason)
        self.assertNotIn("watching the mini and waking it", d.reason)  # first sentence only, not the note
        self.assertLessEqual(len(d.reason.split()), 100)

    def test_short_prompts_get_nothing(self):
        for prompt in ("push", "go ahead", "continue", ""):
            self.assertIsNone(mr.check({"prompt": prompt}), prompt)

    def test_a_weak_match_stays_out_at_the_real_threshold(self):
        with mock.patch.object(jetos_memory, "RECALL_MIN_SCORE", 12.0):
            self.assertIsNone(mr.check({"prompt": "pool"}))

    def test_a_search_failure_never_blocks_the_prompt(self):
        with mock.patch.object(jetos_memory, "load", side_effect=OSError("disk")):
            self.assertIsNone(mr.check({"prompt": "is the pi in garage still watching the mini?"}))

    def test_no_notes_folder_adds_nothing(self):
        with mock.patch.dict(os.environ, {"JETOS_MEMORY_DIR": os.path.join(self.tmp.name, "missing")}):
            self.assertIsNone(mr.check({"prompt": "is the pi in garage still watching the mini?"}))

    def test_as_claude_code_runs_it(self):
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "memory_recall.py")],
                           input=json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "push"}),
                           capture_output=True, text=True, timeout=30, env={**os.environ})
        self.assertEqual((p.returncode, p.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
