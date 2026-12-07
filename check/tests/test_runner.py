"""Tests for the checks in check/runner.py (ISA ISC-3, 4, 8, 9). Each builds a small repo in a temp dir and
proves the check fails on the thing it exists to catch, and passes on the clean case."""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, CHECK)
import runner  # noqa: E402

ROOT = os.path.abspath(os.path.join(CHECK, ".."))

GOOD_HOOK = '''import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jetos_hook import run, deny

def check(event):
    return None

if __name__ == "__main__":
    raise SystemExit(run(check, "PreToolUse"))
'''
# Shadows jetos_hook.run with one that lets everything through: the check must catch this.
FAIL_OPEN_HOOK = '''import json

def run(check, event):
    print(json.dumps({}))
    return 0

def check(event):
    return None

if __name__ == "__main__":
    raise SystemExit(run(check, "PreToolUse"))
'''
NO_RUN_HOOK = 'print("{}")\n'
PASSING_TEST = "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"
FAILING_TEST = "import unittest\n\nclass T(unittest.TestCase):\n    def test_bad(self):\n        self.fail('x')\n"


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=runner.clean_env())


class TempRepo(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def hooks_with(self, manifest=None, **hooks):
        """manifest: {event: [hook names]} for install/jetos_install.py; default registers every hook as PreToolUse."""
        write(self.root, "hooks/jetos_hook.py", "")
        shutil.copy2(os.path.join(ROOT, "hooks", "jetos_hook.py"), os.path.join(self.root, "hooks", "jetos_hook.py"))
        write(self.root, "hooks/tests/test_jetos_hook.py", PASSING_TEST)
        for name, (source, with_test) in hooks.items():
            write(self.root, f"hooks/{name}.py", source)
            if with_test:
                write(self.root, f"hooks/tests/test_{name}.py", PASSING_TEST)
        if manifest is None:
            manifest = {"PreToolUse": list(hooks)}
        entries = {event: [("*", f"{n}.py", 10) for n in names] for event, names in manifest.items()}
        write(self.root, "install/jetos_install.py", f"MANIFEST = {entries!r}\n")


class Hooks(TempRepo):
    def test_a_good_hook_passes(self):
        self.hooks_with(good=(GOOD_HOOK, True))
        r = runner.check_hooks(self.root)
        self.assertTrue(r.ok, r.details)

    def test_a_hook_without_a_test_file_fails(self):
        self.hooks_with(good=(GOOD_HOOK, False))
        r = runner.check_hooks(self.root)
        self.assertFalse(r.ok)
        self.assertIn("hooks/good.py has no test file", "\n".join(r.details))

    def test_a_hook_that_lets_bad_input_through_fails(self):
        self.hooks_with(leaky=(FAIL_OPEN_HOOK, True))
        r = runner.check_hooks(self.root)
        self.assertFalse(r.ok)
        self.assertIn("must deny the call", "\n".join(r.details))

    def test_a_hook_that_skips_run_fails(self):
        self.hooks_with(bare=(NO_RUN_HOOK, True))
        r = runner.check_hooks(self.root)
        self.assertFalse(r.ok)
        self.assertIn("exactly one", "\n".join(r.details))

    def test_a_hook_that_crashes_on_import_fails(self):
        self.hooks_with(broken=("import no_such_module_anywhere\n" + GOOD_HOOK, True))
        r = runner.check_hooks(self.root)
        self.assertFalse(r.ok)
        self.assertIn("didn't load cleanly", "\n".join(r.details))

    def test_a_hook_nothing_installs_fails(self):
        self.hooks_with(manifest={}, good=(GOOD_HOOK, True))
        r = runner.check_hooks(self.root)
        self.assertFalse(r.ok)
        self.assertIn("hooks/good.py isn't in MANIFEST", "\n".join(r.details))

    def test_a_hook_installed_under_the_wrong_event_fails(self):
        self.hooks_with(manifest={"Stop": ["good"]}, good=(GOOD_HOOK, True))
        r = runner.check_hooks(self.root)
        self.assertIn("runs as PreToolUse but MANIFEST registers it under Stop", "\n".join(r.details))

    def test_installing_a_hook_that_does_not_exist_fails(self):
        self.hooks_with(manifest={"PreToolUse": ["good", "ghost"]}, good=(GOOD_HOOK, True))
        r = runner.check_hooks(self.root)
        self.assertIn("MANIFEST registers hooks/ghost.py, which doesn't exist", "\n".join(r.details))

    def test_the_real_hooks_pass(self):
        r = runner.check_hooks(ROOT)
        self.assertTrue(r.ok, r.details)


class Tests(TempRepo):
    def suites(self, hooks_test=PASSING_TEST):
        write(self.root, "hooks/tests/test_a.py", hooks_test)
        write(self.root, "capture/test_b.py", PASSING_TEST)
        write(self.root, "check/tests/test_c.py", PASSING_TEST)
        write(self.root, "memory/tests/test_d.py", PASSING_TEST)
        write(self.root, "statusline/tests/test_e.py", PASSING_TEST)
        write(self.root, "install/tests/test_f.py", PASSING_TEST)
        write(self.root, "ram/tests/test_g.py", PASSING_TEST)
        write(self.root, "voice/tests/test_h.py", PASSING_TEST)
        write(self.root, "compass/tests/test_i.py", PASSING_TEST)
        write(self.root, "inbox/tests/test_j.py", PASSING_TEST)
        write(self.root, "doctor/tests/test_k.py", PASSING_TEST)
        write(self.root, "claude/tests/test_l.py", PASSING_TEST)
        write(self.root, "lanes/tests/test_m.py", PASSING_TEST)

    def test_passing_suites_pass_and_are_counted(self):
        self.suites()
        r = runner.check_tests(self.root)
        self.assertTrue(r.ok, r.details)
        self.assertEqual(r.summary, "hooks 1, capture 1, check 1, memory 1, statusline 1, install 1, ram 1, voice 1, "
                                    "compass 1, inbox 1, doctor 1, claude 1, lanes 1")

    def test_a_failing_test_fails(self):
        self.suites(hooks_test=FAILING_TEST)
        r = runner.check_tests(self.root)
        self.assertFalse(r.ok)
        self.assertIn("suite hooks failed", "\n".join(r.details))

    def test_a_test_file_outside_every_suite_fails(self):
        self.suites()
        write(self.root, "hooks/tests/deeper/test_lost.py", PASSING_TEST)
        r = runner.check_tests(self.root)
        self.assertFalse(r.ok)
        self.assertIn("hooks/tests/deeper/test_lost.py isn't in any suite", "\n".join(r.details))

    def test_a_missing_suite_fails(self):
        write(self.root, "hooks/tests/test_a.py", PASSING_TEST)
        r = runner.check_tests(self.root)
        self.assertFalse(r.ok)
        self.assertIn("doesn't exist", "\n".join(r.details))

    def test_an_empty_suite_fails(self):
        self.suites()
        write(self.root, "capture/test_b.py", "import unittest\n")
        r = runner.check_tests(self.root)
        self.assertFalse(r.ok)
        self.assertIn("suite capture failed (0 tests ran)", "\n".join(r.details))

    def test_every_real_test_file_is_in_a_suite(self):
        self.assertEqual(runner.orphans(ROOT, runner.test_files(ROOT)), [])

    def test_a_helpers_worktree_copy_is_not_scanned(self):
        write(self.root, ".claude/worktrees/agent-1/hooks/tests/test_copy.py", PASSING_TEST)
        write(self.root, "notes/worktrees/test_real.py", PASSING_TEST)
        found = runner.test_files(self.root)
        self.assertNotIn(".claude/worktrees/agent-1/hooks/tests/test_copy.py", found)
        self.assertIn("notes/worktrees/test_real.py", found)


@unittest.skipUnless(shutil.which("gitleaks"), "gitleaks not installed")
class Secrets(TempRepo):
    # Built at runtime so this file holds no key-shaped string for the real repo's own scan to find.
    FAKE_KEY = "AKIA" + "QZ4R7TXW2MPL5KJD"

    def setUp(self):
        super().setUp()
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "t@example.invalid")
        git(self.root, "config", "user.name", "t")
        write(self.root, "README.md", "clean\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "clean")

    def test_a_clean_repo_passes(self):
        r = runner.check_secrets(self.root)
        self.assertTrue(r.ok, r.details)

    def test_a_key_in_the_working_tree_fails(self):
        write(self.root, "config.py", f'aws_access_key_id = "{self.FAKE_KEY}"\n')
        r = runner.check_secrets(self.root)
        self.assertFalse(r.ok)
        self.assertIn("config.py:1", "\n".join(r.details))
        self.assertNotIn(self.FAKE_KEY, "\n".join(r.details))

    def test_a_key_in_history_fails_even_after_it_is_deleted(self):
        write(self.root, "config.py", f'aws_access_key_id = "{self.FAKE_KEY}"\n')
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "oops")
        os.remove(os.path.join(self.root, "config.py"))
        git(self.root, "commit", "-qam", "remove it")
        r = runner.check_secrets(self.root)
        self.assertFalse(r.ok)
        self.assertIn("It's in history", "\n".join(r.details))

    def test_ignored_files_are_not_scanned(self):
        write(self.root, ".gitignore", "local.env\n")
        write(self.root, "local.env", f"KEY={self.FAKE_KEY}\n")
        r = runner.check_secrets(self.root)
        self.assertTrue(r.ok, r.details)


