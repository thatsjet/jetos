"""Tests for loading the memory core at session start (ISA ISC-29)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import memory_core as mc  # noqa: E402


class CoreHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JETOS_MEMORY_DIR": self.tmp.name, "JETOS_STATE_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write_core(self, text):
        with open(os.path.join(self.tmp.name, "core.md"), "w") as f:
            f.write(text)

    def test_no_core_adds_nothing(self):
        self.assertIsNone(mc.check({"source": "startup"}))

    def test_core_loads_whole_with_its_path(self):
        self.write_core("# Core\n\n- Never write a protected phone number anywhere.")
        d = mc.check({"source": "startup"})
        self.assertEqual(d.action, "context")
        self.assertIn(os.path.join(self.tmp.name, "core.md"), d.reason)
        self.assertIn("Never write a protected phone number anywhere.", d.reason)

    def test_over_budget_core_loads_the_top_and_says_to_trim(self):
        self.write_core("- first rule stays\n" + "\n".join("- filler " + "word " * 20 for _ in range(20)))
        d = mc.check({"source": "compact"})
        self.assertIn("over its 300-word budget", d.reason)
        self.assertIn("- first rule stays", d.reason)
        self.assertLess(len(d.reason.split()), 340)

    def test_as_claude_code_runs_it(self):
        self.write_core("- A rule.")
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "memory_core.py")],
                           input=json.dumps({"hook_event_name": "SessionStart", "source": "startup"}),
                           capture_output=True, text=True, timeout=30, env={**os.environ})
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "SessionStart")
        self.assertIn("- A rule.", out["additionalContext"])


if __name__ == "__main__":
    unittest.main()
