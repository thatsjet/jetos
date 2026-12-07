"""The user's memory: a small always-on core plus notes searched only when a prompt needs them (ISA ISC-29, D9).

    $JETOS_MEMORY_DIR (default ~/.config/jetos/memory: the user's data, never this repo, D13)
      core.md     loaded at session start by hooks/memory_core.py; at most 300 words
      notes/      markdown notes, one idea per file; searched per prompt by hooks/memory_recall.py
      evals/recall.jsonl   the user's own recall cases (real prompts), for `memory eval`

    bin/jetos memory search WORDS [--corpus DIR]   the top notes for WORDS, with scores
    bin/jetos memory eval [--corpus DIR]           run evals/recall.jsonl against a corpus, keywords alone and
                                                   with meaning; exit 1 when meaning does worse on either count
    bin/jetos memory embed [--corpus DIR]          a meaning vector for every note that lacks one
    bin/jetos memory core                          word count of core.md against its budget

Search is BM25 over each note's title (counted three times) and body, rebuilt on every call: no index file
to go stale (ISC-13). With keywords alone, a prompt gets pointers only when a note matches at least two of its
words and scores above RECALL_MIN_SCORE, so short prompts like "push" or "go ahead" get nothing. When LM Studio's
local embedding model answers (memory/jetos_embed.py, the only part that talks to it), a note with a vector also
needs a close meaning: see recall(). Search and recall stay pure and standard library only.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass

CORE_BUDGET = 300
RECALL_K = 3
RECALL_MIN_TERMS = 2
RECALL_MIN_SCORE = 12.0  # set by 21 real past prompts on 2026-12-06: 7 of 11 recalled, 0 of 10 noisy
# A note with a vector needs both signals: a little keyword overlap and a close meaning. Set on 2026-12-07 by 103
# real prompts (58 should bring back a note, 45 nothing): keywords alone 23 of 58 hit and 30 of 45 quiet, with
# meaning 29 of 58 and 37 of 45. Its odd and even lines each improve on both counts.
MEANING_MIN_COSINE = 0.69
MEANING_MIN_BM25 = 5.0
TITLE_WEIGHT = 3
K1, B = 1.2, 0.75
SKIP_FILES = {"readme.md", "_schema.md", "core.md"}
STOP = set("""a about above after again all also am an and any are as at be because been before being below
between both but by can could did do does doing done down during each else even ever every few for from further
get got had has have having he her here hers him his how i if in into is it its itself just let lets like ll me
more most my no nor not now of off on once only or other our ours out over own re same she should so some such
than that the their them then there these they this those through to too under until up us very was we were what
when where which while who whom why will with would you your yours yes ok okay go going want need make sure
please thanks thank tell know think see look take give use one two also already still really maybe right well
""".split())


def memory_dir() -> str:
    if os.environ.get("JETOS_MEMORY_DIR"):
        return os.environ["JETOS_MEMORY_DIR"]
    base = os.environ.get("JETOS_CONFIG_DIR") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "jetos")
    return os.path.join(base, "memory")


def evals_path() -> str:
    """The user's own recall cases: real past prompts, so they live with the data, never in this repo (ISA D13)."""
    return os.path.join(memory_dir(), "evals", "recall.jsonl")


def stem(word: str) -> str:
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def tokens(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 1]


@dataclass
class Note:
    path: str
    title: str
    body: str
    terms: Counter
    length: int


def parse(path: str) -> Note:
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    title = ""
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            front, text = text[4:end], text[end + 4:]
            m = re.search(r'^title:\s*"?(.*?)"?\s*$', front, re.M)
            title = m.group(1) if m else ""
    lines = text.strip().split("\n")
    if lines and lines[0].startswith("# "):
        title = title or lines[0][2:].strip()
        lines = lines[1:]
    title = title or os.path.splitext(os.path.basename(path))[0].replace("-", " ")
    body = "\n".join(lines).strip()
    terms = Counter(tokens(title) * TITLE_WEIGHT + tokens(body))
    return Note(path, title, body, terms, sum(terms.values()))


