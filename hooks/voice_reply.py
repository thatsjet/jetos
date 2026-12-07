"""Speak each finished reply's 🗣️ line through JetOS voice (ISA ISC-30). Stop hook; never blocks.

It finds the reply's last 🗣️ line and hands its text to voice/jetos_voice.py in a detached process, so the
session never waits on ElevenLabs or the speakers. Voice off (`bin/jetos voice off`), no 🗣️ line, or a
headless run (`claude -p`) means silence. Failures are logged and raise a macOS notification there.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "voice"))
from jetos_hook import run  # noqa: E402
import jetos_voice  # noqa: E402

HEADLESS_ENTRYPOINTS = ("sdk-cli", "sdk-ts", "sdk-py")


def check(event: dict):
    if os.environ.get("JETOS_HEADLESS") or os.environ.get("CLAUDE_CODE_ENTRYPOINT") in HEADLESS_ENTRYPOINTS:
        return None
    reply = event.get("last_assistant_message")
    text = jetos_voice.closer_text(reply) if isinstance(reply, str) else None
    if text and jetos_voice.load_settings()[0]["enabled"]:
        jetos_voice.speak_in_background(text)
    return None


if __name__ == "__main__":
    raise SystemExit(run(check, "Stop"))