class Skills(TempRepo):
    SCRIPTED = '---\nname: ram\ndescription: "Daily sit-down."\n---\n\nRun `bin/jetos ram brief`.\n'
    PROSE = "---\nname: muse\ndescription: Thinks about things.\n---\n\nJust think hard.\n"

    def test_a_skill_that_runs_a_script_passes_and_counts_its_words(self):
        write(self.root, "plugin/skills/ram/SKILL.md", self.SCRIPTED)
        r = runner.check_skills(self.root)
        self.assertTrue(r.ok, r.details)
        self.assertEqual(r.summary, "1 skills run a script or carry an eval; descriptions 2 words")

    def test_a_prose_only_skill_fails_unless_it_has_an_eval(self):
        write(self.root, "plugin/skills/muse/SKILL.md", self.PROSE)
        r = runner.check_skills(self.root)
        self.assertFalse(r.ok)
        self.assertIn("runs no bin/jetos script and has no evals/ case", "\n".join(r.details))
        write(self.root, "plugin/skills/muse/evals/case-1.json", "{}")
        self.assertTrue(runner.check_skills(self.root).ok)

    def test_missing_frontmatter_or_file_fails(self):
        write(self.root, "plugin/skills/bare/SKILL.md", "Run bin/jetos x.\n")
        os.makedirs(os.path.join(self.root, "plugin", "skills", "empty"))
        details = "\n".join(runner.check_skills(self.root).details)
        self.assertIn("plugin/skills/bare/SKILL.md needs frontmatter", details)
        self.assertIn("plugin/skills/empty has no SKILL.md", details)

    def test_no_skills_folder_fails(self):
        self.assertFalse(runner.check_skills(self.root).ok)

    def test_the_real_skills_pass(self):
        r = runner.check_skills(ROOT)
        self.assertTrue(r.ok, r.details)


