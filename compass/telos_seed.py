"""`bin/jetos compass seed --from-telos PATH [--out FILE]`: a DRAFT compass.md from a LifeOS TELOS.md (ISA ISC-36).

Compass starts from what TELOS already holds, then the user trims it one item at a time (`bin/jetos compass trim`).
So the seed is a draft, not a judgment: it copies, dedupes and marks every item pending, and decides nothing.

    Mission  the `## Mission` section, as written
    Beliefs  top-level bullets under `## Beliefs`, `### Core Beliefs` and `## Faith`, deduped by text
    Goals    `- **G0:** text` and `- **Ongoing:** text` lines under `## Goals`. TELOS lists each goal twice (a
             summary and a detailed `### Active` list), so the first line for an id wins and later ones are dropped.
             Ongoing items become O1, O2, ... in order, deduped by text. Cadence 14d, status active.
    Areas    one per file name in the TELOS folder's CURRENT_STATE/*.md or IDEAL_STATE/*.md. The current state is
             the first sentence of its CURRENT_STATE file, or blank for the user to fill in. Cadence 30d.

It writes $JETOS_COMPASS_DIR/compass.md, or FILE with --out, and never overwrites an existing file: a compass the user has
trimmed is not something a re-seed should be able to erase. The draft must parse as a valid compass before it's
written. Only the TELOS file given and its two sibling folders are read.
"""
from __future__ import annotations

import os
import re

import jetos_compass as jc

HEADING = re.compile(r"(#{1,6})\s+(.*?)\s*#*\s*$")
BULLET = re.compile(r"[-*+]\s+(.*)")
GOAL = re.compile(r"\s*[-*+]\s+\*\*(G\d+|Ongoing)(?::\*\*|\*\*:)\s*(.*)", re.I)
RULE = re.compile(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*")
SENTENCE = re.compile(r"(.+?[.!?])(?=\s|$)")
SKIP_FILES = {"readme", "index"}
BELIEF_SECTIONS = ((2, "beliefs"), (3, "core beliefs"), (2, "faith"))


def section(lines: list, level: int, title: str):
    """Body lines of the first heading at this level with this title (case-insensitive), up to the next heading
    at its level or above. None when there's no such heading."""
    for i, line in enumerate(lines):
        m = HEADING.fullmatch(line)
        # A heading may carry a note in parentheses: the real TELOS has "## GOALS (measurable milestones ...)".
        name = re.sub(r"\s*\([^)]*\)\s*$", "", m.group(2)) if m else ""
        if m and len(m.group(1)) == level and name.strip(" :*").casefold() == title:
            body = []
            for rest in lines[i + 1:]:
                h = HEADING.fullmatch(rest)
                if h and len(h.group(1)) <= level:
                    break
                body.append(rest)
            return body
    return None


def one_line(text: str) -> str:
    return " ".join(text.split())


def bullets(body: list) -> list:
    """Top-level bullets, with indented continuation lines joined on. Nested bullets are left out: they're
    detail under a belief, not beliefs of their own."""
    found: list = []
    joining = False  # whether an indented plain line continues the last top-level bullet
    for line in body:
        stripped, indented = line.strip(), line[:1] in (" ", "\t")
        m = BULLET.fullmatch(stripped)
        if m and not indented:
            found.append(m.group(1))
            joining = True
        elif joining and indented and stripped and not m:
            found[-1] += " " + stripped
        else:  # a blank line, a nested bullet, a heading or a paragraph ends the bullet
            joining = False
    return [text for text in (one_line(b) for b in found) if text]


def mission(lines: list) -> str:
    body = section(lines, 2, "mission") or []
    kept = [ln.rstrip() for ln in body if not RULE.fullmatch(ln) and not ln.strip().startswith("<!--")]
    return "\n".join(kept).strip()


def beliefs(lines: list) -> list:
    seen, out = set(), []
    for level, title in BELIEF_SECTIONS:
        for text in bullets(section(lines, level, title) or []):
            text = jc.PENDING.sub("", text)
            if text.casefold() not in seen:
                seen.add(text.casefold())
                out.append(text)
    return out


def goals(lines: list, warnings: list) -> list:
    """[(id, text)] in file order, first line per id, Ongoing numbered O1, O2, ..."""
    body = section(lines, 2, "goals")
    if body is None:
        warnings.append("TELOS has no ## Goals section, so the draft has no goals.")
        return []
    out, ids, ongoing = [], set(), set()
    for line in body:
        m = GOAL.fullmatch(line.rstrip())
        if not m:
            continue
        label, text = m.group(1), jc.PENDING.sub("", one_line(m.group(2)))
        if not text:
            warnings.append(f"skipped {label}: its line has no text after the label.")
            continue
        if label.casefold() == "ongoing":
            if text.casefold() in ongoing:
                continue
            ongoing.add(text.casefold())
            out.append((f"O{len(ongoing)}", text))
        elif label.upper() not in ids:
            ids.add(label.upper())
            out.append((label.upper(), text))
    return out


def area_name(stem: str) -> str:
    name = one_line(re.sub(r"[_-]+", " ", stem)).replace("*", "").replace("·", " ")
    return name.title() if name.isupper() else name


def first_sentence(path: str) -> str:
    """The first sentence of prose in a CURRENT_STATE file: past frontmatter, headings, rules, tables and comments."""
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), len(lines) - 1)
        lines = lines[end + 1:]
    for line in lines:
        text = line.strip()
        if not text or HEADING.fullmatch(text) or RULE.fullmatch(text) or text.startswith(("|", "<!--", "```")):
            continue
        text = one_line(re.sub(r"^(?:[-*+>]|\d+\.)\s+", "", text).replace("**", "").replace("__", ""))
        m = SENTENCE.match(text)
        return jc.PENDING.sub("", m.group(1) if m else text)
    return ""


