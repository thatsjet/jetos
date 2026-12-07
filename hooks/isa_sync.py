"""Record when a turn changed code an ISA governs without touching that ISA (ISA ISC-34). Stop hook, flag-only.

A code file's governing ISA is the nearest ISA.md walking up from the file's folder, stopping at its git repo root
(a folder holding `.git`). An ISA whose frontmatter says `code_sync: off` governs nothing below it. When this turn
made a successful Edit, Write, MultiEdit or NotebookEdit of a governed code file and no successful edit of that
ISA, this records the ISA and the files; isa_reminder.py puts one short line about them in front of Claude on the
next prompt. Editing an ISA.md is never itself owed (it isn't code), and nothing here ever blocks.

Each Stop replaces this session's record with the turn's own, so the reminder names one turn once. Bash edits
don't count, either way: only tool calls name their file reliably. It replaces LifeOS's IsaCodeSyncGate hook, as a
flag instead of a block.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jetos_hook import (EDIT_TOOLS, TranscriptUnreadable, edit_path, is_code_path, run, state_dir,  # noqa: E402
                        turn_tool_calls)

ISA_NAME = "ISA.md"
KEEP_SESSIONS = 50
MAX_ISAS_SHOWN = 2
MAX_FILES_SHOWN = 3
CODE_SYNC_OFF = re.compile(r"^code_sync:\s*[\"']?off[\"']?\s*$", re.M)


def _real(path: str) -> str:
    """The real path of path, or of its nearest existing folder joined with the rest (a file not yet on disk)."""
    path = os.path.abspath(path)
    head, tail = path, []
    while not os.path.exists(head):
        parent = os.path.dirname(head)
        if parent == head:
            return path
        tail.insert(0, os.path.basename(head))
        head = parent
    return os.path.join(os.path.realpath(head), *tail)


def code_sync_off(isa: str) -> bool:
    try:
        with open(isa, encoding="utf-8", errors="replace") as f:
            text = f.read(8192)
    except OSError:
        return False  # an unreadable ISA still governs its tree: the safe reading
    if not text.startswith("---"):
        return False
    end = text.find("\n---", 3)
    return bool(CODE_SYNC_OFF.search(text[3:end if end != -1 else len(text)]))


def governing_isa(path: str) -> str | None:
    """The real path of the ISA.md that governs a code file, or None (not code, no ISA up to the repo root,
    outside any repo, or an ISA with code_sync: off first)."""
    if not os.path.isabs(path) or not is_code_path(path):
        return None
    folder = os.path.dirname(_real(path))
    while True:
        isa = os.path.join(folder, ISA_NAME)
        if os.path.isfile(isa):
            return None if code_sync_off(isa) else os.path.realpath(isa)
        if os.path.exists(os.path.join(folder, ".git")):
            return None
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent


def owed(calls, cwd: str | None = None) -> dict[str, list[str]]:
    """{governing ISA: [code files this turn changed under it]}, leaving out every ISA this turn also edited."""
    written = []
    for call in calls:
        path = edit_path(call.input) if call.name in EDIT_TOOLS and call.answered and not call.error else ""
        if path:
            if not os.path.isabs(path) and isinstance(cwd, str) and os.path.isabs(cwd):
                path = os.path.join(cwd, path)
            written.append(path)
    isas_edited = {os.path.realpath(p) for p in written if os.path.basename(p) == ISA_NAME}
    out: dict[str, list[str]] = {}
    for path in written:
        isa = governing_isa(path)
        real = _real(path)
        if isa and isa not in isas_edited and real not in out.setdefault(isa, []):
            out[isa].append(real)
    return out


def _home(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if home and home != "/" and path.startswith(home + os.sep) else path


def reminder(record: dict[str, list[str]]) -> str:
    """One line, under 40 words, naming each owed ISA and the files changed under it."""
    parts = []
    for isa, files in list(record.items())[:MAX_ISAS_SHOWN]:
        base = os.path.dirname(isa)
        shown = [os.path.relpath(f, base) if f.startswith(base + os.sep) else os.path.basename(f)
                 for f in files[:MAX_FILES_SHOWN]]
        more = f" +{len(files) - MAX_FILES_SHOWN} more" if len(files) > MAX_FILES_SHOWN else ""
        parts.append(f"{_home(isa)} ({', '.join(shown)}{more})")
    extra = len(record) - MAX_ISAS_SHOWN
    also = f" and {extra} more ISAs" if extra > 0 else ""
    it, its = ("that ISA", "its") if len(record) == 1 else ("those ISAs", "their")
    return (f"Last turn changed code governed by {' and '.join(parts)}{also} without editing {it}. "
            f"If the change moved what done means, update {its} criteria.")


def state_path() -> str:
    return os.path.join(state_dir(), "isa-sync.json")


def load_state() -> dict:
    try:
        with open(state_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(data: dict) -> None:
    keep = dict(sorted(data.items(), key=lambda kv: str(kv[1].get("at", "")))[-KEEP_SESSIONS:])
    os.makedirs(state_dir(), mode=0o700, exist_ok=True)
    tmp = state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(keep, f, ensure_ascii=False, indent=1)
    os.replace(tmp, state_path())


def check(event: dict):
    try:
        calls, _ = turn_tool_calls(event.get("transcript_path"))
    except TranscriptUnreadable:
        calls = []  # a flag that can't see the turn records nothing rather than guess
    data = load_state()
    data[str(event.get("session_id") or "unknown")] = {
        "owed": owed(calls, event.get("cwd")), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    save_state(data)
    return None


if __name__ == "__main__":
    raise SystemExit(run(check, "Stop"))