class Pushgate(TempRepo):
    def setUp(self):
        super().setUp()
        git(self.root, "init", "-q", "-b", "main")
        write(self.root, "githooks/pre-push", "#!/bin/sh\n")
        os.chmod(os.path.join(self.root, "githooks", "pre-push"), 0o755)

    def test_off_until_hooks_path_is_set(self):
        r = runner.check_pushgate(self.root)
        self.assertFalse(r.ok)
        self.assertIn("git config core.hooksPath githooks", "\n".join(r.details))
        git(self.root, "config", "core.hooksPath", "githooks")
        self.assertTrue(runner.check_pushgate(self.root).ok)

    def test_a_non_executable_hook_fails(self):
        git(self.root, "config", "core.hooksPath", "githooks")
        os.chmod(os.path.join(self.root, "githooks", "pre-push"), 0o644)
        self.assertFalse(runner.check_pushgate(self.root).ok)

    def test_an_absolute_path_to_this_repos_githooks_counts(self):
        # git sets an absolute core.hooksPath when a linked worktree is added
        git(self.root, "config", "core.hooksPath", os.path.join(self.root, "githooks"))
        self.assertTrue(runner.check_pushgate(self.root).ok)

    def test_an_absolute_path_elsewhere_does_not(self):
        other = os.path.join(self.root, "elsewhere", "githooks")
        os.makedirs(other)
        git(self.root, "config", "core.hooksPath", other)
        self.assertFalse(runner.check_pushgate(self.root).ok)


class Cli(unittest.TestCase):
    def test_a_crashing_check_counts_as_a_failure(self):
        out = io.StringIO()
        with mock.patch.object(runner, "check_hooks", side_effect=RuntimeError("boom")):
            self.assertFalse(runner.run_checks(ROOT, ["hooks"], out=out))
        self.assertIn("FAIL  hooks     the check itself crashed: RuntimeError: boom", out.getvalue())

    def test_a_missing_repo_fails_rather_than_passing(self):
        out = io.StringIO()
        self.assertFalse(runner.run_checks("/nonexistent/jetos", ["pushgate", "isa"], out=out))

    def test_unknown_argument_is_a_usage_error(self):
        self.assertEqual(runner.main(["check", "nope"]), 2)

    def test_budget_and_rules_are_checks_that_run_by_name(self):
        self.assertEqual(runner.CHECKS, ("isa", "hooks", "skills", "budget", "rules", "personal", "tests", "secrets",
                                         "pushgate"))
        for name in ("budget", "rules"):
            out = io.StringIO()
            with mock.patch.object(runner, f"check_{name}", return_value=runner.Result(name, True, "fine")) as fake:
                self.assertTrue(runner.run_checks(ROOT, [name], out=out))
            fake.assert_called_once_with(ROOT)
            self.assertEqual(out.getvalue(), f"ok    {name:<9} fine\njetos check: passed\n")

    def test_budget_without_an_installer_fails_instead_of_measuring_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = runner.check_budget(tmp)
            self.assertFalse(r.ok)
            self.assertIn("install/jetos_install.py not found", r.summary)
            self.assertEqual(runner.main(["budget"], root=tmp), 1)

    def test_the_budget_command_passes_its_arguments_through(self):
        with mock.patch.object(runner.budget, "main", return_value=0) as fake:
            self.assertEqual(runner.main(["budget", "rebaseline"]), 0)
        self.assertEqual(fake.call_args.args[0], ["rebaseline"])
        self.assertEqual(fake.call_args.args[1], ROOT)


if __name__ == "__main__":
    unittest.main()
