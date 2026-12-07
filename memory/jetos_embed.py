"""Meaning for memory recall: prompt and note vectors from a local embedding model (ISA ISC-29, D9).

The model is nomic-embed-text v1.5, served by LM Studio on this machine (OpenAI-compatible POST /v1/embeddings).
It wants a task prefix: "search_query: " before a prompt, "search_document: " before a note. The server's
address is the constant below, on loopback, and is never read from the environment: a prompt must never leave
the machine. Requests go through http.client, so no proxy setting or redirect can send one elsewhere.

embed() returns unit vectors or raises Unavailable: refused, timed out, an HTTP error, JSON that isn't an answer,
the wrong number of vectors or numbers, NaN. Never part of an answer. Every caller then uses keywords alone.

Note vectors are cached in the JetOS state dir, $JETOS_STATE_DIR/memory-vectors.json:
    {"model": MODEL, "dims": 768, "vectors": {sha256(MODEL + "\\n" + text): base64 of 768 little-endian float32s}}
Each key hashes the exact text embedded, so an edited note never uses its old vector (ISC-13). Another model's
file, or one that can't be read, is an empty cache. A write replaces the file atomically and keeps only the
current notes' keys.

    cosines(notes, prompt)          hooks/memory_recall.py: {note path: cosine}, or None when the model is away
    refresh(notes)                  bin/jetos memory embed: a vector for every note that lacks one
    prompt_cosines(notes, prompts)  bin/jetos memory eval
Standard library only.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import math
import operator
import os
import struct
import tempfile
import time
import urllib.parse

HOST, PORT = "127.0.0.1", 1234
URL = f"http://{HOST}:{PORT}/v1/embeddings"
MODELS_URL = f"http://{HOST}:{PORT}/v1/models"
MODEL = "text-embedding-nomic-embed-text-v1.5"
DIMS = 768
QUERY, DOCUMENT = "search_query: ", "search_document: "
MAX_CHARS = 4000
BATCH = 16
# A warm prompt embeds in about 5 ms. Loading the model cold takes about 5 s, so that prompt gets keywords alone.
PROMPT_TIMEOUT = 0.8
BUDGET = 1.5  # the hook's whole time with the model, backfill included; Claude Code gives the hook 5 s
WAIT = 60.0   # per request for `memory embed` and `memory eval`, which wait out a cold load
CACHE_FILE = "memory-vectors.json"


class Unavailable(Exception):
    """The model couldn't give a whole, valid answer."""


def embed(texts: list[str], timeout: float) -> list[list[float]]:
    """A unit vector for each text, in order, from one request. Raises Unavailable on any failure."""
    if not texts:
        return []
    where = urllib.parse.urlsplit(URL)
    conn = http.client.HTTPConnection(where.hostname, where.port, timeout=timeout)
    try:
        conn.request("POST", where.path, json.dumps({"model": MODEL, "input": texts}),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        status, raw = response.status, response.read()
    except (OSError, http.client.HTTPException) as e:
        raise Unavailable(f"{URL}: {type(e).__name__}: {e}") from e
    finally:
        conn.close()
    if status != 200:
        raise Unavailable(f"{URL} answered HTTP {status}")
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise Unavailable(f"{URL} answered something that isn't JSON") from e
    return [unit(v) for v in answer_vectors(data, len(texts))]


def answer_vectors(data, count: int) -> list[list]:
    """The embeddings in an OpenAI-style answer, in input order, checked: count of them, DIMS finite numbers each."""
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) != count or not all(isinstance(i, dict) for i in items):
        raise Unavailable(f"expected {count} embeddings")
    if all("index" in i for i in items):
        if sorted(i["index"] if type(i["index"]) is int else -1 for i in items) != list(range(count)):
            raise Unavailable("the embeddings' indexes don't match the inputs")
        items = sorted(items, key=lambda i: i["index"])
    vectors = [i.get("embedding") for i in items]
    try:
        numbers = all(isinstance(v, list) and len(v) == DIMS and
                      all(type(x) in (int, float) and math.isfinite(x) for x in v) for v in vectors)
    except OverflowError:  # an integer too big for a float
        numbers = False
    if not numbers:
        raise Unavailable(f"an embedding isn't {DIMS} finite numbers")
    return vectors


def unit(v: list) -> list[float]:
    norm = math.sqrt(sum(x * x for x in v))
    if not norm or not math.isfinite(norm):
        raise Unavailable("an embedding has no usable length")
    return [x / norm for x in v]


def dot(a, b) -> float:
    return sum(map(operator.mul, a, b))


def key(text: str) -> str:
    return hashlib.sha256(f"{MODEL}\n{text}".encode("utf-8")).hexdigest()


def query_vector(prompt: str, timeout: float) -> list[float]:
    return embed([f"{QUERY}{prompt}"[:MAX_CHARS]], timeout)[0]


