"""Blocks any tool call that would write a protected phone number (ISA ISC-16).

Runs on PreToolUse for every tool: file writes and edits, Bash, agent briefs, MCP drafts and messages.
The number is never stored in this repo. ~/.config/jetos/protected-numbers holds one salted SHA-256 per
line as `<salt_hex>:<sha256_hex>`. Add a number (input hidden, never on screen or in a transcript):

    python3 hooks/phone_guard.py --add
    python3 hooks/phone_guard.py --status

A salted hash keeps the number out of files and diffs; it doesn't stop someone who has the file from
brute-forcing it. With no protected-numbers file the guard allows everything, and --status says so.
"""
from __future__ import annotations

import getpass
import hashlib
import os
import re
import secrets
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jetos_hook import config_dir, deny, run, tool_text  # noqa: E402

# A run of 10 or 11 digits, allowing the separators people write: spaces, dots, dashes, parentheses, a plus.
CANDIDATE_RE = re.compile(r"(?<!\d)\+?\(?\d(?:[\s.\-()]{0,2}\d){9,10}(?!\d)")
REASON = ("Blocked: this would write a protected phone number (one listed in ~/.config/jetos/protected-numbers), "
          "which never goes anywhere. If a task seems to need a phone number, stop and ask the user.")


def protected_path() -> str:
    return os.path.join(config_dir(), "protected-numbers")


def normalize(text: str) -> str | None:
    digits = re.sub(r"\D", "", text)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else None


def load_protected(path: str | None = None) -> list[tuple[bytes, str]]:
    path = path or protected_path()
    if not os.path.exists(path):
        return []
    entries = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            salt_hex, _, digest = line.partition(":")
            if not re.fullmatch(r"[0-9a-f]{32}", salt_hex) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError(f"protected-numbers line {n} is malformed")
            entries.append((bytes.fromhex(salt_hex), digest))
    return entries


def digest(salt: bytes, digits: str) -> str:
    return hashlib.sha256(salt + digits.encode()).hexdigest()


def contains_protected(text: str, protected: list[tuple[bytes, str]]) -> bool:
    if not protected:
        return False
    for match in CANDIDATE_RE.finditer(text):
        digits = normalize(match.group())
        if digits and any(digest(salt, digits) == d for salt, d in protected):
            return True
    return False


REDACTED = "[number removed]"


def redact_protected(text: str, protected: list[tuple[bytes, str]]) -> tuple[str, int]:
    """text with every protected number replaced by REDACTED, and how many were replaced. `jetos migrate` runs
    each exported file through this, so the number can't come across even if an old file holds it (ISC-19)."""
    if not protected:
        return text, 0
    count = 0

    def swap(match):
        nonlocal count
        digits = normalize(match.group())
        if digits and any(digest(salt, digits) == d for salt, d in protected):
            count += 1
            return REDACTED
        return match.group()

    return CANDIDATE_RE.sub(swap, text), count


def check(event: dict):
    if contains_protected(tool_text(event), load_protected()):
        return deny(REASON)
    return None


def add_number() -> int:
    if not sys.stdin.isatty():
        print("Run this in a regular terminal window, not through Claude's ! prompt: "
              "it needs a real terminal to hide what you type. Nothing saved.", file=sys.stderr)
        return 2
    digits = normalize(getpass.getpass("Number to protect (input hidden): "))
    if not digits:
        print("That isn't a 10-digit US number; nothing saved.", file=sys.stderr)
        return 1
    path = protected_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    salt = secrets.token_bytes(16)
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{salt.hex()}:{digest(salt, digits)}\n")
    os.chmod(path, 0o600)
    print(f"Protected. {len(load_protected(path))} number(s) in {path}")
    return 0


def status() -> int:
    count = len(load_protected())
    print(f"{count} protected number(s) in {protected_path()}" if count
          else f"NOT PROTECTING: no numbers in {protected_path()}. Run: python3 hooks/phone_guard.py --add")
    return 0 if count else 1


if __name__ == "__main__":
    if "--add" in sys.argv:
        raise SystemExit(add_number())
    if "--status" in sys.argv:
        raise SystemExit(status())
    raise SystemExit(run(check, "PreToolUse"))
