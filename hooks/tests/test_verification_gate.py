"""Tests for the verification gate (ISA ISC-34): a claim that tests pass needs a passing test after the last edit.
Every transcript here is synthetic (fake_transcript.py)."""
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
import jetos_hook  # noqa: E402
import verification_gate as vg  # noqa: E402
from fake_transcript import (BUN_PASS, CARGO_PASS, GO_PASS, JEST_PASS, JETOS_CHECK_FAIL, JETOS_CHECK_PASS,  # noqa: E402
                             PYTEST_FAIL_PIPED, PYTEST_PASS, UNITTEST_FAIL, UNITTEST_PASS, Transcript)

CODE = "/work/app/parser.py"

CLAIMS = (
    "All tests pass.",
    "Tests are green.",
    "The tests passed.",
    "388 passed.",
    "Ran it: 14 passed in 0.3s.",
    "388/388 pass.",
    "All 9 checks pass.",
    "bin/jetos check passes all 9 checks.",
    "The suite is green.",
    "Everything is green.",
    "Verified it works.",
    "Confirmed it works as expected.",
    "The fix works.",
    "Fixed and tested.",
    "I've tested it.",
    "I tested the change and it works now.",
    "I fixed the parser, and all tests pass.",
    "No regressions, and all tests pass.",
    "Done: tests pass, lint is clean.",
    "When I ran pytest, all tests passed.",
    "- All 12 tests pass",
    "Tests pass?",
)
NOT_CLAIMS = {
    "question": ("Do the tests pass?", "All tests pass, right?", "So did the suite pass?",
                 "All tests pass, don't they?", "The tests are green, aren't they?", "14 passed, didn’t they?",
                 "All tests pass now, won't they?"),
    "negation": ("Not all tests pass.", "Tests don't pass yet.", "None of the tests pass."),
    "future, intent or hedge": ("I need to make all tests pass.", "The goal is to get all tests passing.",
                                "Hopefully all tests pass.", "Probably all tests pass now.",
                                "I'll run the tests next.", "The tests should pass now.", "I want the tests to pass.",
                         "You'll see the tests pass.", "Next, run pytest until all tests pass.",
                         "Let me check whether the tests pass.", "Run the tests and make sure they pass.",
                         "Make sure all tests pass.", "Check that all tests pass."),
    "conditional": ("If the fixture loads, the tests pass.", "The tests pass if you set FOO.",
                    "Assuming the cache is warm, all tests pass."),
    "someone else's result": ("CI says all tests pass.", "According to the PR, tests pass.",
                              "The subagent reported 14 passed.", "Earlier, all tests passed.",
                              "Tests passed in the previous turn.", "Tests already pass."),
    "honest downgrade": ("Edited, tests not run yet.", "Fixed and tested. Not re-run since the last edit.",
                         "All tests pass but I haven't re-run them after the last edit.",
                         "The new branch is untested."),
    "partial result": ("12 passed, 1 failed.",),
    "code, quotes and blockquotes": ("The phrase `all tests pass` is matched.", 'It catches "all tests pass".',
                                     "> All tests pass.", "```\n5 passed\n```"),
    "not about tests": ("Here is how it works.", "I edited the hook.", "Contests pass by."),
}


class Claims(unittest.TestCase):
    def test_each_claim_phrasing_is_a_claim(self):
        for text in CLAIMS:
            self.assertTrue(vg.claims(text), text)

    def test_guarded_phrasings_are_not_claims(self):
        for guard, texts in NOT_CLAIMS.items():
            for text in texts:
                self.assertEqual(vg.claims(text), [], f"{guard}: {text}")

    def test_a_downgrade_covers_its_own_claim_and_no_other(self):
        self.assertEqual(vg.claims("The parser is fixed and tested. The docs are untested."),
                         ["The parser is fixed and tested."])
        self.assertEqual(vg.claims("Fixed and tested. Not re-run since."), [])

    def test_each_claim_is_named_once(self):
        self.assertEqual(vg.claims("All tests pass.\nAll tests pass."), ["All tests pass."])


