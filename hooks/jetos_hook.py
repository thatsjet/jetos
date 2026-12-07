"""Shared plumbing for JetOS hooks.

A hook is a pure function `check(event: dict) -> Decision | None` plus, at the bottom of its file:

    if __name__ == "__main__":
        raise SystemExit(run(check, "PreToolUse"))

run() reads Claude Code's event JSON from stdin, calls check(), and answers in Claude Code's hook format.
If check() raises, PreToolUse and UserPromptSubmit hooks block the call (fail closed). Other events tell
Claude the check didn't run, without blocking. Python standard library only.

turn_tool_calls() reads what the current turn actually did from Claude Code's transcript (verification_gate.py
and isa_sync.py judge a turn by its tool calls, never by the reply's wording).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass, field

FAIL_CLOSED_EVENTS = ("PreToolUse", "UserPromptSubmit")
TRANSCRIPT_TAIL_BYTES = 8 * 1024 * 1024
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
# Records and media, never behavior: an edit to one of these is not a code edit.
NOT_CODE_EXTENSIONS = (
    ".md", ".markdown", ".txt", ".rst", ".adoc",
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".svg", ".ico", ".bmp", ".tif", ".tiff", ".heic",
    ".mp4", ".webm", ".mov", ".m4v", ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".pdf",
    ".woff", ".woff2", ".ttf", ".otf", ".eot")
NOT_CODE_NAMES = ("isa.html", ".gitignore", ".gitattributes", "license", "licence", "notice", "authors", "copying",
                  "changelog")


@dataclass(frozen=True)
class Decision:
    action: str  # "deny" | "ask" | "context"
    reason: str = ""


def deny(reason: str) -> Decision:
    return Decision("deny", reason)


def ask(reason: str) -> Decision:
    return Decision("ask", reason)


def context(text: str) -> Decision:
    return Decision("context", text)


def config_dir() -> str:
    return os.environ.get("JETOS_CONFIG_DIR") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "jetos")


def state_dir() -> str:
    return os.environ.get("JETOS_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "jetos")


def tool_text(event: dict) -> str:
    """Everything a tool call would send or write, as one searchable string."""
    return json.dumps(event.get("tool_input", ""), ensure_ascii=False)


def bash_command(event: dict) -> str:
    tool_input = event.get("tool_input") or {}
    return tool_input.get("command", "") if isinstance(tool_input, dict) else ""


def is_code_path(path: str) -> bool:
    """A file whose change can change behavior. Docs (an ISA.md included), media and licence files are not."""
    name = os.path.basename(path).lower()
    return bool(name) and name not in NOT_CODE_NAMES and not name.endswith(NOT_CODE_EXTENSIONS)


def edit_path(tool_input: dict) -> str:
    """The file an Edit, Write, MultiEdit or NotebookEdit call names, or ""."""
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    return path if isinstance(path, str) else ""


# ---- the transcript: what this turn actually did -------------------------------------------------------

class TranscriptUnreadable(Exception):
    """The current turn can't be known: no transcript, an unreadable one, or a line of the turn that isn't JSON."""


@dataclass
class ToolCall:
    """One tool call of the current turn, made by this session (not a sub-agent), paired with its result by id."""
    order: int
    name: str
    input: dict = field(default_factory=dict)
    answered: bool = False   # a tool_result came back; an unanswered call is no evidence that anything ran
    error: bool = False      # the result's is_error flag (for Bash, a non-zero exit)
    result: str = ""


def _written_by(entry: dict, role: str) -> bool:
    """Every role field the entry carries names role, and it carries at least one. `human` is the user, and
    `type: "message"` is a neutral envelope that names no role."""
    message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
    named = [entry.get("type") if entry.get("type") != "message" else None, entry.get("role"), message.get("role")]
    named = ["user" if r == "human" else r for r in named if isinstance(r, str)]
    return bool(named) and all(r == role for r in named)


def _blocks(entry: dict):
    message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
    content = message.get("content", entry.get("content"))
    return content


def _opens_turn(entry: dict) -> bool:
    """The user typed this: a user entry with text, not a tool result, a harness injection or a sub-agent's."""
    if not _written_by(entry, "user") or entry.get("isMeta") is True or entry.get("isSidechain") is True:
        return False
    content = _blocks(entry)
    if isinstance(content, str):
        return bool(content.strip())
    if not isinstance(content, list):
        return False
    if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return False
    return any(isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) and b["text"].strip()
               for b in content)


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def _read_lines(path: str, whole: bool) -> tuple[list[bytes], bool]:
    """The transcript's lines (its last TRANSCRIPT_TAIL_BYTES unless whole), and whether the first was cut off."""
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        cut = not whole and size > TRANSCRIPT_TAIL_BYTES
        if cut:
            f.seek(size - TRANSCRIPT_TAIL_BYTES)
        data = f.read()
    lines = data.split(b"\n")
    return (lines[1:] if cut else lines), cut


