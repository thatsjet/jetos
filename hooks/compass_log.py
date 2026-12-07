"""Log Compass shorthand typed as a whole prompt, so no model has to guess at it (ISA ISC-38, D11).

UserPromptSubmit. When every word of the prompt is shorthand, like `E4 M3`, `e4 m3 w` or a bare `W`, it appends a
row to $JETOS_COMPASS_DIR/state.jsonl and tells Claude what was logged and to acknowledge it in one line. The
letters and their ranges are compass/jetos_compass.py's defaults (E energy, M mood, S sleep, 1-5; W workout, a
flag) plus any in the compass folder's config.toml. Any other prompt, including shorthand with a value out of
range, gets nothing and goes through untouched.

It never blocks a prompt or raises: check() catches its own errors and adds nothing, because run() treats a
UserPromptSubmit failure as a block. The one exception to silence: shorthand under the default letters while
config.toml is broken gets a line saying it wasn't logged and why, so a bad config can't drop logs unnoticed.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "compass"))
from jetos_hook import context, log_event, run  # noqa: E402
import jetos_compass as jc  # noqa: E402

MAX_PROMPT = 60  # shorthand is a few tokens; anything longer is a sentence and skips the parse entirely
ACK = "Acknowledge in one line; don't analyze."


def log_shorthand(prompt: str):
    try:
        letters = jc.load_letters()
    except jc.ConfigError as e:
        try:
            jc.parse_shorthand(prompt, jc.DEFAULT_LETTERS)
        except jc.CompassError:
            return None
        return context(f"Compass did NOT log this shorthand: {e} Tell the user in one line.")
    try:
        found = jc.parse_shorthand(prompt, letters)
    except jc.CompassError:
        return None  # not shorthand: an ordinary prompt
    jc.record_state(prompt, found)
    return context(f"Compass logged: {jc.describe(found)}. {ACK}")


def check(event: dict):
    try:
        prompt = event.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT:
            return None
        return log_shorthand(prompt)
    except Exception as e:  # a lost log is never worth a blocked prompt
        log_event({"hook": "compass_log.py", "event": "UserPromptSubmit", "action": "error", "error": type(e).__name__})
        return None


if __name__ == "__main__":
    raise SystemExit(run(check, "UserPromptSubmit"))
