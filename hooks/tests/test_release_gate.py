"""Tests for the release gate (port of a LifeOS production-gate hook, made generic by a config file).

Cases come from the original's own test matrix, the real blocked commands in past sessions, and the bypass routes
its comments record as closed. Every test runs against a fixture config in a temp JETOS_CONFIG_DIR that names
neutral things: project "acme" in ~/projects/acme-co, the ceremony scripts stage_release.sh and ship_release.sh,
the approvals folder ~/projects/acme-co/.prod-approvals and the admin MCP server mcp__cloud-admin__. HOME points
at a temp dir too, so no real folder is read or written. No account IDs, tokens or contact details appear here;
the repo owner is `example-org`.
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import release_gate as g  # noqa: E402

CALVER = "v2026.07.13.0900"
ACME_ADMIN = "mcp__cloud-admin__"


def acme_project():
    return {"name": "acme", "scope_dirs": ["~/projects/acme-co"], "markers": ["acme-app", "acme-web"],
            "remote_markers": ["acme-app", "acme-web", "acme-infra", "acme-video"],
            "ceremony_scripts": ["stage_release.sh", "ship_release.sh"],
            "approvals_dir": "~/projects/acme-co/.prod-approvals"}


def globex_project():
    return {"name": "globex", "scope_dirs": ["~/projects/globex-inc"], "ceremony_scripts": ["deploy_prod.sh"],
            "approvals_dir": "~/projects/globex-inc/.release-approvals"}


def fixture_config():
    return {"projects": [acme_project()], "admin_mcp_prefixes": [ACME_ADMIN]}


class GateTest(unittest.TestCase):
    config = staticmethod(fixture_config)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {k: os.environ.get(k) for k in ("HOME", "JETOS_STATE_DIR", "JETOS_CONFIG_DIR")}
        self.home = os.path.realpath(self.tmp.name)
        self.cfg_dir = os.path.join(self.home, "cfg")
        os.makedirs(self.cfg_dir)
        os.environ.update(HOME=self.home, JETOS_STATE_DIR=self.home, JETOS_CONFIG_DIR=self.cfg_dir)
        self.proj_cwd = os.path.join(self.home, "projects/acme-co/acme-app")
        self.approvals = os.path.join(self.home, "projects/acme-co/.prod-approvals")
        os.makedirs(self.proj_cwd)
        if self.config is not None:
            self.write_config(self.config())

    def tearDown(self):
        for d in (self.approvals, self.config_file):
            if os.path.exists(d):
                os.chmod(d, 0o700)
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    @property
    def config_file(self):
        return os.path.join(self.cfg_dir, "release-gate.json")

    def write_config(self, cfg):
        with open(self.config_file, "w", encoding="utf-8") as f:
            f.write(cfg if isinstance(cfg, str) else json.dumps(cfg))

    def bash(self, command, cwd=None, git=None):
        return g.check({"tool_name": "Bash", "tool_input": {"command": command},
                        "cwd": self.proj_cwd if cwd is None else cwd}, git=git)

    def admin(self, short_op, tool_input, prefix=ACME_ADMIN):
        return g.check({"tool_name": f"{prefix}aws___{short_op}", "tool_input": tool_input, "cwd": "/tmp"})

    def approve(self, tag, age_seconds=0, folder=None):
        folder = folder or self.approvals
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, tag)
        open(path, "w").close()
        if age_seconds:
            t = time.time() - age_seconds
            os.utime(path, (t, t))
        return path

    def archived(self, tag, folder=None):
        return [f for f in os.listdir(folder or self.approvals) if f.startswith(tag + ".used-")]

    def assertBlocked(self, d, label=""):
        self.assertIsNotNone(d, label)
        self.assertEqual(d.action, "deny", label)

    def assertAllowed(self, d, label=""):
        self.assertTrue(d is None or d.action != "deny", f"{label}: {d}")


class AllowsReadOnlyAndNonReleaseCommands(GateTest):
    """The false-positive class fixed 2026-07-12, plus ordinary dev and test work in a protected project."""

    def test_reads_that_merely_mention_gated_tokens(self):
        cmds = [
            "git log -1 --format=%aI v2026.07.11.1945",
            "git for-each-ref refs/tags --sort=-creatordate",
            'git tag -l "v*-rc.*"',
            "git show v2026.07.11.1405 --stat",
            'grep -n "pending_deployments" .github/workflows/deploy-production.yml',
            'grep -rn "deploy-production" .github/workflows/',
            "ls ~/projects/acme-co/.prod-approvals",
            "cd ~/projects/acme-co/acme-app && ls ../.prod-approvals",
            "cat ~/projects/acme-co/.prod-approvals/v2026.07.12.0900",
            "gh run list --workflow deploy-uat.yml --commit abc123",
            "gh api repos/example-org/acme-app/actions/workflows/deploy-production.yml/runs",
            "shellcheck utils/lib/release_common.sh utils/stage_release.sh utils/ship_release.sh",
            "cat utils/ship_release.sh",
            "git add utils/stage_release.sh utils/ship_release.sh",
            'git commit -m "feat(utils): add stage_release.sh and ship_release.sh gates"',
            'gh pr create --title x --body "adds utils/ship_release.sh ceremony"',
            "rm ~/projects/acme-co/.prod-approvals-backup",
        ]
        for c in cmds:
            self.assertAllowed(self.bash(c), c)

    def test_branch_pushes_and_branch_names_that_look_like_refs(self):
        cmds = [
            "git push -u origin feat/265-report-edit",
            "git push -u origin feature/main",
            "git push origin main-fix",
            "git push origin release/master-plan",
        ]
        for c in cmds:
            self.assertAllowed(self.bash(c), c)

    def test_date_shaped_branch_name_is_blocked_like_the_original(self):
        # The original's comment says v2026.07.13-hotfix must pass, but its later SemVer rule matches it, and
        # the original blocks it too (checked by running the original hook). Ported as is; the sentinel it
        # asks for is the date-shaped prefix.
        d = self.bash("git push origin v2026.07.13-hotfix")
        self.assertBlocked(d)
        self.assertIn(".prod-approvals/v2026.07.13\n", d.reason)

    def test_dev_and_test_commands(self):
        cmds = [
            "npm test", "npm run lint && npm run build", "pytest -q tests/", "git status", "git diff --stat",
            "git commit -m 'fix: report edit'", "git checkout -b feat/300-new-thing", "gh pr list --state open",
            "gh pr view 324 --json state", "gh run view 123 --log-failed", "bash utils/tests/new_customer_output_test.sh",
            "docker compose up -d db", "git log --oneline -5", "gh issue list",
        ]
        for c in cmds:
            self.assertAllowed(self.bash(c), c)

    def test_outside_project_scope_passes_untouched(self):
        for c in ["git push --tags", "git push origin main", "gh release create v1.0.0", "gh workflow run build.yml"]:
            self.assertIsNone(self.bash(c, cwd="/tmp/some-other-repo"), c)

    def test_non_bash_tools_pass(self):
        self.assertIsNone(g.check({"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}}))
        self.assertIsNone(g.check({"tool_name": "Agent", "tool_input": {"prompt": "git push --tags"}}))
        self.assertIsNone(g.check({"tool_name": "Bash", "tool_input": {}, "cwd": self.proj_cwd}))


class BlocksReleaseActions(GateTest):
    def test_matrix_of_write_and_release_actions(self):
        cmds = [
            "git push origin refs/tags/v2026.07.13.0900",
            "git push --tags",
            "git push origin v2026.07.13.0900",
            "git push origin v1.4.2",
            "git push origin v1.4.2-rc.1",
            "git push origin v1.4.2-uat.3",
            "gh release create v2026.07.13.0900 --notes x",
            "gh workflow run deploy-production.yml -f tag=v2026.07.13.0900",
            "gh api repos/example-org/acme-app/actions/workflows/deploy-production.yml/dispatches -f ref=main",
            "gh api repos/example-org/acme-app/actions/runs/1/pending_deployments -f state=approved",
            "gh run rerun 1234567",
            "gh api repos/example-org/acme-app/actions/runs/1/rerun -X POST",
            "git push origin main",
            "git push origin master",
            "git push origin HEAD:main",
            "git push",  # no ref named: not a gated shape; checked separately below
        ]
        for c in cmds[:-1]:
            self.assertBlocked(self.bash(c), c)
        self.assertAllowed(self.bash(cmds[-1]), cmds[-1])

    def test_real_blocked_commands(self):
        # A deploy dispatch chained with a run listing, from a protected project's session.
        d = self.bash('gh workflow run "Deploy (admin)" -R example-org/acme-admin --ref main 2>&1; '
                      'sleep 6; gh run list -R example-org/acme-admin --workflow "Deploy (admin)"')
        self.assertBlocked(d)
        self.assertIn(".prod-approvals/dispatch", d.reason)
        # The tag that started this gate, tagged and pushed in one command.
        d = self.bash(f"git tag -a {CALVER} -m x && git push origin {CALVER}")
        self.assertBlocked(d)
        self.assertIn(f".prod-approvals/{CALVER}", d.reason)

    def test_ceremony_scripts_by_name(self):
        cmds = [
            "utils/stage_release.sh",
            "bash utils/stage_release.sh --dry-run",
            "./utils/ship_release.sh v2026.07.13.0900-rc.1",
            "cd ~/projects/acme-co/acme-app && utils/stage_release.sh",
            "env RELEASE_APPROVAL_DIR=/tmp/x utils/ship_release.sh",
            f"{self.proj_cwd}/utils/ship_release.sh {CALVER}-rc.1",
        ]
        for c in cmds:
            self.assertBlocked(self.bash(c), c)

    def test_bypass_shapes_from_the_adversarial_review(self):
        cmds = [
            "git -C ~/projects/acme-co/acme-app push origin refs/tags/v2026.07.13.0900",
            "git -c protocol.version=2 push origin v2026.07.13.0900",
            "cd ~/projects/acme-co/acme-app\nutils/stage_release.sh --new-version",
            "timeout 900 utils/ship_release.sh v2026.07.13.0900-rc.1",
            "sudo utils/stage_release.sh",
            "expect -c 'spawn utils/ship_release.sh v2026.07.13.0900-rc.1; send yes'",
            "script -q /dev/null utils/ship_release.sh v2026.07.13.0900-rc.1",
            "echo utils/stage_release.sh | xargs bash",
            "gh api repos/example-org/acme-app/releases -f tag_name=v2026.07.13.0900 -f target_commitish=abc",
            "gh workflow run 12345678 -f tag=v2026.07.13.0900",
            "gh api repos/example-org/acme-app/actions/workflows/12345678/dispatches -f ref=main",
        ]
        for c in cmds:
            self.assertBlocked(self.bash(c), c)

    def test_quoting_wrappers_env_prefixes_and_chains(self):
        cmds = [
            "bash -c 'git push --tags'",
            'bash -c "git push origin v2026.07.13.0900"',
            "sh -c 'cd /x && git push origin refs/tags/v1.2.3'",
            "GIT_SSH_COMMAND='ssh -i k' git push --tags",
            'git push origin "refs/tags/v2026.07.13.0900"',
            "npm test && git push --tags",
            "git commit -am wip && git push origin main",
            "true; git push origin main",
            "bash -c 'utils/ship_release.sh'",
            "nohup utils/stage_release.sh &",
            "NODE_ENV=production utils/ship_release.sh",
            "git push origin main || echo failed",
        ]
        for c in cmds:
            self.assertBlocked(self.bash(c), c)

    def test_gh_api_releases_read_is_allowed_write_is_not(self):
        self.assertAllowed(self.bash("gh api repos/example-org/acme-app/releases"))
        self.assertBlocked(self.bash("gh api repos/example-org/acme-app/releases -X POST -f tag_name=v1"))
        self.assertBlocked(self.bash("gh api repos/example-org/acme-app/releases --method POST"))

    def test_scope_by_command_text_alone(self):
        d = self.bash("cd ~/projects/acme-co/acme-web && git push --tags", cwd="/tmp")
        self.assertBlocked(d)
        self.assertBlocked(self.bash("git -C /x/acme-app push origin main", cwd="/tmp"))

    def test_block_message_tells_the_user_how_to_approve(self):
        d = self.bash(f"git push origin {CALVER}")
        self.assertIn("mkdir -p ~/projects/acme-co/.prod-approvals", d.reason)
        self.assertIn(f"touch ~/projects/acme-co/.prod-approvals/{CALVER}\n", d.reason)
        self.assertIn("30 min", d.reason)
        self.assertIn("acme", d.reason)
        self.assertNotRegex(d.reason, r"\d{3}[-. ]\d{3}[-. ]\d{4}")

    def test_scripts_the_config_does_not_name_are_not_ceremony_scripts(self):
        self.assertAllowed(self.bash("utils/other_release.sh"))
        self.assertAllowed(self.bash("utils/deploy_prod.sh"))


class SentinelIsTheUsersAlone(GateTest):
    def test_every_way_to_write_the_sentinel_dir_is_blocked(self):
        cmds = [
            "mkdir -p ~/projects/acme-co/.prod-approvals",
            f"touch ~/projects/acme-co/.prod-approvals/{CALVER}",
            f"rm ~/projects/acme-co/.prod-approvals/{CALVER}",
            f"echo approved > ~/projects/acme-co/.prod-approvals/{CALVER}",
            f"ln -s /tmp/fresh ~/projects/acme-co/.prod-approvals/{CALVER}",
            f"dd if=/dev/null of=~/projects/acme-co/.prod-approvals/{CALVER}",
            "python3 -c \"open('/x/projects/acme-co/.prod-approvals/v1','w')\"",
            f"rsync /tmp/fresh ~/projects/acme-co/.prod-approvals/{CALVER}",
            f"cp /tmp/fresh ~/projects/acme-co/.prod-approvals/{CALVER}",
            f"echo x | tee ~/projects/acme-co/.prod-approvals/{CALVER}",
        ]
        for c in cmds:
            d = self.bash(c)
            self.assertBlocked(d, c)
            self.assertIn("user only", d.reason, c)

    def test_a_valid_sentinel_never_unlocks_a_sentinel_write(self):
        self.approve("dispatch")
        self.approve(CALVER)
        self.assertBlocked(self.bash(f"touch ~/projects/acme-co/.prod-approvals/{CALVER}"))

    def test_file_tools_cannot_forge_it(self):
        sentinel = f"{self.approvals}/{CALVER}"
        for tool in ("Write", "Edit", "MultiEdit"):
            self.assertBlocked(g.check({"tool_name": tool, "tool_input": {"file_path": sentinel}}), tool)
        self.assertBlocked(g.check({"tool_name": "NotebookEdit", "tool_input": {"notebook_path": sentinel}}))
        self.assertBlocked(g.check({"tool_name": "Write", "tool_input": {"file_path": self.approvals}}))
        self.assertIsNone(g.check({"tool_name": "Write", "tool_input": {"file_path": f"{self.proj_cwd}/README.md"}}))
        self.assertIsNone(g.check({"tool_name": "Write", "tool_input": {"file_path": f"{self.approvals}-backup/x"}}))

    def test_the_sentinel_folder_name_comes_from_the_config(self):
        cfg = fixture_config()
        cfg["projects"][0]["approvals_dir"] = "~/projects/acme-co/.go-ahead"
        self.write_config(cfg)
        self.assertBlocked(self.bash("touch ~/projects/acme-co/.go-ahead/v1"))
        self.assertBlocked(g.check({"tool_name": "Write", "tool_input": {"file_path": "/x/.go-ahead/v1"}}))
        self.assertIsNone(g.check({"tool_name": "Write", "tool_input": {"file_path": f"{self.approvals}/v1"}}))
        d = self.bash(f"git push origin {CALVER}")
        self.assertIn(f"touch ~/projects/acme-co/.go-ahead/{CALVER}\n", d.reason)


class SentinelLifecycle(GateTest):
    def test_fresh_sentinel_allows_once_and_is_archived_not_deleted(self):
        self.approve(CALVER)
        cmd = f"git push origin refs/tags/{CALVER}"
        d = self.bash(cmd)
        self.assertEqual(d.action, "context")
        self.assertIn("consumed", d.reason)
        self.assertFalse(os.path.exists(os.path.join(self.approvals, CALVER)))
        self.assertEqual(len(self.archived(CALVER)), 1)
        self.assertBlocked(self.bash(cmd), "archived copy must not revalidate")

    def test_expired_sentinel_blocks_and_says_so(self):
        self.approve(CALVER, age_seconds=31 * 60)
        d = self.bash(f"git push origin {CALVER}")
        self.assertBlocked(d)
        self.assertIn("expired", d.reason)
        self.assertEqual(self.archived(CALVER), [])

    def test_just_inside_the_window_still_works(self):
        self.approve(CALVER, age_seconds=29 * 60)
        self.assertAllowed(self.bash(f"git push origin {CALVER}"))

    def test_a_sentinel_unlocks_only_its_own_tag(self):
        self.approve("v2026.07.13.0901")
        self.assertBlocked(self.bash(f"git push origin {CALVER}"))
        self.assertBlocked(self.bash("gh workflow run deploy-production.yml"))

    def test_named_sentinels_for_main_push_and_dispatch(self):
        self.approve("push-main")
        self.assertAllowed(self.bash("git push origin main"))
        self.assertBlocked(self.bash("git push origin main"))
        self.approve("dispatch")
        self.assertAllowed(self.bash("gh workflow run deploy-production.yml"))
        self.assertBlocked(self.bash("gh workflow run deploy-production.yml"))

    def test_ceremony_script_with_a_tag_uses_that_tag(self):
        self.approve(f"{CALVER}-rc.1")
        self.assertAllowed(self.bash(f"./utils/ship_release.sh {CALVER}-rc.1"))

    def test_unarchivable_sentinel_fails_closed(self):
        self.approve(CALVER)
        os.chmod(self.approvals, stat.S_IRUSR | stat.S_IXUSR)  # no write: rename fails
        d = self.bash(f"git push origin {CALVER}")
        self.assertBlocked(d)
        self.assertIn("could not be archived", d.reason)


class NonProjectRepoWaiver(GateTest):
    """A session at the project root pushing an unrelated repo (the blog) is waived; anything unclear stays scoped."""

    def setUp(self):
        super().setUp()
        self.blog = os.path.join(self.home, "blog")
        os.makedirs(self.blog)
        self.remote = "origin\thttps://github.com/example-org/blog.git (push)\n"

    def fake_git(self, toplevel=None, remotes=None, code=0):
        def git(args):
            if "rev-parse" in args:
                return code, (self.blog if toplevel is None else toplevel) + "\n"
            if "remote" in args:
                return code, self.remote if remotes is None else remotes
            return 1, ""
        return git

    def push(self, cmd_after_cd="git push origin master", git=None, cd=None):
        return self.bash(f"cd {cd or self.blog} && {cmd_after_cd}", git=git or self.fake_git())

    def test_blog_push_is_waived(self):
        self.assertAllowed(self.push())
        self.assertAllowed(self.push("git add -A && git commit -m post && git push origin master"))

    def test_waiver_refused_when_anything_is_unclear(self):
        cases = {
            "project remote": self.push(git=self.fake_git(remotes="origin\thttps://github.com/example-org/acme-web (push)\n")),
            "not a git repo": self.push(git=self.fake_git(code=128)),
            "git can't run": self.push(git=lambda args: (1, "")),
            "toplevel inside the project": self.push(git=self.fake_git(toplevel=self.proj_cwd)),
            "second cd": self.push("cd /tmp && git push origin master"),
            "git -C retarget": self.push("git -C /elsewhere push origin master"),
            "parent traversal": self.push("git push origin main && ls .."),
            "absolute path after cd": self.push("cp /etc/hosts . && git push origin master"),
            "shell expansion": self.push("git push origin $(echo master)"),
            "names the project": self.push("git push origin master # acme-co"),
            "quote-spliced project name": self.push("echo acme-\"\"co && git push origin master"),
            "nonexistent target": self.push(cd=self.home + "/no-such-dir"),
            "cd target under the project": self.push(cd=self.proj_cwd),
            "traversal in target": self.push(cd=self.blog + "/../projects"),
        }
        for label, d in cases.items():
            self.assertBlocked(d, label)

    def test_waiver_needs_the_cd_to_open_the_command(self):
        self.assertBlocked(self.bash(f"echo hi && cd {self.blog} && git push origin master", git=self.fake_git()))

    def test_waiver_never_covers_a_tag_or_project_named_command_outside_it(self):
        self.assertBlocked(self.bash("git push origin master"))  # no cd: scoped


class AdminMcpLane(GateTest):
    def test_documented_read_tools_pass_by_name(self):
        for tool in ("retrieve_skill", "search_documentation", "read_documentation", "list_regions",
                     "get_regional_availability", "get_tasks"):
            self.assertIsNone(self.admin(tool, {"x": "y"}), tool)
            self.assertIsNone(g.check({"tool_name": f"{ACME_ADMIN}{tool}", "tool_input": {}}), tool)

    def test_name_prefix_tricks_do_not_pass(self):
        for tool in ("get_tasks_and_delete", "get_presigned_url", "list_regions2", "xget_tasks", "future_tool"):
            self.assertBlocked(self.admin(tool, {}), tool)

    def test_run_script_mutation_from_a_real_block_is_denied(self):
        d = self.admin("run_script", {"script": "import boto3\nboto3.client('ec2').terminate_instances(InstanceIds=['i-1'])"})
        self.assertBlocked(d)
        self.assertIn("cloud-admin-run_script", d.reason)
        self.assertIn("admin MCP server", d.reason)
        self.assertIn("mkdir -p ~/projects/acme-co/.prod-approvals", d.reason)

    def test_plain_read_scripts_pass(self):
        scripts = [
            "import boto3\nimport json\nec2 = boto3.client('ec2')\nr = ec2.describe_instances()\nprint(json.dumps(r, default=str))",
            "import boto3\nlogs = boto3.client('logs', region_name='us-east-1')\n"
            "for p in logs.get_paginator('describe_log_groups').paginate():\n    print(len(p['logGroups']))",
            "import datetime as dt\nnow = dt.datetime.now(dt.timezone.utc)\nstart = now - dt.timedelta(days=1)\nprint(start.isoformat())",
        ]
        for s in scripts:
            for key in ("script", "code"):
                self.assertIsNone(self.admin("run_script", {key: s}), s)

    def test_scripts_that_could_write_or_hide_a_call_are_denied(self):
        scripts = {
            "mutating verb": "import boto3\nboto3.client('s3').put_object(Bucket='b', Key='k', Body=b'x')",
            "delete": "import boto3\nboto3.resource('s3').Bucket('b').delete()",
            "os import": "import os\nos.system('aws s3 rm s3://b --recursive')",
            "subprocess": "import subprocess\nsubprocess.run(['aws', 'ec2', 'describe-instances'])",
            "getattr dispatch": "import boto3\nc = boto3.client('ec2')\ngetattr(c, 'terminate_instances')()",
            "dunder": "import boto3\n__import__('os').system('x')",
            "exec": "exec('import boto3')",
            "call of expression": "import boto3\n(boto3.client('ec2').terminate_instances)(InstanceIds=['i'])",
            "line continuation": "import boto3\nboto3.client('ec2').describe_instances \\\n(  )",
            "non-ascii identifier": "import boto3\nboto3.client('ec2').describe_instances()\nｔerminate = 1",
            "user-defined function": "def f(x):\n    return x\nprint(f(1))",
            "nested hidden call": "import boto3\nprint(helper(boto3.client('ec2')))",
            "credential minting": "import boto3\nboto3.client('sts').get_session_token()",
            "disallowed import": "import requests\nrequests.get('http://x')",
            "relative import": "from . import secrets",
            "empty": "   ",
        }
        for label, s in scripts.items():
            self.assertBlocked(self.admin("run_script", {"script": s}), label)

    def test_call_aws_read_passes_write_does_not(self):
        self.assertIsNone(self.admin("call_aws", {"cli_command": "aws ec2 describe-instances --region us-east-1"}))
        self.assertIsNone(self.admin("call_aws", {"operation": "DescribeInstances", "service": "ec2"}))
        self.assertIsNone(self.admin("call_aws", {"operation_name": "list_buckets"}))
        denied = {
            "write": {"cli_command": "aws s3 cp x s3://b/k"},
            "terminate": {"cli_command": "aws ec2 terminate-instances --instance-ids i-1"},
            "chained": {"cli_command": "aws ec2 describe-instances; aws ec2 terminate-instances --instance-ids i-1"},
            "substitution": {"cli_command": "aws ec2 describe-instances $(aws ec2 terminate-instances)"},
            "token minting": {"cli_command": "aws sts get-session-token"},
            "presign": {"cli_command": "aws s3 presign s3://b/k"},
            "global option first": {"cli_command": "aws --profile x ec2 describe-instances"},
            "camel write": {"operation": "TerminateInstances"},
            "prefix trick": {"operation": "getawaydeleteall"},
            "camel prefix trick": {"operation": "Getaway"},
            "non-string op": {"operation": ["DescribeInstances"]},
            "unknown schema": {"foo": "bar"},
            "empty": {},
            "read plus write": {"cli_command": "aws ec2 describe-instances", "operation": "RunInstances"},
        }
        for label, payload in denied.items():
            self.assertBlocked(self.admin("call_aws", payload), label)

    def test_unknown_and_credential_tools_are_denied(self):
        for tool in ("get_presigned_url", "some_future_tool", "delete_everything"):
            self.assertBlocked(self.admin(tool, {}), tool)

    def test_payloads_too_big_or_deep_to_examine_are_denied(self):
        deep = {"cli_command": "aws ec2 describe-instances"}
        nest = {"extra": deep}
        for _ in range(8):
            nest = {"n": nest}
        nest["hidden"] = {"a": {"b": {"c": {"d": {"e": {"f": {"g": "aws ec2 terminate-instances"}}}}}}}
        self.assertBlocked(self.admin("call_aws", {"cli_command": "aws ec2 describe-instances", **nest}))
        many = {"cli_command": "aws ec2 describe-instances", "pad": ["x"] * 300}
        self.assertBlocked(self.admin("call_aws", many))

    def test_runs_from_any_cwd_not_just_a_project(self):
        d = g.check({"tool_name": f"{ACME_ADMIN}aws___call_aws", "cwd": "/tmp/unrelated",
                     "tool_input": {"cli_command": "aws ec2 terminate-instances --instance-ids i-1"}})
        self.assertBlocked(d)

    def test_sentinel_unlocks_one_admin_call(self):
        self.approve("cloud-admin-run_script")
        payload = {"script": "import boto3\nboto3.client('ec2').terminate_instances(InstanceIds=['i-1'])"}
        d = self.admin("run_script", payload)
        self.assertEqual(d.action, "context")
        self.assertEqual(len(self.archived("cloud-admin-run_script")), 1)
        self.assertBlocked(self.admin("run_script", payload))
        self.assertBlocked(self.admin("call_aws", {"cli_command": "aws s3 rb s3://b"}), "run_script sentinel is not call_aws's")

    def test_expired_admin_sentinel_blocks(self):
        self.approve("cloud-admin-run_script", age_seconds=31 * 60)
        d = self.admin("run_script", {"script": "import boto3\nboto3.client('ec2').terminate_instances()"})
        self.assertBlocked(d)
        self.assertIn("expired", d.reason)


class McpPrefixesComeFromTheConfig(GateTest):
    def test_a_configured_prefix_is_gated_and_other_servers_are_not(self):
        self.assertBlocked(g.check({"tool_name": f"{ACME_ADMIN}aws___delete_everything", "tool_input": {}}))
        for tool in ("mcp__docs__search", "mcp__cloud-admin-staging__aws___delete_everything",
                     "mcp__cloud-adm__x", "mcp__other__aws___call_aws"):
            self.assertIsNone(g.check({"tool_name": tool, "tool_input": {"cli_command": "aws s3 rb s3://b"}}), tool)

    def test_a_second_prefix_is_gated_with_its_own_sentinel_name(self):
        cfg = fixture_config()
        cfg["admin_mcp_prefixes"] = [ACME_ADMIN, "mcp__db-admin__"]
        self.write_config(cfg)
        d = g.check({"tool_name": "mcp__db-admin__drop_table", "tool_input": {"table": "t"}})
        self.assertBlocked(d)
        self.assertIn("touch ~/projects/acme-co/.prod-approvals/db-admin-drop_table\n", d.reason)
        self.approve("db-admin-drop_table")
        self.assertEqual(g.check({"tool_name": "mcp__db-admin__drop_table", "tool_input": {}}).action, "context")
        self.assertBlocked(g.check({"tool_name": "mcp__db-admin__drop_table", "tool_input": {}}))

    def test_a_prefix_left_out_of_the_config_is_not_gated(self):
        cfg = fixture_config()
        cfg["admin_mcp_prefixes"] = []
        self.write_config(cfg)
        self.assertIsNone(g.check({"tool_name": f"{ACME_ADMIN}aws___delete_everything", "tool_input": {}}))
        self.assertBlocked(self.bash("git push --tags"), "the Bash lane is unaffected")

    def test_the_sentinel_name_drops_a_trailing_mcp_from_the_server_name(self):
        self.assertEqual(g.mcp_label("mcp__aws-mcp__"), "aws")
        self.assertEqual(g.mcp_label("mcp__db_mcp__"), "db")
        self.assertEqual(g.mcp_label("mcp__mcp__"), "mcp")
        self.assertEqual(g.mcp_label("mcp__cloud-admin__"), "cloud-admin")
        cfg = fixture_config()
        cfg["admin_mcp_prefixes"] = ["mcp__aws-mcp__"]
        self.write_config(cfg)
        d = g.check({"tool_name": "mcp__aws-mcp__aws___run_script", "tool_input": {"script": "import boto3\nboto3.client('s3').delete_bucket(Bucket='b')"}})
        self.assertIn(".prod-approvals/aws-run_script\n", d.reason)

    def test_non_configured_mcp_tools_pass_in_a_real_process(self):
        env = {**os.environ}
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "release_gate.py")],
                           input=json.dumps({"tool_name": "mcp__docs__search", "tool_input": {"q": "x"}}),
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual((p.returncode, p.stdout), (0, ""))


class TwoProjects(GateTest):
    @staticmethod
    def config():
        return {"projects": [acme_project(), globex_project()], "admin_mcp_prefixes": [ACME_ADMIN]}

    def setUp(self):
        super().setUp()
        self.globex_cwd = os.path.join(self.home, "projects/globex-inc/web")
        self.globex_approvals = os.path.join(self.home, "projects/globex-inc/.release-approvals")
        os.makedirs(self.globex_cwd)

    def test_both_projects_are_protected(self):
        self.assertBlocked(self.bash("git push --tags"))
        self.assertBlocked(self.bash("git push --tags", cwd=self.globex_cwd))
        self.assertBlocked(self.bash("git push origin main", cwd=self.globex_cwd))
        self.assertBlocked(self.bash("gh workflow run deploy.yml", cwd=self.globex_cwd))
        self.assertAllowed(self.bash("git push origin feat/x", cwd=self.globex_cwd))
        self.assertIsNone(self.bash("git push --tags", cwd="/tmp"))
        self.assertBlocked(self.bash("cd ~/projects/globex-inc/web && git push --tags", cwd="/tmp"))

    def test_each_project_has_its_own_approvals_folder_and_hint(self):
        d = self.bash(f"git push origin {CALVER}", cwd=self.globex_cwd)
        self.assertIn(f"touch ~/projects/globex-inc/.release-approvals/{CALVER}\n", d.reason)
        self.assertIn("globex", d.reason)
        self.assertNotIn(".prod-approvals", d.reason)
        d = self.bash(f"git push origin {CALVER}")
        self.assertIn(f"touch ~/projects/acme-co/.prod-approvals/{CALVER}\n", d.reason)
        self.assertNotIn(".release-approvals", d.reason)

    def test_one_projects_sentinel_does_not_unlock_the_other(self):
        self.approve(CALVER)  # acme's
        self.assertBlocked(self.bash(f"git push origin {CALVER}", cwd=self.globex_cwd))
        self.approve(CALVER, folder=self.globex_approvals)
        self.assertEqual(self.bash(f"git push origin {CALVER}", cwd=self.globex_cwd).action, "context")
        self.assertEqual(len(self.archived(CALVER, self.globex_approvals)), 1)
        self.assertEqual(self.archived(CALVER), [], "acme's sentinel is untouched")

    def test_a_command_in_scope_of_both_needs_both_sentinels(self):
        cmd = f"git push origin {CALVER} # globex-inc"
        self.approve(CALVER)
        d = self.bash(cmd)
        self.assertBlocked(d)
        self.assertEqual(self.archived(CALVER), [], "nothing is spent while the other is missing")
        self.assertIn("touch ~/projects/globex-inc/.release-approvals/", d.reason)
        self.assertIn("touch ~/projects/acme-co/.prod-approvals/", d.reason)
        self.approve(CALVER, folder=self.globex_approvals)
        self.assertEqual(self.bash(cmd).action, "context")
        self.assertEqual(len(self.archived(CALVER)), 1)
        self.assertEqual(len(self.archived(CALVER, self.globex_approvals)), 1)

    def test_ceremony_scripts_belong_to_their_own_project(self):
        self.assertBlocked(self.bash("utils/deploy_prod.sh", cwd=self.globex_cwd))
        self.assertBlocked(self.bash("utils/ship_release.sh"))
        self.assertAllowed(self.bash("utils/deploy_prod.sh"), "acme does not list deploy_prod.sh")
        self.assertAllowed(self.bash("utils/ship_release.sh", cwd=self.globex_cwd), "globex does not list it")
        self.assertAllowed(self.bash("cat utils/deploy_prod.sh", cwd=self.globex_cwd))

    def test_both_sentinel_folders_are_protected(self):
        self.assertBlocked(self.bash("touch ~/projects/globex-inc/.release-approvals/v1", cwd="/tmp"))
        self.assertBlocked(self.bash("touch ~/projects/acme-co/.prod-approvals/v1", cwd="/tmp"))
        for folder in (self.approvals, self.globex_approvals):
            self.assertBlocked(g.check({"tool_name": "Write", "tool_input": {"file_path": f"{folder}/{CALVER}"}}))

    def test_the_waiver_never_covers_the_other_projects_repos(self):
        git = lambda args: (0, os.path.join(self.home, "projects/globex-inc/web\n") if "rev-parse" in args else "")
        self.assertBlocked(self.bash("cd ~/projects/globex-inc/web && git push origin master", git=git))

    def test_admin_mcp_calls_use_the_first_projects_folder(self):
        d = self.admin("delete_everything", {})
        self.assertIn("touch ~/projects/acme-co/.prod-approvals/cloud-admin-delete_everything\n", d.reason)
        self.approve("cloud-admin-delete_everything", folder=self.globex_approvals)
        self.assertBlocked(self.admin("delete_everything", {}), "the second project's folder does not count")
        self.approve("cloud-admin-delete_everything")
        self.assertEqual(self.admin("delete_everything", {}).action, "context")
        self.assertEqual(len(self.archived("cloud-admin-delete_everything", self.globex_approvals)), 0)

    def test_a_sibling_folder_with_the_same_prefix_is_not_in_scope(self):
        sibling = os.path.join(self.home, "projects/acme-co-other/web")
        os.makedirs(sibling)
        self.assertIsNone(self.bash("git push --tags", cwd=sibling))
        self.assertIsNone(self.bash("git push origin main", cwd=os.path.join(self.home, "projects/globex-inc-labs")))
        self.assertBlocked(self.bash("git push --tags", cwd=os.path.join(self.home, "projects/acme-co")))


class NoConfig(GateTest):
    """No config file: nothing is protected, every call is allowed."""
    config = None

    def test_every_gated_shape_is_allowed(self):
        self.assertFalse(os.path.exists(self.config_file))
        for c in ["git push --tags", "git push origin main", "gh release create v1.0.0", "gh workflow run x.yml",
                  "utils/ship_release.sh", "touch ~/projects/acme-co/.prod-approvals/v1"]:
            self.assertIsNone(self.bash(c), c)
        self.assertIsNone(self.admin("delete_everything", {}))
        self.assertIsNone(g.check({"tool_name": "Write", "tool_input": {"file_path": f"{self.approvals}/{CALVER}"}}))

    def test_through_stdin(self):
        env = {**os.environ}
        for event in ({"tool_name": "Bash", "tool_input": {"command": "git push --tags"}, "cwd": self.proj_cwd},
                      {"tool_name": f"{ACME_ADMIN}aws___delete_everything", "tool_input": {}}):
            p = subprocess.run([sys.executable, os.path.join(HOOKS, "release_gate.py")], input=json.dumps(event),
                               capture_output=True, text=True, env=env, timeout=10)
            self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_an_empty_config_protects_nothing_either(self):
        for cfg in ({}, {"projects": []}, {"projects": [], "admin_mcp_prefixes": []}):
            self.write_config(cfg)
            self.assertIsNone(self.bash("git push --tags"), cfg)

    def test_the_config_folder_follows_jetos_config_dir(self):
        self.assertEqual(g.config_path(), os.path.join(self.cfg_dir, "release-gate.json"))
        elsewhere = os.path.join(self.home, "elsewhere")
        os.makedirs(elsewhere)
        with open(os.path.join(elsewhere, "release-gate.json"), "w") as f:
            json.dump(fixture_config(), f)
        self.assertIsNone(self.bash("git push --tags"))
        os.environ["JETOS_CONFIG_DIR"] = elsewhere
        self.assertBlocked(self.bash("git push --tags"))


class MalformedConfigFailsClosed(GateTest):
    def bad_configs(self):
        def with_project(**changes):
            p = acme_project()
            for k, v in changes.items():
                if v is None:
                    p.pop(k, None)
                else:
                    p[k] = v
            return {"projects": [p]}
        return {
            "not json": "{not json",
            "empty file": "",
            "a list": [],
            "a string": '"x"',
            "null": "null",
            "projects not a list": {"projects": {"name": "x"}},
            "project not an object": {"projects": ["acme"]},
            "no name": with_project(name=None),
            "blank name": with_project(name="  "),
            "name not text": with_project(name=7),
            "no scope_dirs": with_project(scope_dirs=None),
            "empty scope_dirs": with_project(scope_dirs=[]),
            "scope_dirs a string": with_project(scope_dirs="~/projects/acme-co"),
            "scope dir not text": with_project(scope_dirs=[3]),
            "scope dir relative": with_project(scope_dirs=["projects/acme-co"]),
            "scope dir is root": with_project(scope_dirs=["/"]),
            "no approvals_dir": with_project(approvals_dir=None),
            "approvals_dir relative": with_project(approvals_dir=".prod-approvals"),
            "approvals_dir is root": with_project(approvals_dir="/"),
            "approvals_dir not text": with_project(approvals_dir=["~/x"]),
            "scripts a string": with_project(ceremony_scripts="ship_release.sh"),
            "script with a space": with_project(ceremony_scripts=["ship release.sh"]),
            "script with a pipe": with_project(ceremony_scripts=["a.sh|b.sh"]),
            "marker not text": with_project(markers=[1]),
            "remote_markers not a list": with_project(remote_markers="acme-app"),
            "typo in a project key": with_project(scopedirs=["~/projects/acme-co"]),
            "typo in a top key": {"project": [acme_project()]},
            "prefixes a string": {"projects": [acme_project()], "admin_mcp_prefixes": "mcp__x__"},
            "prefix not an mcp prefix": {"projects": [acme_project()], "admin_mcp_prefixes": ["aws-mcp"]},
            "prefix missing the trailing __": {"projects": [acme_project()], "admin_mcp_prefixes": ["mcp__x"]},
            "prefix would match every server": {"projects": [acme_project()], "admin_mcp_prefixes": ["mcp__"]},
            "prefixes but no project": {"projects": [], "admin_mcp_prefixes": [ACME_ADMIN]},
        }

    def test_every_call_is_denied_with_a_reason_that_names_the_file(self):
        for label, cfg in self.bad_configs().items():
            self.write_config(cfg)
            for d in (self.bash("ls", cwd="/tmp"), g.check({"tool_name": "mcp__docs__search", "tool_input": {}}),
                      g.check({"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}})):
                self.assertBlocked(d, label)
                self.assertIn(self.config_file, d.reason, label)

    def test_an_unreadable_config_denies(self):
        self.write_config(fixture_config())
        os.chmod(self.config_file, 0)
        if os.access(self.config_file, os.R_OK):
            self.skipTest("running as a user that can read a mode 0 file")
        self.assertBlocked(self.bash("ls", cwd="/tmp"))

    def test_a_config_that_is_a_folder_or_not_utf8_denies(self):
        os.remove(self.config_file)
        os.mkdir(self.config_file)
        self.assertBlocked(self.bash("ls", cwd="/tmp"))
        os.rmdir(self.config_file)
        with open(self.config_file, "wb") as f:
            f.write(b"\xff\xfe\x00")
        self.assertBlocked(self.bash("ls", cwd="/tmp"))

    def test_a_malformed_config_denies_through_stdin(self):
        self.write_config("{not json")
        env = {**os.environ}
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "release_gate.py")],
                           input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}),
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_fixing_the_config_restores_normal_behaviour(self):
        self.write_config("{not json")
        self.assertBlocked(self.bash("ls"))
        self.write_config(fixture_config())
        self.assertAllowed(self.bash("ls"))

    def test_a_config_with_absolute_paths_and_defaults_works(self):
        self.write_config({"projects": [{"name": "abs", "scope_dirs": [os.path.join(self.home, "projects/acme-co")],
                                         "approvals_dir": os.path.join(self.home, "projects/acme-co/.approvals")}]})
        d = self.bash("git push --tags")
        self.assertBlocked(d)
        self.assertIn(f"touch {self.home}/projects/acme-co/.approvals/dispatch\n", d.reason)
        self.assertAllowed(self.bash("utils/ship_release.sh"), "no ceremony_scripts listed, none gated")


class FailsClosed(GateTest):
    def test_unreadable_command_or_cwd_is_denied(self):
        self.assertBlocked(g.check({"tool_name": "Bash", "tool_input": {"command": ["git", "push", "--tags"]}, "cwd": "/tmp"}))
        self.assertBlocked(g.check({"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": 7}))
        self.assertBlocked(g.check({"tool_name": ["Bash"], "tool_input": {"command": "ls"}}))
        self.assertBlocked(g.check({"tool_name": "Write", "tool_input": {"file_path": 5}}))

    def test_an_internal_error_propagates_so_run_denies(self):
        original = g.bash_lane
        g.bash_lane = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            with self.assertRaises(RuntimeError):
                self.bash("git push --tags")
        finally:
            g.bash_lane = original


class RealHookProcess(GateTest):
    """The script as Claude Code runs it: event JSON on stdin, decision JSON on stdout."""

    def run_raw(self, stdin_text):
        env = {**os.environ}
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "release_gate.py")], input=stdin_text,
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None

    def run_hook(self, event):
        return self.run_raw(json.dumps(event))

    def bash_event(self, command):
        return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.proj_cwd}

    def test_blocks_a_tag_push_through_stdin(self):
        out = self.run_hook(self.bash_event(f"git push origin {CALVER}"))
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(CALVER, out["permissionDecisionReason"])

    def test_allows_clean_commands_through_stdin(self):
        self.assertIsNone(self.run_hook(self.bash_event("git push -u origin feat/265-report-edit")))
        self.assertIsNone(self.run_hook(self.bash_event("npm test")))

    def test_the_users_go_ahead_works_once_through_stdin(self):
        self.approve("dispatch")
        out = self.run_hook(self.bash_event("gh workflow run deploy-production.yml"))
        self.assertIn("consumed", out["additionalContext"])
        self.assertNotIn("permissionDecision", out)
        out = self.run_hook(self.bash_event("gh workflow run deploy-production.yml"))
        self.assertEqual(out["permissionDecision"], "deny")

    def test_admin_mutation_blocked_and_docs_allowed_through_stdin(self):
        out = self.run_hook({"tool_name": f"{ACME_ADMIN}aws___run_script", "tool_input": {"script": "import boto3\nboto3.client('s3').delete_bucket(Bucket='b')"}})
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIsNone(self.run_hook({"tool_name": f"{ACME_ADMIN}aws___search_documentation", "tool_input": {"query": "s3"}}))

    def test_garbage_input_blocks_through_stdin(self):
        for text in ("not json", "[]", '"string"'):
            self.assertEqual(self.run_raw(text)["permissionDecision"], "deny", text)


if __name__ == "__main__":
    unittest.main()