def load(root: str) -> list[Note]:
    notes = []
    if not os.path.isdir(root):
        return notes
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            if name.endswith(".md") and name.lower() not in SKIP_FILES:
                notes.append(parse(os.path.join(dirpath, name)))
    return notes


def search(notes: list[Note], query: str, k: int = RECALL_K):
    """[(score, note, matched query terms)], best first."""
    q = sorted(set(tokens(query)))
    if not q or not notes:
        return []
    avg = sum(n.length for n in notes) / len(notes) or 1
    df = {t: sum(1 for n in notes if t in n.terms) for t in q}
    scored = []
    for n in notes:
        score, matched = 0.0, []
        for t in q:
            tf = n.terms.get(t, 0)
            if not tf:
                continue
            idf = math.log(1 + (len(notes) - df[t] + 0.5) / (df[t] + 0.5))
            score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * n.length / avg))
            matched.append(t)
        if matched:
            scored.append((round(score, 2), n, matched))
    scored.sort(key=lambda s: (-s[0], s[1].path))
    return scored[:k]


def names_in(prompt: str, notes: list[Note]) -> list[Note]:
    """Notes whose whole title appears in the prompt, for titles of two or more words, e.g. a person's full name
    ("who is Rich Jones?"). A name is a precise signal even when its BM25 score is modest (People are notes, D12)."""
    words = set(tokens(prompt))
    found = []
    for n in notes:
        title = set(tokens(n.title))
        if len(title) >= 2 and title <= words:
            found.append(n)
    return found


def recall(notes: list[Note], prompt: str, k: int = RECALL_K, min_score: float | None = None,
           cosines: dict[str, float] | None = None):
    """Only the hits worth putting in front of Claude for this prompt, plus any note whose full multi-word title
    (a person's name) is in the prompt.

    cosines maps a note's path to its meaning score for this prompt, for the notes that have a vector
    (memory/jetos_embed.py). None means keywords alone: strong BM25 matches. With cosines, a note that has a
    vector is shown when it matches at least one word with BM25 >= MEANING_MIN_BM25 and its cosine is
    >= MEANING_MIN_COSINE, best cosine first; a note without one yet is judged by keywords alone, after them."""
    floor = RECALL_MIN_SCORE if min_score is None else min_score
    scored = search(notes, prompt, k=len(notes) or 1)
    if cosines is None:
        hits = [h for h in scored[:k] if h[0] >= floor and len(h[2]) >= RECALL_MIN_TERMS]
    else:
        meant = sorted((h for h in scored if h[1].path in cosines and h[0] >= MEANING_MIN_BM25 and h[2]
                        and cosines[h[1].path] >= MEANING_MIN_COSINE),
                       key=lambda h: (-cosines[h[1].path], h[1].path))
        worded = [h for h in scored if h[1].path not in cosines and h[0] >= floor and len(h[2]) >= RECALL_MIN_TERMS]
        hits = (meant + worded)[:k]
    have = {h[1].path for h in hits}
    by_path = {h[1].path: h for h in scored}
    for n in names_in(prompt, notes):
        if n.path not in have and len(hits) < k:
            hits.append(by_path.get(n.path, (0.0, n, sorted(set(tokens(n.title))))))
            have.add(n.path)
    return hits


def first_sentence(body: str, words: int = 20) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"[#*`>_]", "", body)).strip()
    sentence = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    out = sentence.split()
    return " ".join(out[:words]) + ("..." if len(out) > words else "")


def core_text(budget: int = CORE_BUDGET):
    """(text to load, words in core.md) or (None, 0) when there's no core. Over budget, whole lines are kept
    until the budget is reached, so the rules at the top always load."""
    path = os.path.join(memory_dir(), "core.md")
    if not os.path.isfile(path):
        return None, 0
    with open(path, encoding="utf-8") as f:
        text = f.read().strip()
    total = len(text.split())
    if total <= budget:
        return text, total
    kept, count = [], 0
    for line in text.split("\n"):
        n = len(line.split())
        if count + n > budget:
            break
        kept.append(line)
        count += n
    return "\n".join(kept), total


