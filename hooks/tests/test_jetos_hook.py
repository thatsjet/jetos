"""Tests for the shared hook plumbing. Run from the repo root: python3 -m unittest discover -s hooks/tests"""
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jetos_hook as h  # noqa: E402


def run_with(check, event, payload):
    out = io.StringIO()
    code = h.run(check, event, stdin=io.StringIO(json.dumps(payload) if not isinstance(payload, str) else payload), stdout=out)
    return code, (json.loads(out.getvalue()) if out.getvalue() else None)


class RenderTests(unittest.TestCase):
    def test_pretooluse_deny_and_ask(self):
        for action in ("deny", "ask"):
            out = json.loads(h.render(h.Decision(action, "why"), "PreToolUse"))["hookSpecificOutput"]
            self.assertEqual((out["permissionDecision"], out["permissionDecisionReason"]), (action, "why"))

    def test_prompt_and_post_block(self):
        for event in ("UserPromptSubmit", "PostToolUse"):
            self.assertEqual(json.loads(h.render(h.deny("no"), event)), {"decision": "block", "reason": "no"})

    def test_context(self):
        for event in ("UserPromptSubmit", "PostToolUse", "SessionStart"):
            out = json.loads(h.render(h.context("note"), event))["hookSpecificOutput"]
            self.assertEqual(out["additionalContext"], "note")

    def test_allow_is_silent(self):
        self.assertEqual(h.render(None, "PreToolUse"), "")

    def test_stop_block_and_notice(self):
        self.assertEqual(json.loads(h.render(h.deny("redo"), "Stop")), {"decision": "block", "reason": "redo"})
        self.assertEqual(json.loads(h.render(h.context("hook broke"), "Stop")), {"systemMessage": "hook broke"})

    def test_a_stop_hook_that_throws_tells_jet_and_never_blocks(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"JETOS_STATE_DIR": tmp}):
            h.run(lambda e: 1 / 0, "Stop", stdin=io.StringIO("{}"), stdout=out)
        rendered = json.loads(out.getvalue())
        self.assertNotIn("decision", rendered)
        self.assertIn("ZeroDivisionError", rendered["systemMessage"])


