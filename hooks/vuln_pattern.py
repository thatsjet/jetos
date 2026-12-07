"""Blocks literal secrets and flags dangerous code before an Edit, Write or MultiEdit lands (PreToolUse).

Ported from claude_secure_coder's VulnPatternHook (LifeOS hooks/csc). The rule table is
hooks/data/vuln_patterns.json; this file is the matcher.

  * secrets, action "deny"  -> the write is blocked (token formats, private-key blocks, DB URLs with passwords,
                               a hard-coded JWT signing secret)
  * everything else, "alert" -> the write goes through and Claude is told (dangerous APIs for the file's
                               language, weak crypto, a few low-confidence secret shapes)
  * in a test or fixture path (tests/, fixtures/, test_*, *_test.*, *.spec.*) secret denials drop to alerts
  * `# nosec: rule_id` or `// nosec: rule_id` on the same line suppresses that rule for that line

Fails closed: an unreadable or invalid rule table, or a malformed Write/Edit payload, raises, and run() blocks.
"""
from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from jetos_hook import context, deny, run  # noqa: E402

RULES_PATH = os.path.join(HERE, "data", "vuln_patterns.json")
LANGUAGES = ("typescript", "python", "bash", "sql", "generic")
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
TEST_PATH_RES = [re.compile(p) for p in (
    r"\btests?/", r"\b__tests__/", r"\b__fixtures__/", r"\bfixtures?/",
    r"\.test\.", r"\.spec\.", r"test_[^/]*$", r"_test\.[^/]+$")]
NOSEC_RE = re.compile(r"(?://|#)\s*nosec\s*:\s*([A-Za-z0-9_,\s-]+)")
EXCERPT_MAX = 80
_cache: dict[str, dict] = {}


def load_rules(path: str | None = None) -> dict:
    """Compile the rule table. Any problem raises: a security hook that can't load its rules must not allow."""
    path = path or RULES_PATH
    if path in _cache:
        return _cache[path]
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)

    def compile_list(rules: list, category: str) -> list[dict]:
        out = []
        for r in rules:
            if r["severity"] not in SEVERITIES or r["action"] not in ("deny", "alert"):
                raise ValueError(f"rule {r.get('id')!r} has an unknown severity or action")
            out.append({**r, "category": category, "regex": re.compile(r["pattern"])})
        return out

    apis = raw["dangerous_apis"]
    unknown = set(apis) - set(LANGUAGES)
    if unknown:
        raise ValueError(f"unknown language in dangerous_apis: {sorted(unknown)}")
    rules = {"secrets": compile_list(raw["secrets"], "secret"),
             "dangerous_apis": {lang: compile_list(apis.get(lang, []), "dangerous_api") for lang in LANGUAGES},
             "weak_crypto": compile_list(raw["weak_crypto"], "weak_crypto")}
    if not rules["secrets"]:
        raise ValueError("rule table has no secret rules")
    _cache[path] = rules
    return rules


def detect_language(path: str | None) -> str:
    lower = (path or "").lower()
    if re.search(r"\.(ts|tsx|js|jsx|mjs|cjs)$", lower):
        return "typescript"
    if lower.endswith(".py"):
        return "python"
    if re.search(r"\.(sh|bash|zsh)$", lower):
        return "bash"
    if lower.endswith(".sql"):
        return "sql"
    return "generic"


def is_test_path(path: str | None) -> bool:
    lower = (path or "").lower()
    return any(rx.search(lower) for rx in TEST_PATH_RES)


def excerpt(line_text: str, start: int, end: int, category: str, rule_id: str) -> str:
    """A short window around the match. For secrets the matched span is replaced, never shown."""
    if category == "secret":
        out = f"{line_text[max(0, start - 20):start]}[REDACTED:{rule_id}]{line_text[end:end + 20]}"
    else:
        out = line_text[max(0, start - 20):min(len(line_text), end + 40)]
    if len(out) > EXCERPT_MAX:
        out = out[:EXCERPT_MAX - 1] + "…"
    return re.sub(r"\s+", " ", out).strip()


def scan(file_path: str | None, content: str, rules: dict) -> list[dict]:
    language = detect_language(file_path)
    test_path = is_test_path(file_path)
    lines = content.split("\n")
    findings = []

    def run_rules(rule_list: list[dict]) -> None:
        for rule in rule_list:
            for m in rule["regex"].finditer(content):
                line_no = content.count("\n", 0, m.start()) + 1
                line_text = lines[line_no - 1]
                nosec = NOSEC_RE.search(line_text)
                if nosec and rule["id"] in {s.strip() for s in nosec.group(1).split(",")}:
                    continue
                line_start = content.rfind("\n", 0, m.start()) + 1
                action = rule["action"]
                if test_path and rule["category"] == "secret" and action == "deny":
                    action = "alert"
                findings.append({
                    "category": rule["category"], "rule_id": rule["id"], "severity": rule["severity"],
                    "action": action, "line": line_no,
                    "excerpt": excerpt(line_text, m.start() - line_start, m.end() - line_start,
                                       rule["category"], rule["id"])})

    run_rules(rules["secrets"])
    run_rules(rules["dangerous_apis"][language])
    if language in ("typescript", "python", "generic"):
        run_rules(rules["weak_crypto"])
    return findings


def extract(event: dict) -> tuple[str | None, str] | None:
    """(file_path, text being written) for Write, Edit and MultiEdit; None when there is nothing to scan."""
    tool = event.get("tool_name")
    tool_input = event.get("tool_input")
    if tool not in ("Write", "Edit", "MultiEdit") or not isinstance(tool_input, dict):
        return None
    file_path = tool_input.get("file_path")
    if file_path is not None and not isinstance(file_path, str):
        raise TypeError("file_path is not a string")
    if tool == "MultiEdit":
        edits = tool_input.get("edits") or []
        if not isinstance(edits, list):
            raise TypeError("edits is not a list")
        parts = []
        for e in edits:
            new = e.get("new_string") if isinstance(e, dict) else None
            if new is not None and not isinstance(new, str):
                raise TypeError("new_string is not a string")
            if new:
                parts.append(new)
        text = "\n".join(parts)
    else:
        text = tool_input.get("content" if tool == "Write" else "new_string")
        if text is not None and not isinstance(text, str):
            raise TypeError("content is not a string")
    return (file_path, text) if text else None


def check(event: dict):
    extracted = extract(event)
    if extracted is None:
        return None
    findings = scan(extracted[0], extracted[1], load_rules())
    if not findings:
        return None
    denied = [f for f in findings if f["action"] == "deny"]
    if denied:
        ids = list(dict.fromkeys(f["rule_id"] for f in denied))
        detail = "\n".join(f"  - {f['rule_id']} (line {f['line']}, {f['severity']}): {f['excerpt']}" for f in denied)
        return deny(f"vuln_pattern BLOCKED, literal secret: {', '.join(ids)}\n{detail}\n"
                    f"Remove the secret value and re-run. To suppress one rule on one line, add "
                    f"`# nosec: {ids[0]}` (or `// nosec: ...`). Real secrets are never checked in.")
    lines = "\n".join(f"  [{f['severity']}] {f['category'].upper()} {f['rule_id']} (line {f['line']}): {f['excerpt']}"
                      for f in findings)
    return context(f"vuln_pattern: {len(findings)} security finding(s), advisory, not blocking:\n{lines}")


if __name__ == "__main__":
    raise SystemExit(run(check, "PreToolUse"))
