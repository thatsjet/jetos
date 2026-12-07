"""Point Claude at memory notes that match the prompt, only when the match is strong (ISA ISC-29, D9).

UserPromptSubmit. Searches $JETOS_MEMORY_DIR/notes with memory/jetos_memory.py and adds at most 3 pointers
(title, path, first sentence), about 100 words at most, and only when a note clears the recall rule. When LM
Studio's local embedding model answers (memory/jetos_embed.py), a note needs a close meaning as well as a
keyword match; when it doesn't, within about a second, keywords decide alone. Most prompts get nothing. Claude
can search for more itself: bin/jetos memory search WORDS. A failure here adds nothing; it never stands between
the user and their prompt.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "memory"))
from jetos_hook import context, run  # noqa: E402
import jetos_embed  # noqa: E402
import jetos_memory  # noqa: E402


def meaning(notes, prompt: str):
    """Each note's cosine with the prompt, or None (keywords alone) on any failure."""
    try:
        return jetos_embed.cosines(notes, prompt)
    except Exception:
        return None


def check(event: dict):
    prompt = event.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    try:
        notes = jetos_memory.load(os.path.join(jetos_memory.memory_dir(), "notes"))
        hits = jetos_memory.recall(notes, prompt, cosines=meaning(notes, prompt))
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
