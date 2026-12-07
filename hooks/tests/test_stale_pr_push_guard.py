"""Tests for the stale-PR push guard (port of StalePrPushGuard.hook.ts).

gh and git are never run in the unit tests: check() takes a runner, and these tests hand it a fake. The one
subprocess test puts a stub `gh` script first on PATH, so nothing touches the network either.
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import stale_pr_push_guard as g  # noqa: E402

MERGED = [{"number": 324, "state": "MERGED"}]
CLOSED = [{"number": 77, "state": "CLOSED"}]
OPEN = [{"number": 400, "state": "OPEN"}]


class FakeRunner:
    """Stands in for git and gh. `prs` maps branch name -> list of PR dicts (None = gh fails)."""

    def __init__(self, prs=None, head="feat/current", gh_ok=True, gh_out=None):
        self.prs, self.head, self.gh_ok, self.gh_out = prs or {}, head, gh_ok, gh_out
        self.calls = []

    def __call__(self, argv, cwd, timeout=6):
        self.calls.append((list(argv), cwd))
        if argv[:3] == ["git", "rev-parse", "--abbrev-ref"]:
            return True, self.head
        if argv[:3] == ["gh", "pr", "list"]:
            if not self.gh_ok:
                return False, ""
            if self.gh_out is not None:
                return True, self.gh_out
            return True, json.dumps(self.prs.get(argv[argv.index("--head") + 1], []))
        raise AssertionError(f"unexpected command {argv}")

    def gh_calls(self):
        return [c for c in self.calls if c[0][0] == "gh"]


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {k: os.environ.get(k) for k in ("JETOS_STATE_DIR", "JETOS_CONFIG_DIR")}
        os.environ.update(JETOS_STATE_DIR=self.tmp.name, JETOS_CONFIG_DIR=self.tmp.name)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def push(self, command, runner, cwd="/work/app"):
        return g.check({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}, runner=runner)


class BlocksPushesToDeadBranches(GuardTest):
    def test_the_324_race_from_2026_08_24(self):
        runner = FakeRunner({"feat/323-sitrep-escalation": MERGED})
        d = self.push("git push origin feat/323-sitrep-escalation", runner)
        self.assertEqual(d.action, "deny")
        self.assertIn("PR #324", d.reason)
        self.assertIn("MERGED", d.reason)
        self.assertIn("feat/323-sitrep-escalation", d.reason)
        self.assertIn("cherry-pick", d.reason)
        self.assertIn("STALE_PR_PUSH_OK=1", d.reason)

    def test_closed_prs_block_too(self):
        d = self.push("git push origin feat/x", FakeRunner({"feat/x": CLOSED}))
        self.assertEqual(d.action, "deny")
        self.assertIn("CLOSED", d.reason)

    def test_every_push_shape(self):
        runner_for = lambda: FakeRunner({"feat/x": MERGED}, head="feat/x")  # noqa: E731
        cmds = [
            "git push origin feat/x",
            "git push -u origin feat/x",
            "git push --force-with-lease origin feat/x",
            "git push -f origin feat/x",
            "git push origin feat/x:feat/x",
            "git push origin HEAD:feat/x",
            "git push origin +feat/x",
            "git push origin HEAD:refs/heads/feat/x",
            "git -C /work/other push origin feat/x",
            "git -c core.sshCommand=ssh push origin feat/x",
            "git --no-pager push origin feat/x",
            "git push -o ci.skip origin feat/x",
            "cd /work/app && git push origin feat/x && echo done",
            "GIT_TRACE=1 git push origin feat/x",
            "git push",
            "git push origin",
            "git push -u origin",
        ]
        for c in cmds:
            d = self.push(c, runner_for())
            self.assertIsNotNone(d, c)
            self.assertEqual(d.action, "deny", c)

    def test_a_bare_push_checks_the_current_branch(self):
        runner = FakeRunner({"feat/current": MERGED})
        self.assertEqual(self.push("git push", runner).action, "deny")
        self.assertEqual(runner.calls[0][0], ["git", "rev-parse", "--abbrev-ref", "HEAD"])
        self.assertEqual(runner.gh_calls()[0][0][4], "feat/current")

    def test_every_push_in_a_chain_is_checked(self):
        runner = FakeRunner({"feat/dead": MERGED, "feat/live": OPEN})
        d = self.push("git push origin feat/live && git push origin feat/dead", runner)
        self.assertEqual(d.action, "deny")
        self.assertIn("feat/dead", d.reason)

    def test_git_dash_C_sets_the_directory_gh_runs_in(self):
        runner = FakeRunner({"feat/x": MERGED})
        self.push("git -C /work/other push origin feat/x", runner)
        self.assertEqual(runner.gh_calls()[0][1], "/work/other")
        runner = FakeRunner({"feat/x": MERGED})
        self.push("git -C sub push origin feat/x", runner, cwd="/work/app")
        self.assertEqual(runner.gh_calls()[0][1], "/work/app/sub")

    def test_asks_gh_about_all_states(self):
        runner = FakeRunner({"feat/x": OPEN})
        self.push("git push origin feat/x", runner)
        argv = runner.gh_calls()[0][0]
        self.assertEqual(argv[:6], ["gh", "pr", "list", "--head", "feat/x", "--state"])
        self.assertEqual(argv[6], "all")


class AllowsEverythingElse(GuardTest):
    def test_open_pr_branches_pass(self):
        self.assertIsNone(self.push("git push origin feat/x", FakeRunner({"feat/x": OPEN})))
        self.assertIsNone(self.push("git push -u origin feat/x", FakeRunner({"feat/x": OPEN})))

    def test_an_open_pr_beside_old_closed_ones_passes(self):
        prs = [{"number": 9, "state": "CLOSED"}, {"number": 8, "state": "MERGED"}, {"number": 10, "state": "OPEN"}]
        self.assertIsNone(self.push("git push origin feat/x", FakeRunner({"feat/x": prs})))

    def test_branches_with_no_pr_pass(self):
        self.assertIsNone(self.push("git push -u origin feat/brand-new", FakeRunner({})))

    def test_main_and_master_pass(self):
        runner = FakeRunner({"main": MERGED, "master": MERGED})
        for c in ["git push origin main", "git push origin master", "git push origin HEAD:main"]:
            self.assertIsNone(self.push(c, runner), c)
        self.assertEqual(runner.gh_calls(), [])

    def test_tag_pushes_and_deletions_are_out_of_scope(self):
        runner = FakeRunner({"feat/x": MERGED, "v1.2.3": MERGED}, head="feat/x")
        cmds = ["git push --tags", "git push origin --tags", "git push origin refs/tags/v1.2.3",
                "git push origin --delete feat/x", "git push origin -d feat/x", "git push origin :feat/x"]
        for c in cmds:
            self.assertIsNone(self.push(c, runner), c)
        self.assertEqual(runner.calls, [])

    def test_override_skips_everything(self):
        runner = FakeRunner({"feat/x": MERGED})
        self.assertIsNone(self.push("STALE_PR_PUSH_OK=1 git push origin feat/x", runner))
        self.assertEqual(runner.calls, [])

    def test_commands_that_are_not_pushes(self):
        runner = FakeRunner({"feat/x": MERGED}, head="feat/x")
        cmds = ["git status", "git pull origin feat/x", "git fetch", "git commit -m 'fix: thing'", "gh pr merge 5",
                "git log --oneline", "npm test", "git stash push -m x", "ls"]
        for c in cmds:
            self.assertIsNone(self.push(c, runner), c)
        self.assertEqual(runner.calls, [])

    def test_detached_head_and_other_tools_pass(self):
        self.assertIsNone(self.push("git push", FakeRunner(head="HEAD")))
        self.assertIsNone(g.check({"tool_name": "Write", "tool_input": {"command": "git push origin feat/x"}},
                                  runner=FakeRunner({"feat/x": MERGED})))
        self.assertIsNone(g.check({"tool_name": "Bash", "tool_input": {}}, runner=FakeRunner()))

    def test_decision_never_touches_the_network_in_tests(self):
        def boom(*a, **k):
            raise AssertionError("tests must not run a real command")
        original = g.run_command
        g.run_command = boom
        try:
            self.assertIsNone(self.push("git push --tags", runner=None))
            self.assertIsNone(self.push("STALE_PR_PUSH_OK=1 git push origin feat/x", runner=None))
        finally:
            g.run_command = original


class WhenPrStateCannotBeDetermined(GuardTest):
    """gh missing, offline or confused: ask the user. Neither a silent allow nor a wedging deny."""

    def assertAsks(self, d):
        self.assertIsNotNone(d)
        self.assertEqual(d.action, "ask")
        self.assertIn("feat/x", d.reason)
        self.assertIn("STALE_PR_PUSH_OK=1", d.reason)

    def test_gh_missing_offline_or_timed_out(self):
        self.assertAsks(self.push("git push origin feat/x", FakeRunner(gh_ok=False)))

    def test_unreadable_gh_output(self):
        for out in ("", "not json", "{}", '"x"', "[1, 2]", "null"):
            self.assertAsks(self.push("git push origin feat/x", FakeRunner(gh_out=out)))

    def test_the_real_runner_reports_a_missing_program_as_failure(self):
        ok, out = g.run_command(["definitely-not-a-real-program-xyz"], "/tmp")
        self.assertEqual((ok, out), (False, ""))
        ok, _ = g.run_command(["true"], "/definitely/not/a/dir")
        self.assertFalse(ok)


class FailsClosed(GuardTest):
    def test_unreadable_command_is_denied(self):
        d = g.check({"tool_name": "Bash", "tool_input": {"command": ["git", "push"]}}, runner=FakeRunner())
        self.assertEqual(d.action, "deny")

    def test_a_runner_crash_propagates_so_run_denies(self):
        def crash(*a, **k):
            raise RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            self.push("git push origin feat/x", crash)


class RealHookProcess(GuardTest):
    """The script as Claude Code runs it, with a stub gh first on PATH."""

    def stub_gh(self, body):
        bin_dir = os.path.join(self.tmp.name, "bin")
        os.makedirs(bin_dir, exist_ok=True)
        path = os.path.join(bin_dir, "gh")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
        return bin_dir

    def run_hook(self, event, path):
        env = {**os.environ, "PATH": path, "JETOS_CONFIG_DIR": self.tmp.name, "JETOS_STATE_DIR": self.tmp.name}
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "stale_pr_push_guard.py")], input=json.dumps(event),
                           capture_output=True, text=True, env=env, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None

    def event(self, command):
        return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.tmp.name}

    def test_blocks_a_merged_pr_branch_through_stdin(self):
        bin_dir = self.stub_gh("""echo '[{"number":324,"state":"MERGED"}]'""")
        out = self.run_hook(self.event("git push origin feat/323-sitrep-escalation"), bin_dir + ":/usr/bin:/bin")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("PR #324", out["permissionDecisionReason"])

    def test_allows_an_open_pr_branch_through_stdin(self):
        bin_dir = self.stub_gh("""echo '[{"number":401,"state":"OPEN"}]'""")
        self.assertIsNone(self.run_hook(self.event("git push -u origin feat/x"), bin_dir + ":/usr/bin:/bin"))

    def test_asks_when_gh_is_missing_through_stdin(self):
        out = self.run_hook(self.event("git push origin feat/x"), os.path.join(self.tmp.name, "no-gh-here"))
        self.assertEqual(out["permissionDecision"], "ask")

    def test_garbage_input_blocks_through_stdin(self):
        env = {**os.environ, "JETOS_CONFIG_DIR": self.tmp.name, "JETOS_STATE_DIR": self.tmp.name}
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "stale_pr_push_guard.py")], input="not json",
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()