class Evidence(unittest.TestCase):
    def test_test_commands_are_found_where_a_command_starts(self):
        for command in ("pytest -q", "python3 -m unittest discover -s hooks/tests", "python3 -m pytest tests/",
                        "bin/jetos check hooks tests", "cd app && npm test", "PYTHONPATH=. python3 -m pytest",
                        "go test ./...", "cargo test", "bun test", "pnpm run test", "yarn test",
                        "python3 hooks/tests/test_parser.py", "time uv run pytest", "make test"):
            self.assertTrue(vg.test_runs(command), command)

    def test_a_test_word_that_isnt_a_command_is_not_a_test(self):
        for command in ("cat pytest.log", "echo 5 passed", 'echo "pytest"', "grep -n pytest README.md",
                        "git commit -m 'run pytest'", "ls tests"):
            self.assertEqual(vg.test_runs(command), [], command)

    def test_a_pass_needs_a_pass_line_and_no_failure(self):
        for output in (PYTEST_PASS, UNITTEST_PASS, JETOS_CHECK_PASS, GO_PASS, JEST_PASS, CARGO_PASS, BUN_PASS):
            self.assertTrue(vg.test_passed(output), output)
        for output in (PYTEST_FAIL_PIPED, UNITTEST_FAIL, JETOS_CHECK_FAIL, "collected 0 items\n", "",
                       "Ran 0 tests in 0.000s\n\nOK\n", "Ran 3 tests in 0.1s\n", "Command running in background"):
            self.assertFalse(vg.test_passed(output), output)

    def test_a_failure_count_alone_is_a_failure(self):
        # `pytest -q | tail -1` keeps only the summary: no FAILED line is left, just the count.
        for output in ("1 failed, 20 passed in 0.40s\n", "20 passed, 2 errors in 1.1s\n", "3 failing\n12 passing\n"):
            self.assertFalse(vg.test_passed(output), output)

    def test_shell_writes_to_source_files(self):
        self.assertEqual([p for _, p in vg.bash_writes("cat > app/x.py <<'EOF'\nprint('> b.py')\nEOF")],
                         ["app/x.py"])
        self.assertEqual([p for _, p in vg.bash_writes("echo y >> lib.ts")], ["lib.ts"])
        self.assertEqual([p for _, p in vg.bash_writes("printf x | tee -a run.sh")], ["run.sh"])
        self.assertEqual([p for _, p in vg.bash_writes("sed -i '' 's/a/b/' app/x.py app/y.go")],
                         ["app/x.py", "app/y.go"])
        self.assertEqual([p for _, p in vg.bash_writes("perl -pi -e 's/a/b/' x.rb")], ["x.rb"])

    def test_shell_commands_that_write_no_source_file(self):
        for command in ("pytest -q 2>&1 | tail -5", "python3 gen.py > out.txt", "ls > /dev/null",
                        'echo "a > b.py"', "sed -n 1,5p app/x.py", "sed -n 1p x.py | grep -i foo y.py",
                        "cat x.py", "git diff > change.patch"):
            self.assertEqual(vg.bash_writes(command), [], command)