def run_eval(notes: list[Note], cases: list[dict], cosines: dict[str, dict[str, float]] | None = None) -> dict:
    """Positive cases must bring back an expected note in the top 3; negative cases must bring back nothing.
    cosines, {prompt: {note path: cosine}}, adds meaning to keywords (recall's cosines); None is keywords alone."""
    def got(c):
        meaning = None if cosines is None else cosines[c["prompt"]]
        return [os.path.splitext(os.path.basename(h[1].path))[0] for h in recall(notes, c["prompt"], cosines=meaning)]

    pos = [c for c in cases if c["expect"]]
    neg = [c for c in cases if not c["expect"]]
    misses, false_hits = [], []
    for c in pos:
        found = got(c)
        if not set(found) & set(c["expect"]):
            misses.append((c["prompt"], found))
    for c in neg:
        found = got(c)
        if found:
            false_hits.append((c["prompt"], found))
    return {"positives": len(pos), "hit": len(pos) - len(misses), "negatives": len(neg),
            "false": len(false_hits), "misses": misses, "false_hits": false_hits}


def print_eval(mode: str, r: dict) -> None:
    print(f"{mode}:")
    print(f"recall: {r['hit']} of {r['positives']} prompts brought back an expected note in the top {RECALL_K}")
    print(f"quiet:  {r['negatives'] - r['false']} of {r['negatives']} unrelated prompts got nothing")
    for prompt, got in r["misses"]:
        print(f"  missed: {prompt[:70]!r} got {got}")
    for prompt, got in r["false_hits"]:
        print(f"  noise:  {prompt[:70]!r} got {got}")


def main(argv) -> int:
    corpus = os.path.join(memory_dir(), "notes")
    args = list(argv)
    if "--corpus" in args:
        i = args.index("--corpus")
        corpus = os.path.expanduser(args[i + 1])
        del args[i:i + 2]
    cmd = args[0] if args else ""
    if cmd == "search" and len(args) > 1:
        for score, note, matched in search(load(corpus), " ".join(args[1:]), k=5):
            print(f"{score:6.2f}  {note.title}  ({note.path})  matched: {', '.join(matched)}")
        return 0
    if cmd == "embed":
        import jetos_embed  # the model is reached only from here, never from search or recall
        notes = load(corpus)
        try:
            added, have = jetos_embed.refresh(notes)
        except jetos_embed.Unavailable as e:
            print(f"the embedding model can't be reached ({e}). Start LM Studio's server: lms server start",
                  file=sys.stderr)
            return 1
        print(f"embedded {added} notes; {have} of {len(notes)} notes have a vector")
        return 0
    if cmd == "eval":
        cases_path = evals_path()
        if not os.path.isfile(cases_path):
            print(f"no eval cases at {cases_path}. Write one JSON object per line: "
                  '{"prompt": "...", "expect": ["note-file-stem", ...]}, with expect [] for a prompt that should '
                  "bring back nothing.", file=sys.stderr)
            return 1
        with open(cases_path, encoding="utf-8") as f:
            cases = [json.loads(line) for line in f if line.strip()]
        notes = load(corpus)
        keywords = run_eval(notes, cases)
        print_eval("keywords", keywords)
        import jetos_embed
        try:
            meaning = run_eval(notes, cases, jetos_embed.prompt_cosines(notes, [c["prompt"] for c in cases]))
        except jetos_embed.Unavailable as e:
            print(f"keywords+meaning: not run. The embedding model can't be reached ({e}), so these are keywords "
                  "only. Start LM Studio's server: lms server start")
            return 0
        print_eval("keywords+meaning", meaning)
        worse = meaning["hit"] < keywords["hit"] or meaning["false"] > keywords["false"]
        if worse:
            print("keywords+meaning does worse than keywords alone on hits or on quiet")
        return 1 if worse else 0
    if cmd == "core":
        text, total = core_text()
        if text is None:
            print(f"no core at {os.path.join(memory_dir(), 'core.md')}")
            return 1
        print(f"core.md: {total} words (budget {CORE_BUDGET})")
        return 0 if total <= CORE_BUDGET else 1
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2
