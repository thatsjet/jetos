"""The rules lint (ISA ISC-2): every rule in always-loaded prose names its enforcer, or says it is a judgment call.

A rule line ends with exactly one tag:

    (enforced: hooks/phone_guard.py)                      a file or folder in this repo
    (enforced: bin/jetos check secrets)                   a `jetos check` check, by name
    (enforced: hooks/vuln_pattern.py, githooks/pre-push)  several, comma-separated
    (judgment)                                            no check can decide it; keep these few

What counts as a rule line, so a rule can't hide from the lint:
  * every list item under a heading that names rules or a format (`## Hard rules`, `## Reply format`), and
  * every list item or paragraph anywhere else that says never, always, must, don't or do not.
A list item's indented continuation lines belong to it, so the tag goes at the end of the item's last line.
Text inside code fences and inline code is not prose and is ignored.

Standard library only. check/runner.py runs this as `bin/jetos check rules` over claude/CLAUDE.md, where any
problem fails the check, and over the user's memory core, where problems are only reported: core.md is personal, lives
outside this repo, and its text is the user's to approve.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

MAX_JUDGMENT = 5  # "keep (judgment) rules few": past this, build an enforcer instead of adding prose
TAG = re.compile(r"\((?:enforced:(?P<enforcers>[^()]*)|(?P<judgment>judgment))\)\s*$")
ANY_TAG = re.compile(r"\((?:enforced:[^()]*|judgment)\)")
RULE_HEADING = re.compile(r"\b(?:rules?|format)\b", re.I)
RULE_WORDS = re.compile(r"\b(?:never|always|must|don['’]t|do not)\b(?!-)", re.I)  # "always-loaded" is not a rule
LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
HEADING = re.compile(r"^#{1,6}\s")
FENCE = re.compile(r"^\s*(?:```|~~~)")
INLINE_CODE = re.compile(r"`[^`]*`")


@dataclass(frozen=True)
class Block:
    line: int       # 1-based line where the item or paragraph starts
    text: str       # its lines joined with single spaces
    is_item: bool   # a list item, as opposed to a paragraph
    in_rules: bool  # under a heading that names rules or a format


@dataclass
class Lint:
    rules: int = 0
    judgment: int = 0
    untagged: list = field(default_factory=list)  # "line N: text" for rule lines with no tag
    problems: list = field(default_factory=list)  # every problem, untagged lines included, each naming its fix


def blocks(text: str) -> list[Block]:
    """List items and paragraphs, with continuation lines folded in. Headings, blank lines and code fences
    end a block; fenced code is skipped entirely."""
    out: list[Block] = []
    current: list | None = None  # [start line, [lines], is_item, in_rules]
    in_rules = in_fence = False

    def close():
        nonlocal current
        if current is not None:
            out.append(Block(current[0], " ".join(s.strip() for s in current[1]), current[2], current[3]))
            current = None

    for number, raw in enumerate(text.split("\n"), 1):
        if FENCE.match(raw):
            close()
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if HEADING.match(raw):
            close()
            in_rules = bool(RULE_HEADING.search(raw))
            continue
        if not raw.strip():
            close()
            continue
        if LIST_ITEM.match(raw):
            close()
            current = [number, [LIST_ITEM.sub("", raw, count=1)], True, in_rules]
        elif current is None:
            current = [number, [raw], False, in_rules]
        else:
            current[1].append(raw)
    close()
    return out


def is_rule(block: Block) -> bool:
    prose = INLINE_CODE.sub(" ", ANY_TAG.sub(" ", block.text))
    return (block.is_item and block.in_rules) or bool(RULE_WORDS.search(prose))


def enforcer_problem(enforcer: str, root: str, checks) -> str | None:
    """Why one enforcer named in a tag doesn't hold up, or None when it does."""
    words = enforcer.split()
    if not words:
        return "an empty enforcer in its tag"
    if words[0] == "bin/jetos":
        if not os.path.isfile(os.path.join(root, "bin", "jetos")):
            return "bin/jetos, which doesn't exist"
        if len(words) > 1 and words[1] == "check":
            if len(words) != 3 or words[2] not in checks:
                return f"`{enforcer}`, but the checks are: {', '.join(checks)}"
        return None
    path = words[0]
    if os.path.isabs(path) or path.startswith("~") or ".." in path.split("/"):
        return f"{path}, which isn't a path inside this repo"
    if not os.path.exists(os.path.join(root, path)):
        return f"{path}, which doesn't exist"
    return None


def lint(text: str, root: str, checks) -> Lint:
    """Every rule line in text, checked against the repo at root. checks: the names `jetos check` accepts."""
    result = Lint()
    for block in blocks(text):
        if not is_rule(block):
            continue
        result.rules += 1
        where = f"line {block.line}"
        quoted = block.text if len(block.text) <= 110 else block.text[:107] + "..."
        tag = TAG.search(block.text)
        if tag is None:
            result.untagged.append(f"{where}: {quoted}")
            result.problems.append(f"{where} is a rule with no enforcer: {quoted!r}. End it with "
                                   "(enforced: <repo path or bin/jetos check NAME>) or (judgment).")
            continue
        if tag.group("judgment"):
            result.judgment += 1
            continue
        for enforcer in tag.group("enforcers").split(","):
            why = enforcer_problem(enforcer.strip(), root, checks)
            if why:
                result.problems.append(f"{where} names {why}. Point its tag at what really enforces it.")
    return result
