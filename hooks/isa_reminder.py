"""Tell Claude, on the next prompt, that the last turn changed ISA-governed code without its ISA (ISA ISC-34).

UserPromptSubmit. Reads what isa_sync.py (the Stop hook) recorded for this session and adds one line, under 40
words, naming the ISA and the files. A turn that owed nothing adds nothing. It never blocks a prompt: if the record
can't be read, it adds nothing.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jetos_hook import context, run  # noqa: E402
import isa_sync  # noqa: E402
import reply_format  # noqa: E402


def check(event: dict):
    if reply_format.headless():
        return None
    try:
        entry = isa_sync.load_state().get(str(event.get("session_id") or "unknown"))
        record = entry.get("owed") if isinstance(entry, dict) else None
        if not isinstance(record, dict) or not record:
            return None
        if not all(isinstance(files, list) and files and all(isinstance(f, str) for f in files)
                   for files in record.values()):
            return None  # not a record isa_sync.py wrote: say nothing rather than something wrong
        return context(isa_sync.reminder(record))
    except Exception:
        return None  # a reminder must never stand between the user and their prompt


if __name__ == "__main__":
    raise SystemExit(run(check, "UserPromptSubmit"))
