"""Read Ram's triage doctrine: the YAML frontmatter of TriageDoctrine.md, compiled into rules (ISA ISC-32).

Ported from LifeOS's CosTriage.ts. Deliberately not a YAML engine: it reads exactly the shape the doctrine uses
(top-level scalars plus a `rules:` list of flat maps, each with a `match:` map one level deep, as a block or as
`{ key: value }`) and raises DoctrineError on anything else. The caller turns that into the fail-safe: an
unfamiliar construct must stop the run loudly, never be quietly reinterpreted.

    ---
    version: 0.5.0
    mode: drafts-only
    rules:
      - match:
          sender_regex: '(?i)@example\\.org$'
          subject_regex: 'receipt'      # every condition given must match
          category: promotions          # a Gmail label, CATEGORY_ added if missing
        class: no-action-file           # no-action-file | needs-reply | needs-jet-decision | keep-inbox
        label: FYI                      # optional proposed label; never applied to the mailbox
    ---

Patterns always match case-insensitively and anywhere in the field (re.search). A leading (?i), (?m), (?s) or
(?u) is accepted; (?x) and other modifiers make that rule fail to compile. A rule that fails is skipped with a
warning and the rest still run; only when every rule fails does the whole doctrine fail safe.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

CLASSES = ("no-action-file", "needs-reply", "needs-jet-decision", "keep-inbox")
MATCH_KEYS = ("sender_regex", "subject_regex", "category")
KEY = re.compile(r"([A-Za-z0-9_.-]+)\s*:(?:\s+(.*))?")
FLOW_ENTRY = re.compile(r"([A-Za-z0-9_.-]+)\s*:\s*(.*)")
MODIFIERS = {"i": re.I, "m": re.M, "s": re.S, "u": 0}  # u: Python strings are already Unicode


class DoctrineError(Exception):
    """The doctrine can't be trusted. Always recoverable: the caller fails safe."""


@dataclass
class Rule:
    n: int                   # 1-based, as it appears in the reason string
    cls: str
    brief: str               # short, colon-free description of what the rule matches on
    sender: re.Pattern | None = None
    subject: re.Pattern | None = None
    category: str | None = None   # full Gmail label form, e.g. CATEGORY_PROMOTIONS
    label: str | None = None


@dataclass
class Doctrine:
    version: str
    mode: str
    rules: list
    skipped: list            # one message per rule that failed to compile


@dataclass
class Line:
    indent: int
    text: str
    no: int


# ---- frontmatter --------------------------------------------------------------------------------------

def frontmatter(raw: str) -> str:
    """The block between the opening --- and the closing --- (or ...)."""
    lines = re.split(r"\r?\n", raw.lstrip("﻿"))
    i = 0
    while i < len(lines) and lines[i].strip() == "":
        i += 1
    if i >= len(lines) or lines[i].strip() != "---":
        raise DoctrineError("no YAML frontmatter: the file must open with a --- line")
    for j in range(i + 1, len(lines)):
        if lines[j].strip() in ("---", "..."):
            return "\n".join(lines[i + 1:j])
    raise DoctrineError("the frontmatter opens with --- but never closes with ---")


def to_lines(block: str) -> list:
    """Drop blank and comment lines; refuse tab indentation, which YAML forbids."""
    out = []
    for no, raw in enumerate(re.split(r"\r?\n", block), start=1):
        if raw.strip() == "" or raw.strip().startswith("#"):
            continue
        lead = re.match(r"[ \t]*", raw).group(0)
        if "\t" in lead:
            raise DoctrineError(f"line {no}: a tab is used for indentation (YAML needs spaces)")
        out.append(Line(len(lead), raw[len(lead):].rstrip(), no))
    return out


def only_comment(rest: str, no: int, what: str) -> None:
    rest = rest.strip()
    if rest and not rest.startswith("#"):
        raise DoctrineError(f'line {no}: unexpected text after {what}: "{rest}"')


def scalar(raw: str, no: int) -> str:
    """One value. Quoted values keep everything inside the quotes; a plain value loses a trailing ' # comment'.
    Inside double quotes \\n, \\t, \\" and \\\\ are escapes and any other backslash pair stays as written, so
    both \\s and \\\\s give a working regex."""
    v = raw.strip()
    if v == "":
        return ""
    if v[0] in "\"'":
        quote, i, body, closed = v[0], 1, "", False
        while i < len(v):
            ch = v[i]
            if quote == '"' and ch == "\\" and i + 1 < len(v):
                body += ch + v[i + 1]
                i += 2
                continue
            if ch == quote:
                if quote == "'" and i + 1 < len(v) and v[i + 1] == "'":
                    body += "''"
                    i += 2
                    continue
                closed = True
                break
            body += ch
            i += 1
        if not closed:
            kind = "double" if quote == '"' else "single"
            raise DoctrineError(f"line {no}: a {kind}-quoted value never closes")
        only_comment(v[i + 1:], no, "a quoted value")
        if quote == "'":
            return body.replace("''", "'")
        return body.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"').replace("\\\\", "\\")
    if v[0] in "|>":
        raise DoctrineError(f"line {no}: block scalars (| and >) aren't supported in the doctrine")
    return re.sub(r"\s+#.*$", "", v, count=1).strip()


