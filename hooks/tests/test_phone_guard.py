"""Tests for the phone-number guard (ISA ISC-16).

Every number here is a 555-01xx placeholder, the range reserved for fiction. Never put a real number in a
test; the guard protects real numbers through ~/.config/jetos/protected-numbers, which tests never read.
"""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import phone_guard as g  # noqa: E402

PROTECTED = "5035550123"   # stands in for the protected number
OTHER = "5035550188"       # a different placeholder that is not protected


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["JETOS_CONFIG_DIR"] = self.tmp.name
        os.environ["JETOS_STATE_DIR"] = self.tmp.name
        salt = secrets.token_bytes(16)
        with open(os.path.join(self.tmp.name, "protected-numbers"), "w") as f:
            f.write(f"# test fixture\n{salt.hex()}:{g.digest(salt, PROTECTED)}\n")

    def tearDown(self):
        os.environ.pop("JETOS_CONFIG_DIR", None)
        os.environ.pop("JETOS_STATE_DIR", None)
        self.tmp.cleanup()

    def decision(self, tool_name, tool_input):
        return g.check({"tool_name": tool_name, "tool_input": tool_input})


class BlocksTheNumber(GuardTest):
    def test_every_way_it_gets_written(self):
        forms = ["(503) 555-0123", "503-555-0123", "503.555.0123", "503 555 0123", "5035550123",
                 "+1 503 555 0123", "+1 (503) 555-0123", "1-503-555-0123", "tel:+15035550123",
                 '<a href="tel:5035550123">Call</a>']
        for form in forms:
            d = self.decision("Write", {"file_path": "/tmp/x.html", "content": f"Contact: {form}"})
            self.assertIsNotNone(d, form)
            self.assertEqual(d.action, "deny", form)

    def test_every_tool_that_writes(self):
        cases = [
            ("Edit", {"file_path": "a.md", "old_string": "x", "new_string": "call 503-555-0123"}),
            ("MultiEdit", {"file_path": "a.md", "edits": [{"old_string": "x", "new_string": "503.555.0123"}]}),
            ("Bash", {"command": "echo 'phone: 503 555 0123' >> README.md"}),
            ("Agent", {"prompt": "Put (503) 555-0123 in the footer"}),
            ("mcp__claude_ai_Gmail__create_draft", {"to": "a@b.c", "body": "<p>Reach me at 503-555-0123</p>"}),
        ]
        for tool, tool_input in cases:
            self.assertEqual(self.decision(tool, tool_input).action, "deny", tool)

    def test_reason_never_repeats_the_number(self):
        d = self.decision("Write", {"content": "503-555-0123"})
        self.assertNotRegex(d.reason, r"\d{3}")
        self.assertIn("protected phone number", d.reason)


class Redacts(GuardTest):
    """`jetos migrate` exports old notes through redact_protected (ISC-19)."""

    def test_every_form_is_replaced_and_counted(self):
        protected = g.load_protected()
        text = "Office (503) 555-0123, cell +1 503.555.0123, fax 503-555-0188."
        clean, count = g.redact_protected(text, protected)
        self.assertEqual(count, 2)
        self.assertNotIn("0123", clean)
        self.assertIn("503-555-0188", clean)
        self.assertIn(g.REDACTED, clean)
        self.assertFalse(g.contains_protected(clean, protected))

    def test_nothing_protected_changes_nothing(self):
        self.assertEqual(g.redact_protected("503-555-0123", []), ("503-555-0123", 0))


class AllowsEverythingElse(GuardTest):
    def test_other_numbers_and_digits(self):
        for text in ["call 503-555-0188", "order 12345678901234", "2026-12-06T19:15:46Z",
                     "cap-20261206-191546-75e44d", "ticket 00000000000000000000", "price $39.00"]:
            self.assertIsNone(self.decision("Write", {"content": text}), text)

    def test_no_protected_file_allows(self):
        os.remove(os.path.join(self.tmp.name, "protected-numbers"))
        self.assertIsNone(self.decision("Write", {"content": "503-555-0123"}))


class FailsClosed(GuardTest):
    def test_malformed_protected_file_raises(self):
        with open(os.path.join(self.tmp.name, "protected-numbers"), "a") as f:
            f.write("not-a-valid-line\n")
        with self.assertRaises(ValueError):
            self.decision("Write", {"content": "hello"})


class RealHookProcess(GuardTest):
    """The script as Claude Code runs it: event JSON on stdin, decision JSON on stdout."""

    def run_hook(self, event):
        env = {**os.environ, "JETOS_CONFIG_DIR": self.tmp.name, "JETOS_STATE_DIR": self.tmp.name}
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "phone_guard.py")], input=json.dumps(event),
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None

    def test_blocks_through_stdin(self):
        out = self.run_hook({"tool_name": "Write", "tool_input": {"content": "503-555-0123"}})
        self.assertEqual(out["permissionDecision"], "deny")

    def test_allows_through_stdin(self):
        self.assertIsNone(self.run_hook({"tool_name": "Write", "tool_input": {"content": "hello"}}))

    def test_add_refuses_without_a_terminal(self):
        env = {**os.environ, "JETOS_CONFIG_DIR": self.tmp.name}
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "phone_guard.py"), "--add"], input="5035550199\n",
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertIn("regular terminal", p.stderr)
        self.assertEqual(len(g.load_protected(os.path.join(self.tmp.name, "protected-numbers"))), 1)  # unchanged

    def test_corrupt_config_blocks_through_stdin(self):
        with open(os.path.join(self.tmp.name, "protected-numbers"), "a") as f:
            f.write("garbage\n")
        out = self.run_hook({"tool_name": "Write", "tool_input": {"content": "hello"}})
        self.assertEqual(out["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()
