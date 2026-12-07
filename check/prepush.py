"""Decide whether a push may go ahead (ISA ISC-8). git runs githooks/pre-push, which calls `bin/jetos pre-push`.

A machine whose role is work (~/.config/jetos/doctor.toml) never pushes at all (ISC-40).

`jetos check` runs on the working tree, so a push is only allowed when the working tree is exactly what is
being pushed: the commit being pushed is the checked-out one, and nothing is modified or untracked. Then the
checks run, and any failure refuses the push. Deleting a remote branch pushes no code and is allowed.
"""
import os
import tomllib
from dataclasses import dataclass

ZERO = "0" * 40


@dataclass(frozen=True)
class Plan:
    ok: bool
    reason: str = ""
    baseline: str | None = None   # remote commit to compare the ISA against, when git has it


def role_file() -> str:
    base = os.environ.get("JETOS_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".config", "jetos")
    return os.path.join(base, "doctor.toml")


def role_from_file(path: str):
    """(role, problem): (None, "") when there's no file, and role "laptop" when the file names none."""
    if not os.path.isfile(path):
        return None, ""
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError) as e:
        return None, f"{path} can't be read ({e})"
    return data.get("role", "laptop"), ""


def role_plan(role, problem: str) -> Plan | None:
    """A refusal when this machine may not push at all, else None. A work machine never pushes, so nothing from an
    employer's machine can reach the repo (ISA ISC-40). A role file that can't be read, or names a role this gate
    doesn't know, refuses too: the gate fails closed rather than guess which machine this is."""
    if problem:
        return Plan(False, f"{problem}, so this push gate can't tell whether this is a work machine. Fix that file "
                           "(role = \"laptop\", \"server\" or \"work\"), then push again.")
    if role == "work":
        return Plan(False, "this machine's role is work (~/.config/jetos/doctor.toml), and a work machine never "
                           "pushes to this repo, so nothing from it can reach the repo.")
    if role not in (None, "laptop", "server"):
        return Plan(False, f"~/.config/jetos/doctor.toml names role {role!r}, which this push gate doesn't know. "
                           "Set role = \"laptop\", \"server\" or \"work\", then push again.")
    return None


def plan(stdin_lines, head: str, dirty: bool, have_commit) -> Plan:
    """stdin_lines: what git gives pre-push (`<local ref> <local sha> <remote ref> <remote sha>` per line).
    have_commit(sha) says whether that commit exists locally."""
    updates = []
    for line in stdin_lines:
        parts = line.split()
        if not parts:
            continue
        if len(parts) != 4:
            return Plan(False, f"unexpected pre-push input: {line.strip()!r}")
        updates.append(parts)
    pushes = [u for u in updates if u[1] != ZERO and set(u[1]) != {"0"}]
    if not pushes:
        return Plan(True, "nothing to check (no commits pushed)")
    for local_ref, local_sha, remote_ref, _ in pushes:
        if local_sha != head:
            return Plan(False, f"{local_ref} is not the checked-out commit. Only the checked-out commit can be "
                               f"pushed, so what was checked is what goes up. Check out {local_ref} and push again.")
    if dirty:
        return Plan(False, "the working tree has uncommitted or untracked files, so the checks wouldn't be "
                           "checking what's pushed. Commit or stash them (`git status`), then push again.")
    baseline = None
    for _, _, _, remote_sha in pushes:
        if remote_sha != ZERO and set(remote_sha) != {"0"} and have_commit(remote_sha):
            baseline = remote_sha
            break
    return Plan(True, "", baseline)