class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JETOS_STATE_DIR": os.path.join(self.tmp.name, "state")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def gate(self, transcript, reply="Fixed the parser. All tests pass.", session="s1", **extra):
        path = transcript.save(self.tmp.name) if isinstance(transcript, Transcript) else transcript
        return vg.check({"session_id": session, "transcript_path": path, "last_assistant_message": reply, **extra})

    def assertBlocks(self, transcript, reply="Fixed the parser. All tests pass.", **extra):
        d = self.gate(transcript, reply, **extra)
        self.assertIsNotNone(d, "expected a block")
        self.assertEqual(d.action, "deny")
        return d

    # -- blocks --

    def test_real_case_edit_then_claim_with_only_an_earlier_run(self):
        # The slip this gate exists for: tests ran, then a last edit, then "all pass" without running them again.
        t = Transcript().edit(CODE).bash("pytest -q", PYTEST_PASS).edit(CODE)
        d = self.assertBlocks(t, "Fixed the empty-input case. All 14 tests pass.")
        self.assertIn('"All 14 tests pass."', d.reason)
        self.assertIn("parser.py", d.reason)
        self.assertIn("Run the tests now and report the real result", d.reason)
        self.assertIn("restate the claim honestly", d.reason)

    def test_an_edit_with_no_test_at_all_blocks(self):
        for claim in CLAIMS:
            with self.subTest(claim=claim):
                self.assertBlocks(Transcript().edit(CODE), claim)

    def test_a_failed_or_unanswered_test_is_no_evidence(self):
        cases = (
            Transcript().edit(CODE).bash("pytest -q", "Exit code 1\n1 failed", error=True),
            Transcript().edit(CODE).bash("pytest -q && ruff check .", PYTEST_PASS + "Exit code 1", error=True),
            Transcript().edit(CODE).bash("pytest -q | tail -2", PYTEST_FAIL_PIPED),
            Transcript().edit(CODE).bash("python3 -m unittest", UNITTEST_FAIL),
            Transcript().edit(CODE).bash("bin/jetos check", JETOS_CHECK_FAIL, error=True),
            Transcript().edit(CODE).bash("pytest -q", answered=False),
            Transcript().edit(CODE).bash("pytest --collect-only", "collected 14 items\n"),
            Transcript().edit(CODE).bash("echo 14 passed", "14 passed"),
            Transcript().edit(CODE).bash("cat pytest.log", PYTEST_PASS),
        )
        for n, t in enumerate(cases):
            with self.subTest(command=t.entries[-1]):
                self.assertBlocks(t, session=f"case-{n}")  # one session each, so dedupe can't hide a case

    def test_a_sub_agent_entry_is_not_this_sessions_evidence(self):
        t = Transcript().edit(CODE).bash("pytest -q", PYTEST_PASS, sidechain=True)
        self.assertBlocks(t)

    def test_a_shell_write_to_code_counts_as_an_edit(self):
        self.assertBlocks(Transcript().bash("cat > app/x.py <<'EOF'\nx = 1\nEOF", ""))
        self.assertBlocks(Transcript().bash("pytest -q", PYTEST_PASS).bash("sed -i '' 's/a/b/' app/x.py", ""),
                          session="s2")

    def test_a_write_after_the_test_in_the_same_command_blocks(self):
        self.assertBlocks(Transcript().bash("pytest -q && sed -i '' 's/a/b/' app/x.py", PYTEST_PASS))

    def test_an_unanswered_edit_still_counts(self):
        self.assertBlocks(Transcript().edit(CODE, answered=False))

    def test_a_pass_from_an_earlier_turn_does_not_cover_this_turns_edit(self):
        t = Transcript("first").edit(CODE).bash("pytest -q", PYTEST_PASS).say("Done.").prompt("one more fix").edit(CODE)
        self.assertBlocks(t)

    def test_a_malformed_line_in_an_earlier_turn_doesnt_stop_the_gate(self):
        t = Transcript("first").raw("{torn").prompt("next").edit(CODE)
        self.assertBlocks(t)

    def test_the_reason_names_every_new_claim_and_the_files(self):
        t = Transcript().edit(CODE).write_file("/work/app/lexer.py")
        d = self.assertBlocks(t, "The parser is fixed and tested.\nEverything is green.")
        self.assertIn('"The parser is fixed and tested."; "Everything is green."', d.reason)
        self.assertIn("parser.py, lexer.py", d.reason)

    # -- passes --

    def test_a_passing_test_after_the_last_edit_passes(self):
        for command, output in (("pytest -q", PYTEST_PASS), ("python3 -m unittest discover -s tests", UNITTEST_PASS),
                                ("bin/jetos check hooks tests", JETOS_CHECK_PASS), ("go test ./...", GO_PASS),
                                ("npm test", JEST_PASS), ("cargo test", CARGO_PASS), ("bun test", BUN_PASS)):
            with self.subTest(command=command):
                self.assertIsNone(self.gate(Transcript().edit(CODE).bash(command, output)))

    def test_a_write_then_test_in_one_command_passes(self):
        self.assertIsNone(self.gate(Transcript().bash("sed -i '' 's/a/b/' app/x.py && pytest -q", PYTEST_PASS)))

    def test_no_code_edit_this_turn_passes(self):
        for t in (Transcript(), Transcript().edit("/work/app/README.md"), Transcript().edit("/work/app/ISA.md"),
                  Transcript().edit(CODE, error=True, result="String to replace not found"),
                  Transcript().bash("python3 gen.py > out.txt", ""),
                  Transcript().bash('echo "x > y.py"', "x > y.py"),
                  Transcript().edit(CODE, sidechain=True),
                  Transcript("first").edit(CODE).say("Edited.").prompt("did it work?")):
            with self.subTest(entries=t.entries[1:]):
                self.assertIsNone(self.gate(t))

    def test_a_throwaway_script_in_the_temp_folder_is_not_the_work(self):
        probe = os.path.join(tempfile.gettempdir(), "probe_claims.py")
        t = Transcript().edit(CODE).bash("pytest -q", PYTEST_PASS).write_file(probe).bash(f"echo x > {probe}", "")
        self.assertIsNone(self.gate(t))
        self.assertBlocks(Transcript().edit(CODE).bash("pytest -q", PYTEST_PASS).write_file("/work/app/probe.py"))

    def test_a_sub_agent_this_turn_is_a_confounder(self):
        self.assertIsNone(self.gate(Transcript().edit(CODE).agent()))

    def test_guarded_phrasings_pass_even_with_an_untested_edit(self):
        for texts in NOT_CLAIMS.values():
            for text in texts:
                self.assertIsNone(self.gate(Transcript().edit(CODE), text), text)

    def test_the_loop_guard_passes_claude_codes_second_pass(self):
        self.assertIsNone(self.gate(Transcript().edit(CODE), stop_hook_active=True))

    def test_the_same_claim_blocks_once_a_turn(self):
        t = Transcript().edit(CODE)
        self.assertBlocks(t)
        self.assertIsNone(self.gate(t))
        d = self.assertBlocks(t, "Fixed the parser. All tests pass. Everything is green.")
        self.assertIn('"Everything is green."', d.reason)
        self.assertNotIn("All tests pass", d.reason)
        t.say("Fixed.").prompt("and the lexer?").edit(CODE)
        self.assertBlocks(t)  # a new turn: the same claim with no new evidence blocks again

    def test_with_no_claim_the_transcript_is_never_read(self):
        with mock.patch.object(vg, "turn_tool_calls", side_effect=AssertionError("read")):
            self.assertIsNone(vg.check({"session_id": "s1", "transcript_path": "/nowhere",
                                        "last_assistant_message": "I edited the hook."}))

    def test_the_reply_falls_back_to_the_transcript(self):
        t = Transcript().edit(CODE).say("Fixed. All tests pass.")
        path = t.save(self.tmp.name)
        d = vg.check({"session_id": "s1", "transcript_path": path})
        self.assertEqual(d.action, "deny")

    # -- fails open --

    def test_an_unreadable_transcript_tells_the_user_and_never_blocks(self):
        for path in (os.path.join(self.tmp.name, "missing.jsonl"), None, self.tmp.name):
            d = self.gate(path)
            self.assertEqual(d.action, "context", path)
            self.assertIn("verification gate couldn't run", d.reason)
        torn = Transcript().edit(CODE).raw('{"type": "assistant", "mess')
        d = self.gate(torn)
        self.assertEqual(d.action, "context")
        self.assertIn("not a transcript entry", d.reason)


