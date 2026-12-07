"""JetOS's carried permission rules (ISA ISC-33, D9, D13).

In this repo, generic for anyone:
    install/permissions/jetos.json   the rules JetOS carries into ~/.claude/settings.json, and its generic autoMode
    install/permissions/drops.json   LifeOS-only rules any install takes out, each with its reason

In the user's own data, ~/.config/jetos/permissions/ (never this repo):
    rules.json          their own extra rules, e.g. ask rules for their own mail connector: {"allow", "deny", "ask"}
    lifeos-export.json  the permissions block their LifeOS had (allow, deny, ask, autoMode), when they migrated
    decisions.json      one row per exported rule: keep, drop, new or personal, with the reason

`problems(root)` lints the repo's part. A drop has a reason and is in no bucket of jetos.json. The ask rules that keep
Ram drafts-only for Claude.ai's Gmail connector are ask or deny. No rule that sends, replies, forwards or trashes mail
through any Gmail connector is allowed. autoMode is present and trusts no particular repo owner.

`owner_problems(root, config)` lints the user's record against it, when they have one: every exported rule has
exactly one decision with a reason; a kept rule is in jetos.json, a personal one in rules.json, a dropped one in
drops.json and nowhere carried; and nothing carried is unexplained. Standard library only.
"""
from __future__ import annotations

import json
import os
import re

BUCKETS = ("allow", "deny", "ask")
MAIL_VERBS = ("send_message", "reply", "forward", "trash_message", "trash_thread")
REQUIRED_ASK = tuple(f"mcp__claude_ai_Gmail__{verb}" for verb in MAIL_VERBS)
MAIL_SEND_RE = re.compile(r"mcp__(.+)__(" + "|".join(MAIL_VERBS) + r")")
DECISIONS = ("keep", "drop", "new", "personal")


def is_mail_send(rule) -> bool:
    """A rule for sending, replying, forwarding or trashing mail through any Gmail connector (Ram is drafts-only)."""
    m = MAIL_SEND_RE.fullmatch(rule) if isinstance(rule, str) else None
    return bool(m) and "gmail" in m.group(1).lower()


def folder(root: str) -> str:
    return os.path.join(root, "install", "permissions")


def load(root: str, name: str):
    with open(os.path.join(folder(root), name), encoding="utf-8") as f:
        return json.load(f)


def user_folder(config: str) -> str:
    return os.path.join(config, "permissions")


def user_rules(path: str | None) -> dict:
    """The user's own rules.json as {bucket: [rules]}; {} when there's none. Raises ValueError for a file that isn't
    an object of string lists, so a broken file can't silently drop an ask rule."""
    if not path or not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or set(data) - set(BUCKETS) or not all(
            isinstance(v, list) and all(isinstance(r, str) for r in v) for v in data.values()):
        raise ValueError(f"{path} must be an object of allow, deny and ask lists of rule strings")
    return data


def problems(root: str) -> list[str]:
    try:
        jetos, drops = load(root, "jetos.json"), load(root, "drops.json")
    except (OSError, ValueError) as e:
        return [f"can't read {folder(root)}: {e}. Restore it from git."]
    out = []
    seen: dict[tuple, int] = {}
    for i, d in enumerate(drops, 1):
        key = (d.get("bucket"), d.get("rule"))
        if key[0] not in BUCKETS or not isinstance(key[1], str):
            out.append(f"drops.json row {i} needs a bucket (allow, deny or ask) and a rule.")
            continue
        if key in seen:
            out.append(f"drops.json rows {seen[key]} and {i} both drop {key[0]} {key[1]!r}. Delete one.")
        seen.setdefault(key, i)
        if not str(d.get("reason", "")).strip():
            out.append(f"drops.json row {i} ({key[0]} {key[1]!r}) has no reason. Add one line saying why.")
        if any(key[1] in jetos.get(b, []) for b in BUCKETS):
            out.append(f"{key[0]} {key[1]!r} is dropped but still in jetos.json. Remove one or the other.")
    for tool in REQUIRED_ASK:
        if tool in jetos.get("allow", []) or not (tool in jetos.get("ask", []) or tool in jetos.get("deny", [])):
            out.append(f"{tool} must be ask or deny in jetos.json: Ram is drafts-only (ISA ISC-33).")
    for rule in jetos.get("allow", []):
        if is_mail_send(rule):
            out.append(f"jetos.json allows {rule!r}, which sends mail. Ram is drafts-only: make it ask or deny.")
    if not jetos.get("autoMode"):
        out.append("jetos.json has no autoMode. Carry one (environment, allow, hard_deny).")
    if re.search(r"github\.com/[A-Za-z0-9]", json.dumps(jetos.get("autoMode") or {})):
        out.append("jetos.json's autoMode names a GitHub owner. Owners are a user's own: they go in "
                   "~/.config/jetos/automode.json, which the installer adds (ISA D13).")
    return out