def areas(folder: str) -> list:
    """[(name, current state)] sorted by name, from CURRENT_STATE/ and IDEAL_STATE/ file names."""
    found: dict = {}
    for sub in ("CURRENT_STATE", "IDEAL_STATE"):
        d = os.path.join(folder, sub)
        if not os.path.isdir(d):
            continue
        for entry in sorted(os.listdir(d)):
            stem, ext = os.path.splitext(entry)
            if ext.lower() != ".md" or stem.startswith(("_", ".")) or stem.casefold() in SKIP_FILES:
                continue
            name = area_name(stem)
            if not name:
                continue
            key = name.casefold()
            state = first_sentence(os.path.join(d, entry)) if sub == "CURRENT_STATE" else ""
            if key not in found:
                found[key] = (name, state)
            elif state and not found[key][1]:
                found[key] = (found[key][0], state)
    return sorted(found.values(), key=lambda pair: pair[0].casefold())


def render(mission_text: str, belief_list: list, goal_list: list, area_list: list) -> str:
    out = ["---", f"format: {jc.FORMAT}", "---", "# Compass", "", "## Mission", ""]
    out += [mission_text, ""] if mission_text else []
    out += ["## Beliefs", ""] + [f"- {b} · pending" for b in belief_list]
    out += ["", "## Goals", ""]
    cadence = jc.DEFAULT_GOAL_CADENCE
    out += [f"- **{gid}** · active · every {cadence}d · {text} · pending" for gid, text in goal_list]
    out += ["", "## Areas", ""]
    for name, state in area_list:
        out.append(f"- **{name}** · every {jc.DEFAULT_AREA_CADENCE}d{f' · {state}' if state else ''} · pending")
    return "\n".join(out) + "\n"


def seed(source: str, target: str | None = None) -> tuple:
    """(summary line, warnings) after writing the draft. Raises CompassError when it can't."""
    source = os.path.abspath(os.path.expanduser(source))
    if not os.path.isfile(source):
        raise jc.CompassError(f"TELOS file not found: {source}. Pass the path to TELOS.md.")
    target = os.path.abspath(os.path.expanduser(target)) if target else jc.compass_path()
    if os.path.exists(target):
        hint = "Pass --out FILE to write the draft somewhere new" if target == jc.compass_path() else \
            "Pick a new --out path, or delete that file first"
        raise jc.CompassError(f"{target} already exists, and seeding never overwrites a compass. {hint}.")
    with open(source, encoding="utf-8", errors="replace") as f:
        lines = f.read().replace("\r\n", "\n").split("\n")
    warnings: list = []
    mission_text = mission(lines)
    if not mission_text:
        warnings.append("TELOS has no ## Mission text, so the draft's Mission is empty.")
    belief_list = beliefs(lines)
    goal_list = goals(lines, warnings)
    area_list = areas(os.path.dirname(source))
    if not area_list:
        warnings.append("no CURRENT_STATE/*.md or IDEAL_STATE/*.md beside TELOS.md, so the draft has no areas.")
    text = render(mission_text, belief_list, goal_list, area_list)
    draft = jc.parse(text)
    if draft.problems:  # an invariant: the seed only ever writes a compass the engine can read
        raise jc.CompassError("the draft wouldn't parse, so nothing was written: " + "; ".join(draft.problems[:3]))
    jc.atomic_write(target, text)
    summary = (f"wrote a DRAFT to {target}: {len(goal_list)} goals, {len(area_list)} areas, {len(belief_list)} "
               f"beliefs, mission {'copied' if mission_text else 'empty'}. Every item is pending; trim it with "
               "the user one item at a time (bin/jetos compass trim --pending).")
    return summary, warnings
