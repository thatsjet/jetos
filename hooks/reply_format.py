"""Measure every finished reply against the user's reply format (ISA ISC-31). Stop hook, flag-only.

The format: open on the answer, at most 15 prose lines (unless the user asked for depth), a blank line between
bullets, at most 2 em-dashes, no banned AI-slop words, and a last line starting with 🗣️ whose spoken text
is at most 110 characters.

It never blocks. LifeOS's FormatGate blocked until the user ratified flag-only on 2026-09-21, because a block
held finished answers back and forced a rewrite. So this hook records what the reply broke, and
format_reminder.py puts one line about it in front of Claude on the next prompt.

It replaces LifeOS's FormatGate and DriftReminder hooks and measures the way they did: code, inline code and
blockquotes don't count as prose, and quoted text never counts as a banned word.
Banned words: hooks/data/banned_vocab.json, JetOS's own list.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jetos_hook import log_event, run, state_dir  # noqa: E402

LINE_CAP = 15
EM_DASH_MAX = 2
CLOSER_MAX_CHARS = 110
RULE = ("open on the answer; at most 15 prose lines; a blank line between bullets; at most 2 em-dashes; "
        "end with a 🗣️ line of at most 110 spoken characters")
DEPTH_RE = re.compile(
    r"\b(extensive|thorough|comprehensive|exhaustive|deep[\s-]?dive|in[\s-]depth|detailed|long[\s-]form|"
    r"full (?:analysis|report|breakdown|write[\s-]?up)|go deep|be verbose|everything (?:you|we) (?:know|have))\b",
    re.I)
CLOSER_PREFIX = re.compile(r"^\s*🗣️\s*[^:]{0,24}:\s*")
LIST_ITEM = re.compile(r"^(\s*)(?:[-*+]|\d+\.)\s+\S")
HEADLESS_ENTRYPOINTS = ("sdk-cli", "sdk-ts", "sdk-py")
KEEP_SESSIONS = 50


def _banned():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "banned_vocab.json"),
              encoding="utf-8") as f:
        d = json.load(f)
    rows = [(c["label"], re.compile(c["pattern"], re.I if "i" in c.get("flags", "") else 0))
            for c in d["collocations"] + d.get("user_collocations", [])]
    return re.compile(d["vocab_regex"], re.I), rows


VOCAB_RE, COLLOCATIONS = _banned()


def strip_code(text: str) -> str:
    """Prose only: no fenced code, inline code or blockquote lines."""
    text = re.sub(r"```[\s\S]*?```", "", text)
    text = re.sub(r"`[^`]*`", "", text)
    return "\n".join(line for line in text.split("\n") if not re.match(r"^\s*>", line))


def mask_quotes(prose: str) -> str:
    prose = re.sub(r'"[^"\n]{1,300}"', " ", prose)
    return re.sub(r"“[^”\n]{1,300}”", " ", prose)


def packed_bullets(text: str) -> int:
    lines = re.sub(r"```[\s\S]*?```", "", text).split("\n")
    pairs = 0
    for prev, cur in zip(lines, lines[1:]):
        a, b = LIST_ITEM.match(prev), LIST_ITEM.match(cur)
        if a and b and len(a.group(1)) == len(b.group(1)):
            pairs += 1
    return pairs


def first_banned(text: str) -> str | None:
    prose = mask_quotes(strip_code(text))
    hit = VOCAB_RE.search(prose)
    if hit:
        return hit.group(0).lower()
    for label, pattern in COLLOCATIONS:
        if pattern.search(prose):
            return label
    return None


def breaks(text: str, cap: int | None = LINE_CAP) -> list[str]:
    """What this reply broke, in words Claude can act on. Empty means clean."""
    out = []
    visible = [line for line in text.split("\n") if line.strip()]
    closers = [line for line in visible if "🗣️" in line]
    if not closers:
        out.append("no 🗣️ closer")
    elif "🗣️" not in visible[-1]:
        out.append("the 🗣️ closer isn't the last line")
    if closers:
        spoken = len(CLOSER_PREFIX.sub("", closers[-1]).strip())
        if spoken > CLOSER_MAX_CHARS:
            out.append(f"closer {spoken} chars (spoken cap {CLOSER_MAX_CHARS})")
    prose = strip_code(text)
    dashes = prose.count("—")
    if dashes > EM_DASH_MAX:
        out.append(f"{dashes} em-dashes (max {EM_DASH_MAX})")
    word = first_banned(text)
    if word:
        out.append(f"banned word '{word}'")
    packed = packed_bullets(text)
    if packed:
        out.append(f"{packed} bullet{'s' if packed != 1 else ''} with no blank line before {'them' if packed != 1 else 'it'}")
    lines = sum(1 for line in prose.split("\n") if line.strip())
    if cap is not None and lines > cap:
        out.append(f"{lines} lines (cap {cap})")
    return out


def _entries(transcript_path: str | None):
    if not transcript_path or not os.path.isfile(transcript_path):
        return []
    with open(transcript_path, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()[-400:]
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _texts(entry: dict) -> list[str]:
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return []


def last_prompt(entries) -> str:
    """The last thing the user typed: a user entry with text that isn't a tool result or a harness injection."""
    for e in reversed(entries):
        if e.get("type") != "user" or e.get("isMeta"):
            continue
        content = (e.get("message") or {}).get("content")
        if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            continue
        text = "\n".join(_texts(e)).strip()
        if text and not text.startswith("<"):
            return text
    return ""


def last_reply(entries) -> str:
    """Fallback when Claude Code doesn't send last_assistant_message: the last assistant entry's text."""
    for e in reversed(entries):
        if e.get("type") == "assistant":
            text = "\n".join(_texts(e)).strip()
            if text:
                return text
    return ""


def state_path() -> str:
    return os.path.join(state_dir(), "reply-format.json")


def load_state() -> dict:
    try:
        with open(state_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(data: dict) -> None:
    keep = dict(sorted(data.items(), key=lambda kv: kv[1].get("at", ""))[-KEEP_SESSIONS:])
    os.makedirs(state_dir(), mode=0o700, exist_ok=True)
    tmp = state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(keep, f, ensure_ascii=False, indent=1)
    os.replace(tmp, state_path())


def headless() -> bool:
    return bool(os.environ.get("JETOS_HEADLESS")) or os.environ.get("CLAUDE_CODE_ENTRYPOINT") in HEADLESS_ENTRYPOINTS


def check(event: dict):
    if headless():
        return None
    entries = None
    text = event.get("last_assistant_message")
    if not isinstance(text, str) or not text.strip():
        entries = _entries(event.get("transcript_path"))
        text = last_reply(entries)
    if not text.strip():
        return None
    if entries is None:
        entries = _entries(event.get("transcript_path"))
    cap = None if DEPTH_RE.search(last_prompt(entries)) else LINE_CAP
    found = breaks(text, cap)
    session = str(event.get("session_id") or "unknown")
    data = load_state()
    data[session] = {"breaks": found, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    save_state(data)
    if found:
        log_event({"hook": "reply_format.py", "event": "Stop", "action": "flag", "reason": "; ".join(found)})
    return None


if __name__ == "__main__":
    raise SystemExit(run(check, "Stop"))