class AsClaudeCodeRunsIt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, stdin):
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "verification_gate.py")], input=stdin,
                           capture_output=True, text=True, timeout=30,
                           env={**os.environ, "JETOS_STATE_DIR": os.path.join(self.tmp.name, "state")})
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout else None

    def test_blocks_with_a_reason(self):
        path = Transcript().edit(CODE).save(self.tmp.name)
        out = self.run_hook(json.dumps({"hook_event_name": "Stop", "session_id": "s1", "transcript_path": path,
                                        "last_assistant_message": "Done. All tests pass.", "stop_hook_active": False}))
        self.assertEqual(out["decision"], "block")
        self.assertIn("All tests pass", out["reason"])

    def test_a_clean_turn_prints_nothing(self):
        path = Transcript().edit(CODE).bash("pytest -q", PYTEST_PASS).save(self.tmp.name)
        self.assertIsNone(self.run_hook(json.dumps({"session_id": "s1", "transcript_path": path,
                                                    "last_assistant_message": "All tests pass."})))

    def test_garbage_input_tells_the_user_and_never_blocks(self):
        out = self.run_hook("not json")
        self.assertNotIn("decision", out)
        self.assertIn("verification_gate.py failed", out["systemMessage"])

    def test_its_own_crash_fails_open(self):
        with mock.patch.dict(os.environ, {"JETOS_STATE_DIR": self.tmp.name}), \
                mock.patch.object(vg, "turn_tool_calls", side_effect=RuntimeError("bug")):
            import io
            out = io.StringIO()
            jetos_hook.run(vg.check, "Stop", stdin=io.StringIO(json.dumps(
                {"session_id": "s1", "transcript_path": "x", "last_assistant_message": "All tests pass."})), stdout=out)
        rendered = json.loads(out.getvalue())
        self.assertNotIn("decision", rendered)
        self.assertIn("RuntimeError", rendered["systemMessage"])


if __name__ == "__main__":
    unittest.main()