def owner_problems(root: str, config: str) -> list[str]:
    """The user's migration record against the repo's rules. [] when they have no record."""
    base = user_folder(config)
    if not os.path.isfile(os.path.join(base, "lifeos-export.json")):
        return []
    try:
        with open(os.path.join(base, "lifeos-export.json"), encoding="utf-8") as f:
            export = json.load(f)
        with open(os.path.join(base, "decisions.json"), encoding="utf-8") as f:
            decisions = json.load(f)
        mine = user_rules(os.path.join(base, "rules.json"))
        jetos, drops = load(root, "jetos.json"), load(root, "drops.json")
    except (OSError, ValueError) as e:
        return [f"can't read the permissions record in {base}: {e}"]
    out = []
    seen: dict[tuple, int] = {}
    for i, d in enumerate(decisions, 1):
        if d.get("bucket") == "autoMode":
            if not str(d.get("reason", "")).strip():
                out.append(f"decisions.json row {i} (autoMode) has no reason. Say why the prose changed.")
            continue
        key = (d.get("bucket"), d.get("rule"))
        if key in seen:
            out.append(f"decisions.json rows {seen[key]} and {i} both decide {key[0]} {key[1]!r}. Delete one.")
        seen.setdefault(key, i)
        if d.get("decision") not in DECISIONS:
            out.append(f"decisions.json row {i} decides {d.get('decision')!r}; use {', '.join(DECISIONS)}.")
        if not str(d.get("reason", "")).strip():
            out.append(f"decisions.json row {i} ({key[0]} {key[1]!r}) has no reason. Add one line saying why.")
    dropped = {(d.get("bucket"), d.get("rule")) for d in drops}
    for bucket in BUCKETS:
        exported = export.get(bucket, [])
        ours, theirs = set(jetos.get(bucket, [])), set(mine.get(bucket, []))
        for rule in exported:
            d = next((x for x in decisions if (x.get("bucket"), x.get("rule")) == (bucket, rule)), None)
            kind = d.get("decision") if d else None
            if d is None:
                out.append(f"{bucket} {rule!r} from LifeOS has no decision. Add a row to decisions.json.")
            elif kind == "keep" and rule not in ours:
                out.append(f"{bucket} {rule!r} is decided keep but missing from jetos.json {bucket}.")
            elif kind == "personal" and rule not in theirs:
                out.append(f"{bucket} {rule!r} is decided personal but missing from permissions/rules.json {bucket}.")
            elif kind == "drop" and ((bucket, rule) not in dropped or rule in ours or rule in theirs):
                out.append(f"{bucket} {rule!r} is decided drop, so it belongs in drops.json and nowhere carried.")
        for rule in sorted((ours | theirs) - set(exported)):
            d = next((x for x in decisions if (x.get("bucket"), x.get("rule")) == (bucket, rule)), None)
            if d is None or d.get("decision") != "new":
                out.append(f"{bucket} {rule!r} is carried but wasn't in LifeOS's rules. Add a decisions.json row "
                           "with decision new and the reason, or remove it.")
    for rule in mine.get("allow", []):
        if is_mail_send(rule):
            out.append(f"permissions/rules.json allows {rule!r}, which sends mail. Ram is drafts-only.")
    return out


def summary(root: str) -> str:
    jetos, drops = load(root, "jetos.json"), load(root, "drops.json")
    return (f"allow {len(jetos.get('allow', []))}, deny {len(jetos.get('deny', []))}, ask {len(jetos.get('ask', []))}; "
            f"{len(drops)} LifeOS rules dropped with reasons")


if __name__ == "__main__":
    import sys
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config = os.environ.get("JETOS_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".config", "jetos")
    found = problems(here) + owner_problems(here, config)
    for p in found:
        print(f"FAIL  {p}")
    print("permissions: " + ("ok; " + summary(here) if not found else f"{len(found)} problem(s)"))
    sys.exit(1 if found else 0)
