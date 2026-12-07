"""Tests for the reply-format check (ISA ISC-31). The broken replies are real ones from 2026-12-06 that LifeOS's
own format check flagged, so JetOS must measure them the same way."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import reply_format as rf  # noqa: E402

CLEAN = """The mini is staying online.

- **The mini:** it hasn't slept since 3:26.

- **The watchdog:** no failures and no wakes.

🗣️ Assistant: The mini is staying awake and the watchdog is quiet."""

# LifeOS flagged: "closer 122 chars (spoken cap 110)".
REAL_LONG_CLOSER = ("The wake worked.\n\n"
                    "🗣️ Assistant: The wake worked, but the mini sleeps after a minute idle. Run the one-line fix, and "
                    "tell me where the Pi's playbooks live.")
# LifeOS flagged: "closer 111 chars (spoken cap 110)". One character over must still count.
REAL_ONE_OVER = ("Confirmed.\n\n🗣️ Assistant: The mini is staying awake and the watchdog is quiet. Next I'd build the "
                 "reply-format check and the memory core.")
# LifeOS flagged: "4 bullets with no blank line before them" (nested items packed together).
REAL_PACKED = """The mini should stay up now.

- **Recorded in the ISA as D9, with criteria ISC-29 to ISC-35:**
  - Your four answers.
  - LifeOS's permission rules carry over.
  - Everything the inventory marks "would feel off" gets a home.
  - ISC-35 is the Pi's wake watchdog.

- **Still open:**
  - Where do the Pi's Ansible playbooks live?
  - Say push when you want the 5 local commits on GitHub.

🗣️ Assistant: The mini had a 1-minute sleep setting until 3:21; it's fixed now."""


class Measures(unittest.TestCase):
    def test_a_clean_reply_breaks_nothing(self):
        self.assertEqual(rf.breaks(CLEAN), [])

    def test_real_long_closer(self):
        self.assertEqual(rf.breaks(REAL_LONG_CLOSER), ["closer 122 chars (spoken cap 110)"])

    def test_real_closer_one_char_over(self):
        self.assertEqual(rf.breaks(REAL_ONE_OVER), ["closer 111 chars (spoken cap 110)"])

    def test_real_packed_bullets(self):
        self.assertEqual(rf.breaks(REAL_PACKED), ["4 bullets with no blank line before them"])

    def test_no_closer(self):
        self.assertEqual(rf.breaks("Done."), ["no 🗣️ closer"])

    def test_closer_not_last(self):
        self.assertIn("the 🗣️ closer isn't the last line", rf.breaks("🗣️ Assistant: Done.\n\nOne more thing."))

    def test_em_dashes_count_in_prose_but_not_in_code(self):
        three = "A — b — c — d.\n\n🗣️ Assistant: Done."
        self.assertEqual(rf.breaks(three), ["3 em-dashes (max 2)"])
        in_code = "Run `a — b — c — d`.\n\n```\nx — y — z — w\n```\n\n🗣️ Assistant: Done."
        self.assertEqual(rf.breaks(in_code), [])

    def test_banned_word_in_prose_but_not_in_quotes_or_code(self):
        self.assertEqual(rf.breaks("Let's delve into it.\n\n🗣️ Assistant: Done."), ["banned word 'delve'"])
        self.assertEqual(rf.breaks('He wrote "let\'s delve in" and `delve`.\n\n🗣️ Assistant: Done.'), [])

    def test_line_cap_and_the_depth_exception(self):
        long = "\n".join(f"Line {i}." for i in range(16)) + "\n🗣️ Assistant: Done."
        self.assertEqual(rf.breaks(long), ["17 lines (cap 15)"])
        self.assertEqual(rf.breaks(long, cap=None), [])
        self.assertTrue(rf.DEPTH_RE.search("give me a detailed breakdown"))
        self.assertFalse(rf.DEPTH_RE.search("go ahead"))

    def test_blank_lines_between_bullets_pass(self):
        self.assertEqual(rf.packed_bullets("- a\n\n- b\n\n- c"), 0)
        self.assertEqual(rf.packed_bullets("- a\n- b\n- c"), 2)
        self.assertEqual(rf.packed_bullets("- a\n  - nested\n- b"), 0)


