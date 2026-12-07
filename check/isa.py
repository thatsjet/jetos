"""Validate an Ideal State Articulation, ISA.md, in JetOS or any repo (ISA ISC-6, ISC-42).

    bin/jetos isa check [PATH] [--baseline REV]   PATH is an ISA.md or a folder holding one (default: here)
    bin/jetos isa new [FOLDER] --title TITLE      write a starter ISA.md there; refuses to overwrite one

An articulation describes the world after the work succeeds, in terms that can fail. A goal that can't fail
can't finish. So:
  * It has an `## Ideal State` section with something in it.
  * It names at least one thing it must not become, as a list item under `## Must not become` (or
    `## Anti-vision`). An articulation with no refused failure mode isn't finished being written.
  * Nothing is left of `bin/jetos isa new`'s template placeholders.
Rules, each failure message names the fix:
  * The frontmatter declares `format: jetos-isa-0`.
  * Every criterion names its check (`**Check:**` followed by text). A criterion may run onto indented
    lines below it; a line that isn't indented ends it.
  * IDs are unique. Every ID from 1 to the highest is either a live criterion or listed on the
    `Retired IDs:` line, never both. A new criterion therefore always takes the next number.
  * A checked criterion (`- [x]`) opens with a dated verification note: `*(verified YYYY-MM-DD ...`.
  * Every decision a criterion cites (`**D7**`) exists in the decisions list (`- **D7 · ...`).
  * Against a baseline (the last pushed ISA): an ID that existed can't vanish (retire it instead),
    and a retired ID can't come back. Together these make "IDs are never reused" a check.
"""
import datetime as dt
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field

IDEAL = re.compile(r"^##\s+Ideal State\s*$", re.I)
REFUSED = re.compile(r"^##\s+(Must not become|Anti-vision)\s*$", re.I)
PLACEHOLDERS = ("(What is broken today", "(What it is like when", "(One to three sentences",
                "(A failure mode this refuses", "(A claim about the world", "(How a stranger would test")
TEMPLATE = """---
project: {slug}
status: draft
updated: {date}
format: jetos-isa-0
---

# {title}: Ideal State Articulation

## Ideal State

- **Friction:** (What is broken today, specifically. Not "it should be better": what happens, how often.)
- **Felt end-state:** (What it is like when this is right. What would delight you?)
- **Verifiable done:** (One to three sentences a stranger could judge a year from now, yes or no.)

## Must not become

- (A failure mode this refuses: what it must never turn into. At least one.)

## Criteria

Every criterion is a claim that can fail, and names its **Check**. IDs never change and are never reused.

Retired IDs: none.

- [ ] **ISC-1** (A claim about the world once this works.) **Check:** (How a stranger would test it.)

## Decisions

## Changelog
- **{date}** · Created.
"""
CRITERION = re.compile(r"^- \[( |x)\] \*\*ISC-(\d+)\*\*(.*)$")
LOOSE_CRITERION = re.compile(r"^\s*- \[[^\]]*\]\s*\*\*ISC-")
DECISION_DEF = re.compile(r"^- \*\*D(\d+) ·")
RETIRED = re.compile(r"^Retired IDs:\s*(.*)$")
VERIFIED = re.compile(r"^\s*\*\(verified \d{4}-\d{2}-\d{2}\b")
FORMAT = re.compile(r"^format:\s*jetos-isa-0\b")


@dataclass
class Parsed:
    live: dict = field(default_factory=dict)       # id -> (checked, body, line number)
    duplicates: list = field(default_factory=list)  # (id, line number)
    retired: set = field(default_factory=set)
    retired_line: bool = False
    decisions: set = field(default_factory=set)
    has_format: bool = False
    malformed: list = field(default_factory=list)   # line numbers that look like criteria but don't parse
    ideal_lines: int = 0      # non-blank lines under ## Ideal State
    refused_items: int = 0    # list items under ## Must not become
    placeholders: list = field(default_factory=list)  # line numbers still holding template placeholder text