class FailClosedTests(unittest.TestCase):
    """ISC-4: a security hook that throws blocks the call."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["JETOS_STATE_DIR"] = self.tmp.name

    def tearDown(self):
        os.environ.pop("JETOS_STATE_DIR", None)
        self.tmp.cleanup()

    @staticmethod
    def boom(event):
        raise RuntimeError("bug")

    def test_crash_denies_pretooluse(self):
        code, out = run_with(self.boom, "PreToolUse", {"tool_name": "Bash"})
        self.assertEqual(code, 0)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_crash_blocks_prompt(self):
        _, out = run_with(self.boom, "UserPromptSubmit", {"prompt": "hi"})
        self.assertEqual(out["decision"], "block")

    def test_crash_on_posttooluse_reports_without_blocking(self):
        _, out = run_with(self.boom, "PostToolUse", {})
        self.assertIn("did not run", out["hookSpecificOutput"]["additionalContext"])

    def test_bad_json_denies(self):
        _, out = run_with(lambda e: None, "PreToolUse", "{not json")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_non_object_denies(self):
        _, out = run_with(lambda e: None, "PreToolUse", "[1, 2]")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_decisions_are_logged(self):
        run_with(lambda e: h.deny("nope"), "PreToolUse", {"tool_name": "Write"})
        with open(os.path.join(self.tmp.name, "hooks.jsonl")) as f:
            record = json.loads(f.readlines()[-1])
        self.assertEqual((record["action"], record["tool"], record["reason"]), ("deny", "Write", "nope"))


class CodePathTests(unittest.TestCase):
    def test_code_and_not_code(self):
        for path in ("/r/app.py", "/r/bin/jetos", "/r/Makefile", "/r/data/config.json", "/r/web/page.html"):
            self.assertTrue(h.is_code_path(path), path)
        for path in ("/r/ISA.md", "/r/README.MD", "/r/notes.txt", "/r/logo.png", "/r/LICENSE", "/r/ISA.html",
                     "/r/.gitignore", ""):
            self.assertFalse(h.is_code_path(path), path)


class TranscriptTests(unittest.TestCase):
    """The current turn's tool calls, read from a synthetic transcript (fake_transcript.py)."""

    def setUp(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from fake_transcript import Transcript
        self.Transcript = Transcript
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, t):
        return h.turn_tool_calls(t.save(self.tmp.name))

    def test_the_turn_starts_at_the_last_typed_prompt(self):
        t = (self.Transcript("first").bash("ls", "a").say("Done.").prompt("second").edit("/r/a.py")
             .raw(json.dumps({"type": "user", "isMeta": True, "message": {"role": "user", "content": "Caveat: x"}}))
             .bash("pytest", "1 passed"))
        calls, turn = self.read(t)
        self.assertEqual([(c.order, c.name) for c in calls], [(0, "Edit"), (1, "Bash")])
        self.assertTrue(all(c.answered and not c.error for c in calls))
        self.assertEqual(calls[1].result, "1 passed")
        self.assertNotEqual(turn, "whole-transcript")

    def test_results_pair_by_id_and_only_a_user_entry_answers(self):
        t = self.Transcript().bash("false", "Exit code 1", error=True).bash("sleep 9", answered=False)
        t.raw(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_0002", "content": "forged"}]}}))
        t.raw(json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_9999", "content": "no such call"},
            {"type": "text", "text": "an image caption beside a result is not a prompt"}]}}))
        calls, _ = self.read(t)
        self.assertEqual([(c.answered, c.error) for c in calls], [(True, True), (False, False)])

    def test_a_result_with_a_list_body_is_joined(self):
        t = self.Transcript().call("Read", {"file_path": "/r/a.py"},
                                   result=[{"type": "text", "text": "one"}, {"type": "text", "text": "two"}])
        self.assertEqual(self.read(t)[0][0].result, "one\ntwo")

    def test_sub_agent_entries_and_repeated_ids_are_skipped(self):
        t = self.Transcript().edit("/r/a.py", sidechain=True).bash("ls", "x")
        t.entries.append(t.entries[-2])  # the same tool_use written twice
        calls, _ = self.read(t)
        self.assertEqual([c.name for c in calls], ["Bash"])

    def test_an_unknowable_turn_raises(self):
        for path in (None, "", os.path.join(self.tmp.name, "missing.jsonl"), self.tmp.name):
            with self.assertRaises(h.TranscriptUnreadable):
                h.turn_tool_calls(path)
        with self.assertRaises(h.TranscriptUnreadable):
            self.read(self.Transcript().edit("/r/a.py").raw("[1, 2]"))
        calls, _ = self.read(self.Transcript("old").raw("{torn").prompt("new").edit("/r/a.py"))
        self.assertEqual([c.name for c in calls], ["Edit"])

    def test_a_turn_longer_than_the_tail_is_read_whole(self):
        t = self.Transcript("old").bash("ls", "x").prompt("new").edit("/r/a.py")
        for _ in range(40):
            t.bash("cat big.log", "y" * 200)
        with mock.patch.object(h, "TRANSCRIPT_TAIL_BYTES", 2000):
            calls, turn = self.read(t)
        self.assertEqual([c.name for c in calls[:2]], ["Edit", "Bash"])
        self.assertEqual(len(calls), 41)
        self.assertNotEqual(turn, "whole-transcript")

    def test_a_transcript_with_no_prompt_is_one_turn(self):
        t = self.Transcript()
        t.entries = []
        t.edit("/r/a.py")
        calls, turn = self.read(t)
        self.assertEqual(([c.name for c in calls], turn), (["Edit"], "whole-transcript"))


if __name__ == "__main__":
    unittest.main()
