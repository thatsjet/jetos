"""Point Claude at memory notes that match the prompt, only when the match is strong (ISA ISC-29, D9).

UserPromptSubmit. Searches $JETOS_MEMORY_DIR/notes with memory/jetos_memory.py and adds at most 3 pointers
(title, path, first sentence), about 100 words at most, and only when a note clears the recall threshold set
by memory/evals/recall.jsonl. Most prompts get nothing. Claude can search for more itself:
bin/jetos memory search WORDS. A failure here adds nothing; it never stands between the user and their prompt.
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
    prompt = event.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    try:
        hits = jetos_memory.recall(jetos_memory.load(os.path.join(jetos_memory.memory_dir(), "notes")), prompt)
    except Exception:
        return None
    if not hits:
        return None
    lines = ["Memory notes that may help (read one only if it matters here):"]
    for _, note, _ in hits:
        lines.append(f"- {note.title} ({note.path}): {jetos_memory.first_sentence(note.body, 15)}")
    return context("\n".join(lines))


if __name__ == "__main__":
    raise SystemExit(run(check, "UserPromptSubmit"))
