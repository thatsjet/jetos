"""Tests for the pre-push gate (ISA ISC-8): the decision logic, then real pushes to a local remote."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, CHECK)
import prepush  # noqa: E402
import runner  # noqa: E402

ROOT = os.path.abspath(os.path.join(CHECK, ".."))
HEAD = "a" * 40
OTHER = "b" * 40
REMOTE = "c" * 40
Z = prepush.ZERO


def line(local_sha, remote_sha=REMOTE, ref="refs/heads/main"):
    return f"{ref} {local_sha} {ref} {remote_sha}"


class Plan(unittest.TestCase):
    def plan(self, lines, dirty=False, have=lambda sha: True):
        return prepush.plan(lines, HEAD, dirty, have)

    def test_clean_push_of_head_goes_to_the_checks_with_the_remote_as_baseline(self):
        p = self.plan([line(HEAD)])
        self.assertEqual((p.ok, p.reason, p.baseline), (True, "", REMOTE))

    def test_a_commit_other_than_head_is_refused(self):
        p = self.plan([line(OTHER)])
        self.assertFalse(p.ok)
        self.assertIn("not the checked-out commit", p.reason)

    def test_a_dirty_tree_is_refused(self):
        p = self.plan([line(HEAD)], dirty=True)
        self.assertFalse(p.ok)
        self.assertIn("uncommitted or untracked", p.reason)

    def test_a_branch_delete_needs_no_checks(self):
        p = self.plan([line(Z)], dirty=True)
        self.assertEqual((p.ok, p.reason), (True, "nothing to check (no commits pushed)"))

    def test_a_new_branch_has_no_baseline(self):
        self.assertEqual(self.plan([line(HEAD, remote_sha=Z)]).baseline, None)

    def test_a_remote_commit_git_does_not_have_is_not_a_baseline(self):
        self.assertEqual(self.plan([line(HEAD)], have=lambda sha: False).baseline, None)

    def test_garbled_input_is_refused(self):
        self.assertFalse(self.plan(["refs/heads/main abc"]).ok)

    def test_one_bad_ref_among_several_refuses_the_push(self):
        self.assertFalse(self.plan([line(HEAD), line(OTHER, ref="refs/heads/x")]).ok)


class Role(unittest.TestCase):
    """ISC-40: a work machine never pushes; the gate fails closed when it can't tell."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "doctor.toml")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def role(self, text=None):
        if text is not None:
            with open(self.path, "w") as f:
                f.write(text)
        return prepush.role_plan(*prepush.role_from_file(self.path))

    def test_no_role_file_lets_the_push_go_to_the_checks(self):
        self.assertIsNone(self.role())

    def test_laptop_and_server_push(self):
        self.assertIsNone(self.role('role = "laptop"\n'))
        self.assertIsNone(self.role('role = "server"\nservers = ["mini"]\n'))

    def test_a_file_without_a_role_means_laptop(self):
        self.assertIsNone(self.role('servers = []\n'))

    def test_work_never_pushes(self):
        p = self.role('role = "work"\n')
        self.assertFalse(p.ok)
        self.assertIn("work machine never pushes", p.reason)

    def test_an_unknown_role_refuses(self):
        self.assertFalse(self.role('role = "Work"\n').ok)

    def test_an_unreadable_file_refuses(self):
        p = self.role('role = "work\n')
        self.assertFalse(p.ok)
        self.assertIn("can't tell whether this is a work machine", p.reason)


def sh(cwd, *args, env=None):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=env or runner.clean_env())


class RealPush(unittest.TestCase):
    """A real git push through githooks/pre-push to a bare repo. The temp repo holds only the CLI, the checker
    (without its tests, so the checks can't recurse into this test) and the hook, so its own checks fail."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.remote = os.path.join(self.tmp, "remote.git")
        self.repo = os.path.join(self.tmp, "repo")
        sh(self.tmp, "git", "init", "-q", "--bare", self.remote)
        os.makedirs(os.path.join(self.repo, "check"))
        for rel in ("bin/jetos", "githooks/pre-push"):
            os.makedirs(os.path.join(self.repo, os.path.dirname(rel)), exist_ok=True)
            shutil.copy2(os.path.join(ROOT, rel), os.path.join(self.repo, rel))
        for f in ("runner.py", "isa.py", "prepush.py", "budget.py", "rules.py", "personal.py"):
            shutil.copy2(os.path.join(ROOT, "check", f), os.path.join(self.repo, "check", f))
        for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.invalid"),
                     ("config", "user.name", "t"), ("config", "core.hooksPath", "githooks"),
                     ("remote", "add", "origin", self.remote), ("add", "-A"), ("commit", "-qm", "init")):
            sh(self.repo, "git", *args)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def push(self, role=None):
        config = os.path.join(self.tmp, "cfg")
        os.makedirs(config, exist_ok=True)
        if role:
            with open(os.path.join(config, "doctor.toml"), "w") as f:
                f.write(f'role = "{role}"\n')
        return sh(self.repo, "git", "push", "-q", "origin", "main", env=runner.clean_env(JETOS_CONFIG_DIR=config))

    def test_a_work_machine_push_is_refused_before_the_checks(self):
        p = self.push(role="work")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("work machine never pushes", p.stderr)
        self.assertNotIn("checking before push", p.stderr)
        self.assertEqual(sh(self.remote, "git", "rev-parse", "-q", "--verify", "main").stdout, "")

    def test_a_push_is_refused_when_the_checks_fail(self):
        p = self.push()
        self.assertNotEqual(p.returncode, 0, p.stderr)
        self.assertIn("jetos: checking before push", p.stderr)
        self.assertIn("ISA.md not found", p.stderr)
        self.assertIn("push refused", p.stderr)
        self.assertEqual(sh(self.remote, "git", "rev-parse", "-q", "--verify", "main").stdout, "")

    def test_a_push_with_untracked_files_is_refused_before_the_checks(self):
        with open(os.path.join(self.repo, "scratch.txt"), "w") as f:
            f.write("not committed\n")
        p = self.push()
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("uncommitted or untracked", p.stderr)
        self.assertNotIn("checking before push", p.stderr)


if __name__ == "__main__":
    unittest.main()