def split_key(line: Line) -> tuple:
    m = KEY.fullmatch(line.text)
    if not m:
        raise DoctrineError(f'line {line.no}: expected "key: value", got "{line.text}"')
    return m.group(1), (m.group(2) or "").strip()


def flow_parts(body: str, no: int) -> list:
    """Split a { } body on the commas that sit outside quotes."""
    parts, cur, quote, i = [], "", None, 0
    while i < len(body):
        ch = body[i]
        if quote:
            cur += ch
            if ch == "\\" and quote == '"' and i + 1 < len(body):
                i += 1
                cur += body[i]
            elif ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            cur += ch
        elif ch == ",":
            parts.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    if quote:
        raise DoctrineError(f"line {no}: a quote in the inline map never closes")
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def flow_map(raw: str, no: int) -> dict:
    """`{ sender_regex: "x", category: promotions }`. Only ever used for `match`."""
    t = raw.strip()
    if not t.startswith("{"):
        raise DoctrineError(f"line {no}: expected an inline map in {{ }}")
    close, quote, i = -1, None, 1
    while i < len(t):  # the first } outside quotes; a regex may hold braces
        ch = t[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "}":
            close = i
            break
        i += 1
    if close == -1:
        raise DoctrineError(f"line {no}: the inline map is missing its closing }}")
    only_comment(t[close + 1:], no, "the inline map")
    out = {}
    for part in flow_parts(t[1:close], no):
        m = FLOW_ENTRY.fullmatch(part)
        if not m:
            raise DoctrineError(f'line {no}: bad inline map entry "{part}"')
        out[m.group(1)] = scalar(m.group(2), no)
    return out


def children(lines: list, start: int, parent_indent: int) -> tuple:
    block, i = [], start
    while i < len(lines) and lines[i].indent > parent_indent:
        block.append(lines[i])
        i += 1
    return block, i


def block_map(lines: list) -> dict:
    """A flat map (a rule body or a `match:` body), nested at most one level."""
    out = {}
    if not lines:
        return out
    base = min(line.indent for line in lines)
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.indent != base:
            raise DoctrineError(f"line {line.no}: unexpected indentation")
        key, rest = split_key(line)
        if key in out:
            raise DoctrineError(f'line {line.no}: duplicate key "{key}"')
        if rest == "":
            block, nxt = children(lines, i + 1, line.indent)
            if not block:
                raise DoctrineError(f'line {line.no}: key "{key}" has no value')
            nested = {}
            for k, v in block_map(block).items():
                if not isinstance(v, str):
                    raise DoctrineError(f'line {line.no}: "{key}.{k}" nests too deeply for the doctrine')
                nested[k] = v
            out[key] = nested
            i = nxt
            continue
        # A leading { means an inline map only for `match`; anywhere else it's part of a regex.
        out[key] = flow_map(rest, line.no) if key == "match" and rest.startswith("{") else scalar(rest, line.no)
        i += 1
    return out


def rule_list(lines: list) -> list:
    items = []
    if not lines:
        return items
    list_indent = min(line.indent for line in lines)
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.indent != list_indent or not re.match(r"-(\s|$)", line.text):
            raise DoctrineError(f'line {line.no}: expected a "- " list item under rules')
        head = re.sub(r"^-\s*", "", line.text, count=1)
        body = [Line(list_indent + 2, head, line.no)] if head else []
        j = i + 1
        while j < len(lines) and lines[j].indent > list_indent:
            body.append(lines[j])
            j += 1
        if not body:
            raise DoctrineError(f"line {line.no}: empty rule entry")
        if head:  # the text after "- " is the item's first key; give it its siblings' indent
            body[0].indent = min(b.indent for b in body[1:]) if len(body) > 1 else list_indent + 2
        items.append(block_map(body))
        i = j
    return items


def parse(raw: str) -> tuple:
    """(top-level scalars, raw rule maps) from a doctrine file's text."""
    lines = to_lines(frontmatter(raw))
    scalars, rules = {}, None
    base = min((line.indent for line in lines), default=0)
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.indent != base:
            raise DoctrineError(f"line {line.no}: unexpected indentation at the top level")
        key, rest = split_key(line)
        if key == "rules":
            if rules is not None:
                raise DoctrineError(f'line {line.no}: a second "rules" key')
            if rest == "[]":
                rules = []
                i += 1
                continue
            if rest != "":
                raise DoctrineError(f'line {line.no}: "rules" must be a block list (or [])')
            body, i = children(lines, i + 1, line.indent)
            rules = rule_list(body)
            continue
        if rest == "":  # an unknown structured key: skip its block rather than guess
            _, i = children(lines, i + 1, line.indent)
            continue
        scalars[key] = scalar(rest, line.no)
        i += 1
    if rules is None:
        raise DoctrineError('no "rules:" list in the frontmatter')
    return scalars, rules


# ---- rules --------------------------------------------------------------------------------------------

def pattern(text: str) -> re.Pattern:
    """Compile case-insensitively, folding a leading (?ims u) group into flags. LifeOS did this because
    JavaScript rejects inline modifiers; keeping it means one doctrine file reads the same in both."""
    flags = re.I
    m = re.match(r"\(\?([a-z]+)\)", text)
    if m:
        for letter in m.group(1):
            if letter not in MODIFIERS:
                raise DoctrineError(f'the inline modifier "(?{m.group(1)})" uses "{letter}", which isn\'t supported')
            flags |= MODIFIERS[letter]
        text = text[m.end():]
    return re.compile(text, flags)


def excerpt(text: str, limit: int = 24) -> str:
    clean = re.sub(r"[\s:]+", " ", text).strip()  # no colons, so a reason still splits on rule:<n>:<brief>
    return clean if len(clean) <= limit else clean[: limit - 1] + "~"


def compile_rule(entry: dict, n: int) -> Rule:
    where = f"rule {n}"
    match = entry.get("match")
    if match is None:
        raise DoctrineError(f'{where}: missing "match"')
    if isinstance(match, str):
        raise DoctrineError(f'{where}: "match" must be a map of conditions')
    for key in match:
        if key not in MATCH_KEYS:
            raise DoctrineError(f'{where}: unknown match key "{key}" (expected {", ".join(MATCH_KEYS)})')
    present = [k for k in MATCH_KEYS if isinstance(match.get(k), str) and match[k]]
    if not present:
        raise DoctrineError(f'{where}: "match" has no conditions')
    cls = entry.get("class")
    if not isinstance(cls, str) or cls == "":
        raise DoctrineError(f'{where}: missing "class"')
    if cls not in CLASSES:
        raise DoctrineError(f'{where}: class "{cls}" is not one of {" | ".join(CLASSES)}')
    label = entry.get("label")
    if label is not None and not isinstance(label, str):
        raise DoctrineError(f'{where}: "label" must be a string')
    rule = Rule(n=n, cls=cls, label=label or None,
                brief="+".join(f"{'cat' if k == 'category' else k.replace('_regex', '')}={excerpt(match[k])}"
                               for k in present))
    for k in present:
        if k == "category":
            up = match[k].upper()
            rule.category = up if up.startswith("CATEGORY_") else f"CATEGORY_{up}"
            continue
        try:
            compiled = pattern(match[k])
        except (re.error, DoctrineError) as e:
            raise DoctrineError(f"{where}: invalid {k} /{match[k]}/ — {e}") from None
        if k == "sender_regex":
            rule.sender = compiled
        else:
            rule.subject = compiled
    return rule


def load_text(raw: str) -> Doctrine:
    """Raises DoctrineError when the file can't be read as doctrine, or when every rule fails to compile."""
    scalars, entries = parse(raw)
    rules, skipped = [], []
    for n, entry in enumerate(entries, start=1):
        try:
            rules.append(compile_rule(entry, n))
        except DoctrineError as e:  # one bad rule must not disable the rest
            skipped.append(str(e))
        except Exception as e:
            skipped.append(f"rule {n}: {e}")
    if entries and not rules:
        raise DoctrineError(f"all {len(entries)} rules failed to compile — {' · '.join(skipped)}")
    return Doctrine(scalars.get("version", "unversioned"), scalars.get("mode", "unspecified"), rules, skipped)


def classify(mail: dict, rules: list) -> tuple:
    """(class, reason, proposed label or None) for one thread. First match wins; no match is the user's call."""
    sender = mail.get("sender") if isinstance(mail.get("sender"), str) else ""
    subject = mail.get("subject") if isinstance(mail.get("subject"), str) else ""
    raw_labels = mail.get("labelIds")
    labels = [x.upper() for x in raw_labels if isinstance(x, str)] if isinstance(raw_labels, list) else []
    for r in rules:
        if r.sender and not r.sender.search(sender):
            continue
        if r.subject and not r.subject.search(subject):
            continue
        if r.category and r.category not in labels:
            continue
        return r.cls, f"rule:{r.n}:{r.brief}", r.label
    return "needs-jet-decision", "default:unmatched", None