def parse(text: str) -> Parsed:
    p = Parsed()
    lines = text.splitlines()
    in_frontmatter = bool(lines) and lines[0].strip() == "---"
    current = None  # the criterion that indented lines below it belong to
    section = None  # "ideal", "refused" or None, by the last ## heading
    for n, line in enumerate(lines, 1):
        if not in_frontmatter and line.startswith("## "):
            section = "ideal" if IDEAL.match(line) else "refused" if REFUSED.match(line) else None
        elif not in_frontmatter and line.strip() and not line.startswith("#"):
            if section == "ideal":
                p.ideal_lines += 1
            elif section == "refused" and re.match(r"^\s*[-*]\s+\S", line):
                p.refused_items += 1
        if any(ph in line for ph in PLACEHOLDERS):
            p.placeholders.append(n)
        if in_frontmatter and n > 1 and line.strip() == "---":
            in_frontmatter = False
        elif in_frontmatter and FORMAT.match(line):
            p.has_format = True
        if current is not None and (line.startswith((" ", "\t")) or not line.strip()):
            if line.strip():
                checked, body, start = p.live[current]
                p.live[current] = (checked, body + "\n" + line.strip(), start)
            continue
        current = None
        m = CRITERION.match(line)
        if m:
            checked, num, body = m.group(1) == "x", int(m.group(2)), m.group(3)
            if num in p.live:
                p.duplicates.append((num, n))
            else:
                p.live[num] = (checked, body, n)
                current = num
            continue
        if LOOSE_CRITERION.match(line):
            p.malformed.append(n)
        m = DECISION_DEF.match(line)
        if m:
            p.decisions.add(int(m.group(1)))
        m = RETIRED.match(line)
        if m:
            p.retired_line = True
            value = m.group(1).strip().rstrip(".")
            if value.lower() != "none":
                for item in value.split(","):
                    item = item.strip()
                    mm = re.fullmatch(r"ISC-(\d+)", item)
                    if not mm:
                        p.malformed.append(n)
                        continue
                    p.retired.add(int(mm.group(1)))
    return p


def cited_decisions(body: str) -> set:
    # Matches **D3**, and **D1, D2** (a list inside one bold span).
    found = set()
    for span in re.findall(r"\*\*(D\d+(?:,\s*D\d+)*)\*\*", body):
        found.update(int(x) for x in re.findall(r"D(\d+)", span))
    return found


def lint(text: str, baseline: str | None = None) -> list[str]:
    """Problems with this ISA, as messages that name the fix. Empty means valid."""
    p = parse(text)
    problems = []
    if not p.has_format:
        problems.append("frontmatter has no `format: jetos-isa-0` line. Add it.")
    if not p.retired_line:
        problems.append("no `Retired IDs:` line. Add `Retired IDs: none.` under ## Criteria.")
    if not p.ideal_lines:
        problems.append("no `## Ideal State` section with anything in it. Describe the world after this works: "
                        "the friction today, what right feels like, and what a stranger could judge as done.")
    if not p.refused_items:
        problems.append("nothing named under `## Must not become`. List at least one failure mode this refuses; "
                        "without one, the ideal state can quietly turn into whatever you happen to get.")
    for n in p.placeholders:
        problems.append(f"line {n}: still holds the starter template's placeholder text. Replace it with the "
                        "real thing, or delete the line.")
    for n in p.malformed:
        problems.append(f"line {n}: looks like a criterion or retired list but doesn't parse. "
                        "Use `- [ ] **ISC-N** text. **Check:** how.` or `Retired IDs: ISC-4, ISC-9`.")
    for num, n in p.duplicates:
        problems.append(f"line {n}: ISC-{num} is used twice. Give the newer one the next free number.")
    for num, (checked, body, n) in sorted(p.live.items()):
        if not re.search(r"\*\*Check:\*\*[ \t]*\S", body):
            problems.append(f"line {n}: ISC-{num} has no check. End it with `**Check:** <how it is checked>`.")
        if checked and not VERIFIED.match(body):
            problems.append(f"line {n}: ISC-{num} is checked off without evidence. "
                            "Start it with `*(verified YYYY-MM-DD: what proved it)*`, or uncheck it.")
        for d in sorted(cited_decisions(body) - p.decisions):
            problems.append(f"line {n}: ISC-{num} cites D{d}, which isn't in the decisions list. "
                            "Add the decision or fix the reference.")
    both = set(p.live) & p.retired
    for num in sorted(both):
        problems.append(f"ISC-{num} is both live and retired. A retired ID can't be reused: give the "
                        "criterion the next free number.")
    known = set(p.live) | p.retired
    if known:
        for num in range(1, max(known) + 1):
            if num not in known:
                problems.append(f"ISC-{num} is missing. If it was removed, add it to `Retired IDs:`; "
                                "never reuse its number.")
    if baseline is not None:
        b = parse(baseline)
        for num in sorted((set(b.live) | b.retired) - known):
            problems.append(f"ISC-{num} existed in the last pushed ISA and is gone. Put it back, or list it "
                            "on `Retired IDs:`.")
        for num in sorted(b.retired & set(p.live)):
            problems.append(f"ISC-{num} was retired in the last pushed ISA and is live again. IDs are never "
                            "reused: give this criterion the next free number.")
    return problems


