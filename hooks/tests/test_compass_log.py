"""Tests for the Compass quick state log hook (ISA ISC-38): shorthand typed as a whole prompt is logged and
acknowledged; every other prompt goes through untouched; nothing it hits can block a prompt."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import compass_log as cl  # noqa: E402
import jetos_compass as jc  # noqa: E402  (compass_log put compass/ on the path)

ACK = "Acknowledge in one line; don't analyze."


class CompassLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "compass")
        self.env = mock.patch.dict(os.environ, {"JETOS_COMPASS_DIR": self.dir, "JETOS_STATE_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def rows(self):
        path = os.path.join(self.dir, "state.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def prompt(self, text):
        return cl.check({"hook_event_name": "UserPromptSubmit", "prompt": text})

    def test_shorthand_is_logged_and_claude_only_acknowledges(self):
        d = self.prompt("E4 M3")
        self.assertEqual((d.action, d.reason), ("context", f"Compass logged: energy 4, mood 3. {ACK}"))
        self.assertEqual(self.prompt("e4 m3 w").reason, f"Compass logged: energy 4, mood 3, workout done. {ACK}")
        self.assertEqual(self.prompt("  W \n").reason, f"Compass logged: workout done. {ACK}")
        self.assertEqual([(r["raw"], r["values"]) for r in self.rows()],
                         [("E4 M3", {"energy": 4, "mood": 3}), ("e4 m3 w", {"energy": 4, "mood": 3, "workout": True}),
                          ("W", {"workout": True})])

    def test_ordinary_prompts_are_untouched(self):
        for text in ("fix the failing tests", "E4 is the plan", "S3 bucket policy", "go", "c", "y", "E7", "W2", "E",
                     "E4 E5", "E4M3", "", "   ", "E4 " * 30):
            with self.subTest(text=text):
                self.assertIsNone(self.prompt(text))
        for event in ({}, {"prompt": None}, {"prompt": ["E4"]}):
            self.assertIsNone(cl.check(event))
        self.assertEqual(self.rows(), [])

    def test_letters_from_config_are_honored(self):
        os.makedirs(self.dir)
        with open(os.path.join(self.dir, "config.toml"), "w") as f:
            f.write('[shorthand]\nH = { name = "health", min = 1, max = 5 }\n')
        self.assertEqual(self.prompt("H2 E3").reason, f"Compass logged: health 2, energy 3. {ACK}")

    def test_a_broken_config_says_shorthand_was_not_logged(self):
        os.makedirs(self.dir)
        with open(os.path.join(self.dir, "config.toml"), "w") as f:
            f.write("[shorthand\n")
        d = self.prompt("E4")
        self.assertEqual(d.action, "context")
        self.assertIn("Compass did NOT log this shorthand", d.reason)
        self.assertIn("isn't valid TOML", d.reason)
        self.assertIsNone(self.prompt("deploy the site"))
        self.assertEqual(self.rows(), [])

    def test_it_never_raises_or_blocks(self):
        with mock.patch.object(jc, "record_state", side_effect=OSError("disk full")):
            self.assertIsNone(self.prompt("E4"))
        with mock.patch.object(jc, "load_letters", side_effect=RuntimeError("bug")):
            self.assertIsNone(self.prompt("E4"))
        self.assertIsNone(cl.check(None))
        with open(os.path.join(self.tmp.name, "hooks.jsonl")) as f:
            errors = [json.loads(line) for line in f]
        self.assertEqual([e["error"] for e in errors], ["OSError", "RuntimeError", "AttributeError"])

    def test_runs_as_claude_code_runs_it(self):
        def hook(prompt):
            return subprocess.run([sys.executable, os.path.join(HOOKS, "compass_log.py")],
                                  input=json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": prompt}),
                                  capture_output=True, text=True, timeout=30, env={**os.environ})
        p = hook("E4 M3 W")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), {"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": f"Compass logged: energy 4, mood 3, workout done. {ACK}"}})
        p = hook("what's on my calendar today?")
        self.assertEqual((p.returncode, p.stdout), (0, ""))
        self.assertEqual(len(self.rows()), 1)


if __name__ == "__main__":
    unittest.main()