class BannedVocabulary(unittest.TestCase):
    """hooks/data/banned_vocab.json: JetOS's own list, read by reply_format.py."""

    def test_the_list_is_jetos_own_and_has_the_keys_the_reader_uses(self):
        with open(os.path.join(HOOKS, "data", "banned_vocab.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertTrue(data["source"].startswith("JetOS's own list"))
        self.assertTrue(data["vocab_regex"])
        self.assertTrue(all({"label", "pattern"} <= set(c) for c in data["collocations"]))

    def test_words_and_phrases_are_flagged_in_prose(self):
        for reply, found in [("The rollout was seamless.", "seamless"),
                             ("The docs form a tapestry of examples.", "tapestry"),
                             ("Furthermore, the hook runs first.", "furthermore"),
                             ("It's worth noting that the hook runs first.", "it's worth noting"),
                             ("I hope this helps with the fix.", "I hope this helps"),
                             ("Feel free to ask for more.", "feel free to")]:
            self.assertEqual(rf.first_banned(reply), found, reply)

    def test_ordinary_engineering_prose_is_not_flagged(self):
        for reply in ["Navigate to the folder and run the tests.", "The variable name has an underscore.",
                      "The cache keeps the last 50 sessions, and the watchdog restarts it.",
                      "Removed the dead branch; the parser now handles empty input.",
                      "Three tests failed, so I fixed the regex and reran them."]:
            self.assertIsNone(rf.first_banned(reply), reply)


class Transcript(unittest.TestCase):
    def write(self, entries):
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        f.write("\n".join(json.dumps(e) for e in entries) + "\n")
        f.close()
        self.addCleanup(os.remove, f.name)
        return f.name

    def test_last_prompt_skips_tool_results_and_injections(self):
        path = self.write([
            {"type": "user", "message": {"content": "write me a detailed report"}},
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1"}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "1"}]}},
            {"type": "user", "isMeta": True, "message": {"content": "Caveat: the messages below were generated "
                                                                    "by the user while running local commands."}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Report."}]}},
        ])
        entries = rf._entries(path)
        self.assertEqual(rf.last_prompt(entries), "write me a detailed report")
        self.assertEqual(rf.last_reply(entries), "Report.")


class Hook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JETOS_STATE_DIR": self.tmp.name}, clear=False)
        self.env.start()
        os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
        os.environ.pop("JETOS_HEADLESS", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_records_breaks_per_session_and_never_blocks(self):
        self.assertIsNone(rf.check({"session_id": "s1", "last_assistant_message": REAL_LONG_CLOSER}))
        self.assertIsNone(rf.check({"session_id": "s2", "last_assistant_message": CLEAN}))
        state = rf.load_state()
        self.assertEqual(state["s1"]["breaks"], ["closer 122 chars (spoken cap 110)"])
        self.assertEqual(state["s2"]["breaks"], [])

    def test_asking_for_depth_lifts_the_line_cap_for_that_reply(self):
        long = "\n".join(f"Line {i}." for i in range(20)) + "\n🗣️ Assistant: Done."
        for prompt, expected in (("give me a detailed breakdown", []), ("go ahead", ["21 lines (cap 15)"])):
            path = os.path.join(self.tmp.name, "t.jsonl")
            with open(path, "w") as f:
                f.write(json.dumps({"type": "user", "message": {"content": prompt}}) + "\n")
            rf.check({"session_id": "s1", "transcript_path": path, "last_assistant_message": long})
            self.assertEqual(rf.load_state()["s1"]["breaks"], expected, prompt)

    def test_an_empty_reply_records_nothing(self):
        rf.check({"session_id": "s1", "last_assistant_message": "  "})
        self.assertEqual(rf.load_state(), {})

    def test_headless_runs_are_skipped(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            rf.check({"session_id": "s1", "last_assistant_message": "no closer"})
        self.assertEqual(rf.load_state(), {})

    def test_state_keeps_only_recent_sessions(self):
        for i in range(rf.KEEP_SESSIONS + 5):
            data = rf.load_state()
            data[f"s{i}"] = {"breaks": [], "at": f"2026-12-06T00:{i // 60:02d}:{i % 60:02d}Z"}
            rf.save_state(data)
        self.assertEqual(len(rf.load_state()), rf.KEEP_SESSIONS)

    def test_as_claude_code_runs_it(self):
        event = {"hook_event_name": "Stop", "session_id": "s9", "last_assistant_message": REAL_PACKED}
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "reply_format.py")], input=json.dumps(event),
                           capture_output=True, text=True, timeout=30, env={**os.environ})
        self.assertEqual((p.returncode, p.stdout), (0, ""))
        self.assertEqual(rf.load_state()["s9"]["breaks"], ["4 bullets with no blank line before them"])


if __name__ == "__main__":
    unittest.main()
