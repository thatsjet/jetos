"""Load the user's memory core at the start of every session, and again after compaction (ISA ISC-29, D9).

SessionStart. The core is $JETOS_MEMORY_DIR/core.md (default ~/.config/jetos/memory/core.md), at most 300
words. Loading it once per session, instead of on every prompt like LifeOS's ~1,000 words, keeps it in
context for the whole session at a fraction of the cost. Over budget, whole lines load up to 300 words and
Claude is told to ask the user to trim it. No core file means nothing is added.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "memory"))
from jetos_hook import context, run  # noqa: E402
import jetos_memory  # noqa: E402


def check(event: dict):
    text, total = jetos_memory.core_text()
    if text is None:
        return None
    path = os.path.join(jetos_memory.memory_dir(), "core.md")
    head = f"The user's memory core ({path}):"
    if total > jetos_memory.CORE_BUDGET:
        head = (f"The user's memory core is {total} words, over its {jetos_memory.CORE_BUDGET}-word budget, so only "
                f"the first lines load. Ask the user to trim {path}.")
    return context(f"{head}\n{text}")


if __name__ == "__main__":
    raise SystemExit(run(check, "SessionStart"))
