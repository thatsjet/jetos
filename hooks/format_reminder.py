"""Tell Claude, on the next prompt, what its last reply broke in the reply format (ISA ISC-31).

UserPromptSubmit. Reads what reply_format.py (the Stop hook) recorded for this session. A clean last reply
adds nothing to the prompt; a broken one adds one line, about 40 words, naming each break and the rule.
It never blocks a prompt: if the record can't be read, it adds nothing.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jetos_hook import context, run  # noqa: E402
import reply_format  # noqa: E402


def check(event: dict):
    if reply_format.headless():
        return None
    try:
        entry = reply_format.load_state().get(str(event.get("session_id") or "unknown"))
        found = entry.get("breaks") if isinstance(entry, dict) else None
    except Exception:
        return None  # a cosmetic reminder must never stand between the user and their prompt
    if not found:
        return None
    return context(f"Your last reply broke the reply format: {'; '.join(found)}. The format: {reply_format.RULE}.")


if __name__ == "__main__":
    raise SystemExit(run(check, "UserPromptSubmit"))
