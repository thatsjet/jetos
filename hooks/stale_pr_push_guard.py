"""Stops `git push` to a branch whose pull request is already merged or closed.

Ported from LifeOS StalePrPushGuard.hook.ts. Origin: 2026-08-24 (the #324 race): a commit was pushed to a PR
branch minutes after the user squash-merged it. Closed PRs emit no pull_request events, so the commit sat on a dead
branch, with no CI and never in main, while a checks watcher misread the pre-merge run as current.

Runs on PreToolUse, matcher `Bash`. For each branch-shaped `git push` in the command (tolerant of
`git -C <path> push`) it works out the branch being pushed to, asks `gh pr list --head <branch> --state all`,
and denies if the branch has PRs and none is OPEN. Passes: tag pushes, deletions (`--delete`, `-d`, `:ref`),
main/master (the prod gate's domain), branches with no PR, branches with an open PR, detached HEAD.

Override for the rare intentional push: include STALE_PR_PUSH_OK=1 in the command.

When PR state can't be determined (gh missing, offline, not logged in, timed out, not a GitHub repo, or
unreadable output) the hook ASKS instead of allowing. The original allowed silently. A deny would wedge every
push whenever gh is unavailable while git still works, and a silent allow brings back the #324 failure, so the
choice goes to the user with the reason on screen. A bug inside the hook itself still blocks (run() denies).

Differences from the TypeScript original:
  - Every `git push` in a chained command is checked; the original looked at the first only.
  - `git push origin HEAD:feat/x` and `+feat:feat` check the destination branch (feat/x), where the original
    checked the left side of the colon and let `HEAD:...` through.
  - Options that take a separate value (`-o ci.skip`, `--push-option x`) are skipped, not read as the remote.
  - A relative or `~` path after `-C` is resolved before gh runs.
The subprocess call is injectable: check(event, runner=...) where runner(argv, cwd, timeout) returns
(ok, stdout).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jetos_hook import ask, deny, run  # noqa: E402

OVERRIDE = "STALE_PR_PUSH_OK=1"
TIMEOUT_SECONDS = 6
# `git` + global options + `push` + the rest of the pipeline segment.
PUSH_RE = re.compile(
    r"\bgit\b((?:\s+-[Cc]\s+\S+|\s+-c\s+\S+|\s+--[\w-]+(?:=\S+)?)*)\s+push\b([^|;&]*)", re.A)
C_DIR_RE = re.compile(r"-C\s+(\S+)", re.A)
VALUE_OPTIONS = ("-o", "--push-option", "--receive-pack", "--exec", "--repo")


def run_command(argv: list[str], cwd: str, timeout: float = TIMEOUT_SECONDS) -> tuple[bool, str]:
    """Run a command; (succeeded, stdout). Missing program, bad cwd or timeout is (False, '')."""
    try:
        r = subprocess.run(argv, cwd=cwd or None, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False, ""


def pushed_branch(push_args: str, cwd: str, runner) -> str | None:
    """The remote branch a push targets: the refspec destination, else the current branch. None = no branch."""
    tokens: list[str] = []
    skip = False
    for t in push_args.split():
        if skip:
            skip = False
        elif t in VALUE_OPTIONS:
            skip = True
        elif t and not t.startswith("-"):
            tokens.append(t)
    if len(tokens) >= 2:
        refspec = tokens[1].lstrip("+")
        dest = refspec.split(":", 1)[1] if ":" in refspec else refspec
        return re.sub(r"^refs/heads/", "", dest)
    ok, head = runner(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd, TIMEOUT_SECONDS)
    if not ok or head == "HEAD":
        return None  # detached or unknown: nothing to check
    return head


def check_push(match: re.Match, event: dict, runner):
    global_opts, push_args = match.group(1) or "", (match.group(2) or "").strip()
    # Tags (the prod gate's domain) and deletions are out of scope.
    if re.search(r"(^|\s)--tags(\s|$)", push_args) or re.search(r"refs/tags/", push_args):
        return None
    if re.search(r"(^|\s)(--delete|-d)(\s|$)", push_args) or re.search(r"(^|\s):\S+", push_args):
        return None
    cwd = event.get("cwd") or os.getcwd()
    c_dir = C_DIR_RE.search(global_opts)
    if c_dir:
        cwd = os.path.join(cwd, os.path.expanduser(c_dir.group(1)))
    branch = pushed_branch(push_args, cwd, runner)
    if not branch or branch == "HEAD" or branch in ("main", "master"):
        return None
    ok, out = runner(["gh", "pr", "list", "--head", branch, "--state", "all",
                      "--json", "number,state", "--limit", "10"], cwd, TIMEOUT_SECONDS)
    prs = None
    if ok:
        try:
            parsed = json.loads(out)
            if isinstance(parsed, list) and all(isinstance(p, dict) for p in parsed):
                prs = parsed
        except ValueError:
            pass
    if prs is None:
        return ask(f"StalePrPushGuard: couldn't check whether branch '{branch}' has a merged or closed PR "
                   "(gh is missing, offline, not logged in, timed out, or this isn't a GitHub repo). "
                   "Check the PR state yourself: a push to a merged or closed PR's branch runs no CI and never "
                   f"reaches main. If it's fine to push, approve, or re-run with {OVERRIDE} prepended.")
    if not prs or any(p.get("state") == "OPEN" for p in prs):
        return None
    newest = prs[0]
    return deny(f"StalePrPushGuard: PR #{newest.get('number')} for branch '{branch}' is {newest.get('state')}. "
                "Pushing here lands on a dead branch: closed PRs run no CI and nothing reaches main "
                "(this bit us 2026-08-24: #324/e54c0b9). Instead: branch from up-to-date origin/main, "
                "cherry-pick your commit(s), and open a NEW PR. If pushing to this branch really is intended, "
                f"re-run the command with {OVERRIDE} prepended.")


def check(event: dict, runner=None):
    runner = runner or run_command
    if event.get("tool_name") != "Bash":
        return None
    tool_input = event.get("tool_input")
    command = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
    if not command:
        return None
    if not isinstance(command, str):
        return deny("StalePrPushGuard: the Bash command is not text, so it can't be checked. Fix the call.")
    if OVERRIDE in command:
        return None
    for match in PUSH_RE.finditer(command):
        decision = check_push(match, event, runner)
        if decision is not None:
            return decision
    return None


if __name__ == "__main__":
    raise SystemExit(run(check, "PreToolUse"))
