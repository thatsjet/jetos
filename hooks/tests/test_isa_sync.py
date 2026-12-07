"""Tests for the ISA code-sync flag's Stop half (ISA ISC-34): record ISA-governed code changed without its ISA.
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
import isa_sync  # noqa: E402
from fake_transcript import Transcript  # noqa: E402
from jetos_hook import turn_tool_calls  # noqa: E402


def touch(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


class Repo(unittest.TestCase):
    """A throwaway tree: outer/ISA.md above the repo, repo/.git, repo/ISA.md, repo/app/ISA.md, repo/lib (no ISA of
    its own), repo/vendored with code_sync: off."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = os.path.realpath(self.tmp.name)
        self.outer_isa = touch(os.path.join(base, "ISA.md"), "# outer\n")
        self.repo = os.path.join(base, "repo")
        os.makedirs(os.path.join(self.repo, ".git"))
        self.root_isa = touch(os.path.join(self.repo, "ISA.md"), "# root\n")
        self.app_isa = touch(os.path.join(self.repo, "app", "ISA.md"), "# app\n")
        self.app_code = touch(os.path.join(self.repo, "app", "src", "main.py"))
        self.lib_code = touch(os.path.join(self.repo, "lib", "util.ts"))
        touch(os.path.join(self.repo, "vendored", "ISA.md"), "---\ncode_sync: off\n---\n# vendored\n")
        self.vendored_code = touch(os.path.join(self.repo, "vendored", "x.py"))
        self.env = mock.patch.dict(os.environ, {"JETOS_STATE_DIR": os.path.join(base, "state")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def owed(self, transcript, cwd=None):
        calls, _ = turn_tool_calls(transcript.save(self.tmp.name))
        return isa_sync.owed(calls, cwd)


class GoverningIsa(Repo):
    def test_the_nearest_isa_up_the_tree_governs(self):
        self.assertEqual(isa_sync.governing_isa(self.app_code), self.app_isa)
        self.assertEqual(isa_sync.governing_isa(self.lib_code), self.root_isa)

    def test_a_file_not_yet_on_disk_resolves_through_its_nearest_folder(self):
        self.assertEqual(isa_sync.governing_isa(os.path.join(self.repo, "app", "new", "deep", "mod.py")),
                         self.app_isa)

    def test_the_walk_stops_at_the_repo_root(self):
        os.remove(self.root_isa)
        self.assertIsNone(isa_sync.governing_isa(self.lib_code))  # outer/ISA.md is above the repo: not its ISA

    def test_a_git_file_marks_a_worktree_root(self):
        worktree = os.path.join(self.repo, "wt")
        touch(os.path.join(worktree, ".git"), "gitdir: elsewhere\n")
        self.assertIsNone(isa_sync.governing_isa(touch(os.path.join(worktree, "a.py"))))

    def test_records_and_off_isas_govern_nothing(self):
        self.assertIsNone(isa_sync.governing_isa(os.path.join(self.repo, "app", "README.md")))
        self.assertIsNone(isa_sync.governing_isa(self.app_isa))
        self.assertIsNone(isa_sync.governing_isa(self.vendored_code))
        self.assertIsNone(isa_sync.governing_isa("app/src/main.py"))  # a relative path can't be placed

    def test_an_isa_whose_body_mentions_code_sync_off_still_governs(self):
        touch(self.app_isa, "# app\n\ncode_sync: off\n")
        self.assertEqual(isa_sync.governing_isa(self.app_code), self.app_isa)


class Owed(Repo):
    def test_code_changed_without_its_isa_is_owed(self):
        t = Transcript().edit(self.app_code).write_file(self.lib_code)
        self.assertEqual(self.owed(t), {self.app_isa: [self.app_code], self.root_isa: [self.lib_code]})

    def test_editing_the_isa_in_the_same_turn_settles_it(self):
        t = Transcript().edit(self.app_code).edit(self.app_isa).edit(self.lib_code)
        self.assertEqual(self.owed(t), {self.root_isa: [self.lib_code]})

    def test_the_isa_edited_through_a_symlink_still_settles_it(self):
        link = os.path.join(os.path.realpath(self.tmp.name), "app-link")
        os.symlink(os.path.join(self.repo, "app"), link)
        t = Transcript().edit(self.app_code).edit(os.path.join(link, "ISA.md"))
        self.assertEqual(self.owed(t), {})

    def test_an_isa_alone_is_never_owed(self):
        self.assertEqual(self.owed(Transcript().edit(self.app_isa).edit(self.root_isa)), {})

    def test_only_successful_tool_edits_count(self):
        t = (Transcript().edit(self.app_code, error=True, result="String to replace not found")
             .edit(self.lib_code, answered=False)
             .bash(f"sed -i '' 's/a/b/' {self.app_code}", "")
             .edit(self.vendored_code)
             .edit(self.app_code, sidechain=True))
        self.assertEqual(self.owed(t), {})

    def test_the_isa_edit_must_succeed_too(self):
        t = Transcript().edit(self.app_code).edit(self.app_isa, error=True, result="String to replace not found")
        self.assertEqual(self.owed(t), {self.app_isa: [self.app_code]})

    def test_only_this_turn_counts(self):
        t = Transcript("first").edit(self.app_code).say("Done.").prompt("thanks")
        self.assertEqual(self.owed(t), {})

    def test_each_file_is_named_once_and_relative_paths_use_cwd(self):
        t = Transcript().edit(self.app_code).edit("app/src/main.py")
        self.assertEqual(self.owed(t, cwd=self.repo), {self.app_isa: [self.app_code]})


class Reminder(unittest.TestCase):
    def test_names_the_isa_from_home_and_the_files_from_the_isa(self):
        home = os.path.expanduser("~")
        line = isa_sync.reminder({f"{home}/work/app/ISA.md": [f"{home}/work/app/src/main.py"]})
        self.assertEqual(line, "Last turn changed code governed by ~/work/app/ISA.md (src/main.py) without editing that "
                               "ISA. If the change moved what done means, update its criteria.")

    def test_the_worst_case_stays_under_40_words(self):
        record = {f"/r/p{i}-{'x' * 40}/ISA.md": [f"/r/p{i}-{'x' * 40}/src/m{n}-{'y' * 40}.py" for n in range(9)]
                  for i in range(7)}
        line = isa_sync.reminder(record)
        self.assertLess(len(line.split()), 40)
        self.assertIn("+6 more", line)
        self.assertIn("and 5 more ISAs without editing those ISAs", line)


class Hook(Repo):
    def stop(self, transcript, session="s1", **extra):
        path = transcript if isinstance(transcript, str) else transcript.save(self.tmp.name)
        return isa_sync.check({"session_id": session, "transcript_path": path, "cwd": self.repo, **extra})

    def test_records_the_turn_and_never_blocks(self):
        self.assertIsNone(self.stop(Transcript().edit(self.app_code)))
        record = isa_sync.load_state()["s1"]
        self.assertEqual(record["owed"], {self.app_isa: [self.app_code]})

    def test_each_stop_replaces_the_sessions_record(self):
        t = Transcript().edit(self.app_code)
        self.stop(t)
        self.stop(t.say("Done.").prompt("thanks"))
        self.assertEqual(isa_sync.load_state()["s1"]["owed"], {})

    def test_the_second_pass_after_a_block_still_records(self):
        self.stop(Transcript().edit(self.app_code), stop_hook_active=True)
        self.assertEqual(isa_sync.load_state()["s1"]["owed"], {self.app_isa: [self.app_code]})

    def test_an_unreadable_transcript_records_nothing_owed(self):
        self.assertIsNone(self.stop(os.path.join(self.tmp.name, "missing.jsonl")))
        self.assertEqual(isa_sync.load_state()["s1"]["owed"], {})

    def test_state_keeps_only_recent_sessions(self):
        for i in range(isa_sync.KEEP_SESSIONS + 5):
            data = isa_sync.load_state()
            data[f"s{i}"] = {"owed": {}, "at": f"2026-12-07T00:{i // 60:02d}:{i % 60:02d}Z"}
            isa_sync.save_state(data)
        self.assertEqual(len(isa_sync.load_state()), isa_sync.KEEP_SESSIONS)

    def test_as_claude_code_runs_it(self):
        path = Transcript().edit(self.app_code).save(self.tmp.name)
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "isa_sync.py")], timeout=30, capture_output=True,
                           text=True, input=json.dumps({"hook_event_name": "Stop", "session_id": "s9",
                                                        "transcript_path": path, "cwd": self.repo}),
                           env={**os.environ})
        self.assertEqual((p.returncode, p.stdout), (0, ""))
        self.assertEqual(isa_sync.load_state()["s9"]["owed"], {self.app_isa: [self.app_code]})

    def test_garbage_input_tells_the_user_and_never_blocks(self):
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "isa_sync.py")], input="not json", timeout=30,
                           capture_output=True, text=True, env={**os.environ})
        out = json.loads(p.stdout)
        self.assertNotIn("decision", out)
        self.assertIn("isa_sync.py failed", out["systemMessage"])


if __name__ == "__main__":
    unittest.main()
