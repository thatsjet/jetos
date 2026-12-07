"""Ask xAI's Grok one question (ISA ISC-34 pick 3, D4): the Grok lane, used when the user names Grok.

    bin/jetos grok "QUESTION" [--model ID] [--max-tokens N] [--system TEXT]   (QUESTION "-" reads stdin)
    bin/jetos grok setup      how to put the xAI key in the Keychain (the user types it; it's never shown)

The key lives in the macOS Keychain under service KEYCHAIN_SERVICE, never in a file or this repo, and is never
printed. The answer goes to stdout; a failure says what went wrong on stderr and exits 1. Secret values never go
out: a question that holds one is refused before anything is sent. Standard library only.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.error
import urllib.request

KEYCHAIN_SERVICE = "jetos-xai"
URL = "https://api.x.ai/v1/chat/completions"
MODEL = "grok-4.7"
MAX_TOKENS = 2048
TIMEOUT = 120
SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_-]{20,}|xai-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}"
                       r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
SETUP = (f"Put your xAI API key in the Keychain (it asks for the key and never shows it):\n"
         f"  security add-generic-password -s {KEYCHAIN_SERVICE} -a xai -w\n"
         f"Then try: bin/jetos grok \"say hello in five words\"")


class GrokError(Exception):
    pass


def api_key(run=subprocess.run) -> str:
    try:
        p = run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"], capture_output=True, text=True,
                timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GrokError(f"can't read the Keychain ({type(e).__name__})") from None
    key = p.stdout.strip()
    if p.returncode != 0 or not key:
        raise GrokError("no xAI key in the Keychain. Run: bin/jetos grok setup")
    return key


def ask(question: str, model: str = MODEL, max_tokens: int = MAX_TOKENS, system: str | None = None,
        key_reader=api_key, opener=urllib.request.urlopen) -> str:
    if SECRET_RE.search(question) or (system and SECRET_RE.search(system)):
        raise GrokError("the question holds something that looks like a secret key, so nothing was sent")
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": question}]
    body = json.dumps({"model": model, "max_tokens": max_tokens, "messages": messages}).encode()
    req = urllib.request.Request(URL, data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {key_reader()}"})
    try:
        with opener(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise GrokError(f"xAI answered HTTP {e.code}" + (" (check the key: bin/jetos grok setup)"
                                                          if e.code in (401, 403) else "")) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise GrokError(f"couldn't reach xAI ({type(e).__name__})") from None
    except ValueError:
        raise GrokError("xAI's answer wasn't JSON") from None
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise GrokError("xAI's answer had no message in it") from None
    if not isinstance(text, str) or not text.strip():
        raise GrokError("xAI answered with an empty message")
    return text.strip()


def main(argv) -> int:
    args = list(argv)
    if args[:1] == ["setup"]:
        print(SETUP)
        return 0
    opts = {"model": MODEL, "max_tokens": MAX_TOKENS, "system": None}
    rest = []
    while args:
        a = args.pop(0)
        if a == "--model" and args:
            opts["model"] = args.pop(0)
        elif a == "--max-tokens" and args and args[0].isdigit():
            opts["max_tokens"] = int(args.pop(0))
        elif a == "--system" and args:
            opts["system"] = args.pop(0)
        else:
            rest.append(a)
    question = sys.stdin.read().strip() if rest == ["-"] else " ".join(rest).strip()
    if not question:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    try:
        print(ask(question, **opts))
    except GrokError as e:
        print(f"grok: {e}", file=sys.stderr)
        return 1
    return 0