def note_keys(notes) -> tuple[dict[str, str], dict[str, str]]:
    """({note path: cache key}, {cache key: the text embedded for it})."""
    texts = {n.path: f"{DOCUMENT}{n.title}\n{n.body}"[:MAX_CHARS] for n in notes}
    keys = {path: key(text) for path, text in texts.items()}
    return keys, {keys[path]: text for path, text in texts.items()}


# ---- the cache ----------------------------------------------------------------------------------------

def cache_path() -> str:
    """In the JetOS state dir, by hooks/jetos_hook.py's rule: $JETOS_STATE_DIR, else $XDG_STATE_HOME/jetos."""
    state = os.environ.get("JETOS_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "jetos")
    return os.path.join(state, CACHE_FILE)


def parse_cache(text: str | None) -> dict[str, tuple]:
    """{key: unit vector} from a cache file's text. {} for no file, another model, or anything malformed."""
    try:
        data = json.loads(text)
        if data.get("model") != MODEL or data.get("dims") != DIMS or not isinstance(data.get("vectors"), dict):
            return {}
        vectors = {k: struct.unpack(f"<{DIMS}f", base64.b64decode(v, validate=True))
                   for k, v in data["vectors"].items()}
    except (TypeError, ValueError, AttributeError, struct.error):
        return {}
    return vectors if all(math.isfinite(x) for v in vectors.values() for x in v) else {}


def load_cache(path: str) -> dict[str, tuple]:
    try:
        with open(path, encoding="utf-8") as f:
            return parse_cache(f.read())
    except (OSError, ValueError):
        return {}


def save_cache(path: str, vectors: dict) -> None:
    """Write vectors as the whole cache: to a temp file of this writer's own, then renamed into place, so a reader
    or a second writer only ever sees a whole file."""
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    doc = {"model": MODEL, "dims": DIMS,
           "vectors": {k: base64.b64encode(struct.pack(f"<{DIMS}f", *v)).decode("ascii")
                       for k, v in sorted(vectors.items())}}
    fd, temp = tempfile.mkstemp(dir=folder, prefix=f".{CACHE_FILE}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, separators=(",", ":"))
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def fill(cache: dict, wanted: dict[str, str], deadline: float | None = None) -> int:
    """Embed the wanted texts ({key: text}) the cache lacks, BATCH at a time, into cache, and return how many were
    added. deadline is a time.monotonic() value: no batch starts after it, and none may run past it. Raises
    Unavailable when the model fails; the batches before the failure stay in cache."""
    todo = [k for k in wanted if k not in cache]
    added = 0
    for i in range(0, len(todo), BATCH):
        left = WAIT if deadline is None else deadline - time.monotonic()
        if left <= 0:
            break
        batch = todo[i:i + BATCH]
        cache.update(zip(batch, map(as_stored, embed([wanted[k] for k in batch], left))))
        added += len(batch)
    return added


def as_stored(v) -> tuple:
    """v at the cache's float32 precision, so a cosine is the same whether its vector was just made or read back."""
    return struct.unpack(f"<{DIMS}f", struct.pack(f"<{DIMS}f", *v))


# ---- callers ------------------------------------------------------------------------------------------

def cosines(notes, prompt: str) -> dict[str, float] | None:
    """{note path: cosine with the prompt} for the notes that have a vector, or None when the model can't embed
    the prompt within PROMPT_TIMEOUT. Notes without a vector are embedded while BUDGET lasts, and saved."""
    deadline = time.monotonic() + BUDGET
    try:
        query = query_vector(prompt, PROMPT_TIMEOUT)
    except Unavailable:
        return None
    keys, wanted = note_keys(notes)
    path = cache_path()
    cache = load_cache(path)
    stored = len(cache)
    try:
        fill(cache, wanted, deadline)
    except Unavailable:
        pass
    if len(cache) > stored:
        try:
            save_cache(path, {k: cache[k] for k in wanted if k in cache})
        except OSError:
            pass  # an unwritable state dir costs a re-embed next time, never this prompt's meaning
    return {p: dot(query, cache[k]) for p, k in keys.items() if k in cache}


def refresh(notes) -> tuple[int, int]:
    """(vectors added, notes that have one now), embedding every note that lacks one and waiting out a cold load.
    Saves whenever the cache changed, the vectors made before a failure included. Raises Unavailable."""
    keys, wanted = note_keys(notes)
    path = cache_path()
    cache = load_cache(path)
    stored = set(cache)
    try:
        added = fill(cache, wanted)
    finally:
        kept = {k: cache[k] for k in wanted if k in cache}
        if set(kept) != stored:
            save_cache(path, kept)
    return added, sum(k in cache for k in keys.values())


def prompt_cosines(notes, prompts) -> dict[str, dict[str, float]]:
    """{prompt: {note path: cosine}} for every prompt and note, each prompt embedded alone as the hook does it.
    Reads the cache and never writes it. Raises Unavailable."""
    keys, wanted = note_keys(notes)
    cache = load_cache(cache_path())
    fill(cache, wanted)
    out = {}
    for prompt in dict.fromkeys(prompts):
        query = query_vector(prompt, WAIT)
        out[prompt] = {p: dot(query, cache[k]) for p, k in keys.items()}
    return out