def summary(text: str) -> str:
    p = parse(text)
    done = sum(1 for checked, _, _ in p.live.values() if checked)
    retired = f", {len(p.retired)} retired" if p.retired else ""
    return f"{len(p.live)} criteria ({done} verified){retired}"


# ---- bin/jetos isa: the validator and starter for any repo -----------------------------------------------

GIT_LOCATORS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY")


def git(cwd: str, *args: str):
    env = {k: v for k, v in os.environ.items() if k not in GIT_LOCATORS}
    return subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, env=env)


def baseline_for(path: str, rev: str | None = None):
    """(the committed ISA to compare against or None, a note saying which). Default: the upstream branch when
    there is one, else the last commit, so an ID can't vanish or come back once it was committed."""
    folder = os.path.dirname(os.path.abspath(path))
    top = git(folder, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        return None, "not in a git repo, so nothing to compare against"
    root = top.stdout.strip()
    rel = os.path.relpath(os.path.realpath(path), os.path.realpath(root))
    label = rev
    if rev is None:
        up = git(root, "rev-parse", "--verify", "-q", "@{u}")
        rev, label = (up.stdout.strip(), "the upstream branch") if up.returncode == 0 else ("HEAD", "the last commit")
    shown = git(root, "show", f"{rev}:{rel}")
    if shown.returncode != 0:
        return None, f"{rel} isn't in {label} yet, so nothing to compare against"
    return shown.stdout, f"compared with {label}"


def isa_path(arg: str | None) -> str:
    path = os.path.abspath(os.path.expanduser(arg or "."))
    return os.path.join(path, "ISA.md") if os.path.isdir(path) else path


def main(argv) -> int:
    args = list(argv)
    cmd = args.pop(0) if args else ""
    if cmd == "check":
        rev = None
        if "--baseline" in args:
            i = args.index("--baseline")
            if i + 1 >= len(args):
                print("--baseline takes a git revision", file=sys.stderr)
                return 2
            rev = args[i + 1]
            del args[i:i + 2]
        path = isa_path(args[0] if args else None)
        if not os.path.isfile(path):
            print(f"no ISA at {path}. Start one: bin/jetos isa new {os.path.dirname(path)} --title \"...\"",
                  file=sys.stderr)
            return 1
        with open(path, encoding="utf-8") as f:
            text = f.read()
        base, note = baseline_for(path, rev)
        problems = lint(text, base)
        print(f"{'ok  ' if not problems else 'FAIL'}  {path}: {summary(text)}, {note}")
        for p in problems:
            print(f"      {p}")
        return 0 if not problems else 1
    if cmd == "new":
        title = None
        if "--title" in args:
            i = args.index("--title")
            if i + 1 >= len(args):
                print("--title takes the thing this ISA is about", file=sys.stderr)
                return 2
            title = args[i + 1]
            del args[i:i + 2]
        folder = os.path.abspath(os.path.expanduser(args[0] if args else "."))
        if not os.path.isdir(folder):
            print(f"{folder} isn't a folder", file=sys.stderr)
            return 1
        path = os.path.join(folder, "ISA.md")
        if os.path.exists(path):
            print(f"{path} already exists; JetOS won't overwrite it. Edit it, then: bin/jetos isa check {folder}",
                  file=sys.stderr)
            return 1
        name = os.path.basename(folder.rstrip(os.sep)) or "project"
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"
        with open(path, "x", encoding="utf-8") as f:
            f.write(TEMPLATE.format(slug=slug, title=title or name, date=dt.date.today().isoformat()))
        print(f"wrote {path}. Fill in the placeholders (the check fails until you do), then: "
              f"bin/jetos isa check {folder}")
        return 0
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2
