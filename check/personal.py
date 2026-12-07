"""`jetos check personal`: the repo holds no personal data, so it could be shared (ISA ISC-41, D13).

Every tracked file is scanned, except vendor/ (upstream code under its own licenses) and files that aren't UTF-8
text. Two kinds of pattern:
  * built in, for anyone: a home folder path (/Users/NAME/ or /home/NAME/) and an email address outside the
    example.com, example.org and example.net domains;
  * the user's own, one regular expression per line in ~/.config/jetos/personal-terms ($JETOS_CONFIG_DIR; lines
    starting with # are comments; matched case-sensitively unless the pattern says otherwise, e.g. (?i)). The list
    names the user, their family, company, hosts and accounts, so it lives with their data, never in this repo.
A hit names the file, the line and the pattern's line number in the list, never the text it matched. With no list,
only the built-in patterns run, and the summary says so. Standard library only.
"""
from __future__ import annotations

import os
import re
import subprocess

class RealEmail:
    """Matches an email address unless its domain is reserved for examples and tests (RFC 2606, RFC 6761):
    example.com, example.org, example.net and their subdomains, and anything under .invalid, .test, .example or
    .localhost."""
    ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
    RESERVED = re.compile(r"(?:^|\.)(?:example\.(?:com|org|net)|[A-Za-z0-9-]+\.(?:invalid|test|example|localhost))$"
                          r"|^(?:invalid|test|example|localhost)$", re.I)

    def search(self, line: str):
        return any(not self.RESERVED.search(m.group(1)) for m in self.ADDRESS.finditer(line))


BUILT_IN = (
    ("a home folder path", re.compile(r"/(?:Users|home)/[a-z][a-z0-9_-]*/")),
    ("an email address", RealEmail()),
)
SKIP_PREFIXES = ("vendor/",)
MAX_SHOWN = 12


def terms_path() -> str:
    base = os.environ.get("JETOS_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".config", "jetos")
    return os.path.join(base, "personal-terms")


def load_terms(path: str):
    """[(label, compiled pattern)] from the user's list; [] when there's none. Raises ValueError naming the line
    of a pattern that doesn't compile, so a typo can't quietly switch the check off."""
    if not os.path.isfile(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                out.append((f"personal-terms line {n}", re.compile(line)))
            except re.error as e:
                raise ValueError(f"personal-terms line {n} isn't a valid regular expression ({e})") from None
    return out


def tracked_files(root: str) -> list[str]:
    p = subprocess.run(["git", "-C", root, "ls-files", "-z"], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {p.stderr.strip()}")
    return [f for f in p.stdout.split("\0") if f and not f.startswith(SKIP_PREFIXES)]


def scan(root: str, files, patterns) -> list[tuple[str, int, str]]:
    """(file, line number, pattern label) for every hit."""
    hits = []
    for rel in files:
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as f:
                lines = f.read().splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(lines, 1):
            for label, rx in patterns:
                if rx.search(line):
                    hits.append((rel, n, label))
    return hits


def run(root: str, path: str | None = None):
    """(ok, summary, details) for the runner."""
    path = path or terms_path()
    try:
        own = load_terms(path)
    except ValueError as e:
        return False, str(e), ["fix that line in ~/.config/jetos/personal-terms"]
    files = tracked_files(root)
    hits = scan(root, files, list(BUILT_IN) + own)
    which = f"{len(own)} of your terms and {len(BUILT_IN)} built-in patterns" if own else \
        f"{len(BUILT_IN)} built-in patterns only (no ~/.config/jetos/personal-terms on this machine)"
    if not hits:
        return True, f"{len(files)} tracked files hold no personal data ({which})", []
    by_file: dict[str, list] = {}
    for rel, n, label in hits:
        by_file.setdefault(rel, []).append((n, label))
    details = []
    for rel, found in sorted(by_file.items())[:MAX_SHOWN]:
        shown = ", ".join(f"line {n} ({label})" for n, label in found[:4])
        more = f" and {len(found) - 4} more" if len(found) > 4 else ""
        details.append(f"{rel}: {shown}{more}")
    if len(by_file) > MAX_SHOWN:
        details.append(f"... and {len(by_file) - MAX_SHOWN} more files")
    details.append("personal data belongs in ~/.config/jetos, never in this repo (ISA D13)")
    return False, f"{len(hits)} hits in {len(by_file)} files ({which})", details