def _current_turn(lines: list[bytes]) -> tuple[list[dict], bytes | None, bool]:
    """(the entries from the turn's opening prompt on, that prompt's raw line or None, a line of it was malformed)."""
    turn: list[dict] = []
    malformed = False
    for raw in reversed(lines):
        text = raw.strip()
        if not text:
            continue
        try:
            entry = json.loads(text.decode("utf-8", errors="replace"))
        except ValueError:
            entry = None
        if not isinstance(entry, dict):
            malformed = True
            continue
        turn.append(entry)
        if _opens_turn(entry):
            turn.reverse()
            return turn, text, malformed
    turn.reverse()
    return turn, None, malformed


def turn_tool_calls(transcript_path) -> tuple[list[ToolCall], str]:
    """The current turn's tool calls in the order they were made, and an id for the turn.

    The turn starts at the last prompt the user typed. Only the main session's calls count: an entry a sub-agent
    wrote (isSidechain) is skipped. A result answers a call only when a user entry carries it after the call. Raises
    TranscriptUnreadable when the turn can't be known, so a caller never mistakes "unreadable" for "did nothing".
    Reads the last 8 MiB, or the whole file when the turn began before that.
    """
    if not isinstance(transcript_path, str) or not transcript_path:
        raise TranscriptUnreadable("no transcript path was given")
    try:
        if not os.path.isfile(transcript_path):
            raise TranscriptUnreadable("the transcript is not a file")
        lines, cut = _read_lines(transcript_path, whole=False)
        entries, opener, malformed = _current_turn(lines)
        if opener is None and cut:
            lines, _ = _read_lines(transcript_path, whole=True)
            entries, opener, malformed = _current_turn(lines)
    except OSError as e:
        raise TranscriptUnreadable(f"the transcript could not be read ({type(e).__name__})") from e
    if malformed:
        raise TranscriptUnreadable("a line of the current turn is not a transcript entry")
    calls: list[ToolCall] = []
    by_id: dict[str, ToolCall] = {}
    for entry in entries:
        content = _blocks(entry)
        if entry.get("isSidechain") is True or not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and _written_by(entry, "assistant"):
                call_id, name = block.get("id"), block.get("name")
                if not isinstance(call_id, str) or not isinstance(name, str) or call_id in by_id:
                    continue
                tool_input = block.get("input") if isinstance(block.get("input"), dict) else {}
                by_id[call_id] = ToolCall(order=len(calls), name=name, input=tool_input)
                calls.append(by_id[call_id])
            elif block.get("type") == "tool_result" and _written_by(entry, "user"):
                call = by_id.get(block.get("tool_use_id"))
                if call is None or call.answered:
                    continue
                call.answered = True
                call.error = block.get("is_error") is True
                call.result = _result_text(block.get("content"))
    turn_id = hashlib.sha256(opener).hexdigest()[:16] if opener is not None else "whole-transcript"
    return calls, turn_id


def render(decision: Decision | None, event: str) -> str:
    """The stdout Claude Code expects for this decision (exit code is always 0)."""
    if decision is None:
        return ""
    if decision.action not in ("deny", "ask", "context"):
        raise ValueError(f"unknown action {decision.action!r}")
    if event == "PreToolUse":
        if decision.action == "context":
            out = {"hookEventName": event, "additionalContext": decision.reason}
        else:
            out = {"hookEventName": event, "permissionDecision": decision.action,
                   "permissionDecisionReason": decision.reason}
        return json.dumps({"hookSpecificOutput": out})
    if event in ("UserPromptSubmit", "PostToolUse"):
        if decision.action == "deny":
            return json.dumps({"decision": "block", "reason": decision.reason})
        return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": decision.reason}})
    if event == "SessionStart":
        return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": decision.reason}})
    if event == "Stop":
        # deny makes Claude keep going with the reason; context is a notice shown to the user, not to Claude.
        if decision.action == "deny":
            return json.dumps({"decision": "block", "reason": decision.reason})
        return json.dumps({"systemMessage": decision.reason})
    raise ValueError(f"unsupported hook event {event!r}")


def log_event(record: dict) -> None:
    """Append one line to the JetOS hook log. Never raises."""
    try:
        path = os.path.join(state_dir(), "hooks.jsonl")
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **record}) + "\n")
    except Exception:
        pass


def run(check, event: str, stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    name = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else "hook"
    tool = None
    try:
        payload = json.loads(stdin.read() or "{}")
        if not isinstance(payload, dict):
            raise ValueError("hook input is not a JSON object")
        tool = payload.get("tool_name")
        decision = check(payload)
    except Exception as e:
        log_event({"hook": name, "event": event, "tool": tool, "action": "error", "error": type(e).__name__})
        if event in FAIL_CLOSED_EVENTS:
            decision = deny(f"JetOS hook {name} failed ({type(e).__name__}), so this was blocked. "
                            "Fix it, then run: python3 -m unittest discover -s hooks/tests")
        else:
            decision = context(f"JetOS hook {name} failed ({type(e).__name__}); its check did not run.")
    if decision is not None:
        log_event({"hook": name, "event": event, "tool": tool, "action": decision.action,
                   "reason": decision.reason[:300]})
    out = render(decision, event)
    if out:
        stdout.write(out)
    return 0
