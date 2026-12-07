"""Block a reply that claims the tests pass when this turn changed code and no test passed after the change.
Stop hook, the one JetOS Stop hook that blocks (ISA ISC-34).

The reply is the claim; the transcript is the evidence. A claim is read from the last assistant message with code,
inline code, quotes and blockquotes taken out first ("all tests pass", "tests are green", "14 passed", "verified it
works", "fixed and tested"). A sentence that only mentions passing tests is not a claim: a question, a negation,
an intent or future ("I'll run the tests"), a conditional ("if the fixture loads, the tests pass"), someone else's
result ("CI says it's green") or an earlier turn's, and an honest downgrade ("tests not run yet").

It blocks only when all of these hold:
  * the reply makes such a claim, and this isn't Claude Code's second pass after a block (stop_hook_active);
  * this turn edited a code file: Edit, Write, MultiEdit or NotebookEdit (one the tool refused doesn't count), or a
    Bash command that plainly writes a source file (a `>`/`>>` redirect, `tee`, `sed -i`, `perl -i`). A file in the
    temp folder is a throwaway probe, not the work, and doesn't count;
  * no test command (pytest, unittest, bin/jetos check, npm/pnpm/yarn/bun test, go test, cargo test and the like)
    ran after the last such edit and came back successful: not an error, and its output shows a pass (pytest's
    "N passed", unittest's "Ran N tests" and "OK", go's "ok", jetos check's "ok" lines) and no failure;
  * no sub-agent ran this turn (its evidence is in its own transcript, which this can't see);
  * this claim wasn't already blocked once this turn.

It fails open: an unreadable transcript or any error of its own tells the user the gate couldn't run and never
blocks. It replaces the test-claim part of LifeOS's VerificationGate hook.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jetos_hook import (EDIT_TOOLS, TranscriptUnreadable, context, deny, edit_path, is_code_path,  # noqa: E402
                        log_event, run, state_dir, turn_tool_calls)
import reply_format  # noqa: E402

KEEP_BLOCKS = 200
AGENT_TOOLS = ("Agent", "Task")
SCRATCH_ROOTS = tuple(dict.fromkeys((tempfile.gettempdir(), "/tmp")))

# ---- claims -------------------------------------------------------------------------------------------

NOUN = (r"\b(?:(?:all|the|my|our|its|new|existing|unit|integration|e2e|regression|smoke|hook|remaining|"
        r"[1-9]\d*(?:\s*/\s*[1-9]\d*)?)\s+)*(?:tests?|test\s+suites?|suites?|specs?|checks)")
CLAIMS = [re.compile(p, re.I) for p in (
    NOUN + r"\s+(?:now\s+|all\s+|still\s+)*(?:pass(?:es|ed|ing)?|succeed(?:s|ed)?)\b",
    NOUN + r"\s+(?:now\s+|all\s+)*(?:are|is|were|was|went|go|came\s+back|come\s+back|stay(?:s|ed)?|turned)\s+"
           r"(?:all\s+|now\s+)*(?:passing|green|clean)\b",
    r"\b[1-9]\d*(?:\s*/\s*[1-9]\d*)?\s+(?:tests?\s+|checks\s+)?(?:passed|passing|pass)\b",
    r"\b(?:all|everything(?:'s|\s+is)?)\s+(?:is\s+)?(?:green|passing)\b",
    r"\bgreen\s+across\s+the\s+board\b",
    r"\bpass(?:es|ed)?\s+all\s+(?:[1-9]\d*\s+)?(?:of\s+(?:the|its|their|our)\s+)?(?:tests|checks|specs)\b",
    r"\b(?:verified|confirmed|tested|checked)\s+(?:that\s+)?(?:it|this|everything|the\s+(?:fix|change|code|patch|"
    r"feature|build|hook|script))\s+(?:now\s+)?(?:works|is\s+working|passes)\b",
    r"\b(?:verified|confirmed)\s+working\b",
    r"\b(?:it|this|everything|the\s+(?:fix|change|patch|code))\s+(?:now\s+)?works\s+(?:now|as\s+expected|"
    r"correctly|end[\s-]to[\s-]end)\b",
    r"\bthe\s+(?:fix|change|patch)\s+(?:now\s+)?works\b",
    r"\b(?:fixed|implemented|built|added|updated|changed|refactored|ported|done|wired)\s+(?:it\s+)?and\s+"
    r"(?:tested|verified)\b",
    r"\btested\s+and\s+(?:working|verified|passing|green)\b",
    r"\b(?:I|we)(?:\s+have|'ve)?\s+(?:also\s+|now\s+)?(?:re-?)?tested\b",
    r"\bfully\s+tested\b",
)]
# Partial results ("12 passed, 1 failed") are honest about the failure, so the count isn't a claim of success.
FAIL_COUNT = re.compile(r"\b[1-9]\d*\s+(?:failed|failing|failures?|errors?|fail)\b", re.I)
SENTENCES = re.compile(r"\n+|(?<=[.!?;])\s+")
CLAUSE_EDGE = re.compile(r",|;|:|\s[—–-]\s|—|\((?=\s*\w)|\)|\b(?:and|but|although|though|however|whereas|while|so)\b",
                         re.I)
NEGATION = re.compile(r"\b(?:not|no|never|none|nothing|neither|nor|without|cannot|hardly)\b|n't\b", re.I)
INTENT = re.compile(
    r"\b(?:will|would|should|could|might|may|must|shall|going\s+to|gonna|let\s+me|let's|need(?:s|ed)?\s+to|"
    r"ha(?:ve|s)\s+to|want(?:s|ed)?|hope(?:fully)?|expect(?:s|ed)?|plan(?:s|ned)?|about\s+to|try(?:ing)?\s+to|"
    r"to\s+(?:make|get|keep|have|see)|probably|likely|presumably|make\s+sure|ensure|until|till|so\s+that|"
    r"in\s+order\s+to|next|once)\b|'ll\b|'d\b", re.I)
IMPERATIVE = re.compile(r"^\W*(?:then\s+|now\s+|please\s+)?(?:run|re-?run|check|verify|confirm|make\s+sure|ensure|"
                        r"see|try|test)\b", re.I)
CONDITION_BEFORE = re.compile(r"\b(?:if|unless|assuming|provided|as\s+long\s+as|in\s+case|whether)\b", re.I)
CONDITION_AFTER = re.compile(r"\b(?:if|unless|assuming|provided|as\s+long\s+as|in\s+case|when|once)\b", re.I)
ATTRIBUTION = re.compile(
    r"\b(?:says?|said|reports?|reported|claims?|claimed|according\s+to|per\s+the|told|mentioned)\b|"
    r"\b(?:CI|the\s+pipeline|GitHub\s+Actions|the\s+workflow|upstream|the\s+(?:sub-?)?agents?|sub-?agents?|"
    r"the\s+user|you)\b", re.I)
LEAD_ATTRIBUTION = re.compile(r"^\W*(?:according\s+to|per)\b", re.I)
EARLIER = re.compile(
    r"\b(?:earlier|previously|yesterday|already|last\s+(?:turn|time|session|week|night)|"
    r"in\s+(?:the\s+|an?\s+)?(?:prior|previous|earlier|last)\s+(?:turn|session|run)|"
    r"before\s+(?:my|this|the|these|your)\s+(?:change|edit|fix)e?s?)\b", re.I)
INTERROGATIVE = re.compile(r"^\W*(?:(?:and|so|but|or|ok(?:ay)?|also|then|well)\s+)*(?:is|are|does|do|did|can|could|"
                           r"should|would|will|has|have|how|why|what|where|when|which|who|isn't|aren't|don't|"
                           r"doesn't|didn't)\b", re.I)
NEGATED_AUXILIARY = r"(?:is|are|was|were|do|does|did|has|have|had|wo|ca|could|should|would)n['’]?t"
TAG_PRONOUN = r"(?:it|they|we|you|i|that|this)"
TAG_QUESTION = re.compile(r",\s*(?:right|correct|yes|no|ok(?:ay)?|yeah|agreed|is\s+that\s+right|"
                          rf"{NEGATED_AUXILIARY}\s+{TAG_PRONOUN})\s*\?\W*$", re.I)
DOWNGRADE = re.compile(
    r"\b(?:not\s+(?:yet\s+)?(?:been\s+)?(?:re-?)?(?:run|tested|verified|checked)|"
    r"haven't\s+(?:yet\s+)?(?:re-?)?(?:run|tested|verified)|hasn't\s+been\s+(?:re-?)?(?:run|tested)|"
    r"didn't\s+(?:re-?)?(?:run|test)|un(?:tested|verified)|without\s+(?:re-?)?running|"
    r"pending\s+(?:a\s+)?(?:test|re-?run))\b", re.I)
# A downgrade that names no subject of its own covers the sentence before it ("Fixed and tested. Not re-run since.").
SUBJECTLESS = re.compile(r"^\W*(?:(?:but|and|so|though)\s+)?(?:not\b|haven't\b|hasn't\b|didn't\b|untested\b|"
                         r"unverified\b|pending\b|still\s+(?:need|to)\b|without\b)", re.I)


def strip_noise(message: str) -> str:
    """The message without fenced code, inline code, blockquote lines or double-quoted spans: an example or a quote
    that contains "all tests pass" is not a claim."""
    text = re.sub(r"```[\s\S]*?```", "\n", message)
    text = re.sub(r"`[^`\n]*`", " ", text)
    text = "\n".join(line for line in text.split("\n") if not re.match(r"^\s*>", line))
    text = re.sub(r'"[^"\n]{0,300}"', " ", text)
    return re.sub(r"“[^”\n]{0,300}”", " ", text)


def sentences(message: str) -> list[str]:
    out = []
    for s in SENTENCES.split(strip_noise(message)):
        s = re.sub(r"^\s*(?:[-*+]|\d+[.)]|#+)\s+", "", s).strip()
        if s:
            out.append(s)
    return out


def _is_question(sentence: str) -> bool:
    return sentence.rstrip().endswith("?") and bool(INTERROGATIVE.search(sentence) or TAG_QUESTION.search(sentence))


def _clause(sentence: str, start: int, end: int) -> tuple[str, str]:
    """(the clause text before the match, the clause text after it): the claim's own clause, cut at commas,
    dashes and joining words outside the match."""
    left = 0
    for m in CLAUSE_EDGE.finditer(sentence, 0, start):
        left = m.end()
    right = len(sentence)
    after = CLAUSE_EDGE.search(sentence, end)
    if after:
        right = after.start()
    return sentence[left:start], sentence[end:right]


def _judged(sentence: str, match: re.Match) -> bool:
    """True when this match is a claim of success: none of the guards apply."""
    before, after = _clause(sentence, match.start(), match.end())
    if IMPERATIVE.match(before):
        return False
    if NEGATION.search(before) or INTENT.search(before):
        return False
    if CONDITION_BEFORE.search(sentence, 0, match.start()) or CONDITION_AFTER.search(after):
        return False
    if ATTRIBUTION.search(before) or ATTRIBUTION.search(after) or LEAD_ATTRIBUTION.match(sentence):
        return False
    if match.group(0)[:1].isdigit() and FAIL_COUNT.search(sentence):
        return False
    return True


def claims(message: str) -> list[str]:
    """Each claim in the message that tests pass or the code works, as the sentence that makes it."""
    found: list[str] = []
    units = sentences(message)
    dropped = set()
    for i, s in enumerate(units):
        if DOWNGRADE.search(s):
            dropped.add(i)
            if i > 0 and SUBJECTLESS.search(s):
                dropped.add(i - 1)
    for i, s in enumerate(units):
        if i in dropped or _is_question(s) or EARLIER.search(s):
            continue
        if any(_judged(s, m) for pattern in CLAIMS for m in pattern.finditer(s)):
            unit = re.sub(r"\s+", " ", s).strip()[:160]
            if unit not in found:
                found.append(unit)
    return found


# ---- evidence -----------------------------------------------------------------------------------------

SOURCE_EXT = (".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".rb", ".java", ".kt",
              ".kts", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".php", ".sh", ".bash", ".zsh", ".sql",
              ".lua", ".pl", ".scala", ".vue", ".svelte", ".css", ".scss", ".html")
HEREDOC_BODY = re.compile(r"(<<-?\s*(['\"]?)(\w+)\2[^\n]*)\n.*?\n\s*\3[ \t]*(?=\n|$)", re.S)
QUOTED = re.compile(r"'[^'\n]*'|\"(?:\\.|[^\"\\\n])*\"")
REDIRECT = re.compile(r"(?<![<\d&])(?:\d|&)?>>?\s*([^\s;&|<>()]+)")
TEE = re.compile(r"\btee\s+(?:-\S+\s+)*([^\s;&|<>()]+)")
IN_PLACE = re.compile(r"\b(?:sed|perl)\s+(?:[^\s;&|]+\s+)*?-(?:[a-z]*i[a-z]*|-in-place)\b[^;&|\n]*")
SEGMENT = re.compile(r"&&|\|\||[;|&\n(){}]|\b(?:then|do|else)\b")
WRAPPERS = re.compile(r"^(?:\w+=\S*\s+|time\s+|env(?:\s+-\S+)*\s+|nice(?:\s+-n\s*-?\d+)?\s+|timeout\s+\S+\s+|"
                      r"(?:uv|poetry|pipenv|hatch)\s+run\s+|npx\s+|bunx\s+|pnpm\s+exec\s+|command\s+|exec\s+)+")
RUNNER = re.compile(
    r"^(?:\S*/)?(?:py\.?test\b|python[\d.]*(?:\s+-[A-Za-z]+)*\s+-m\s+(?:pytest|unittest)\b|"
    r"python[\d.]*(?:\s+-[A-Za-z]+)*\s+\S*test\w*\.py\b|jetos\s+(?:check|pre-push)\b|"
    r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test\b|bun\s+test\b|go\s+test\b|cargo\s+(?:test|nextest)\b|"
    r"(?:vitest|jest|mocha|tox|nox|rspec|phpunit|ctest)\b|deno\s+test\b|make\s+(?:test|check)\b|mix\s+test\b|"
    r"dotnet\s+test\b|gradlew?\s+test\b|mvn\s+test\b|swift\s+test\b)")
PASSED = re.compile(r"\b[1-9]\d*\s+(?:passed|passing|pass)\b", re.I)
UNITTEST_RAN = re.compile(r"^Ran [1-9]\d* tests? in\b", re.M)
UNITTEST_OK = re.compile(r"^OK\b", re.M)
LINE_OK = re.compile(r"^(?:ok\s+\S|PASS\b)", re.M)
FAILED = re.compile(r"^(?:FAILED|FAIL|--- FAIL|ERROR:)|test result: FAILED|\bno tests ran\b|^Ran 0 tests\b", re.M)


def _shell_words(command: str) -> str:
    """The command with heredoc bodies and quoted strings blanked, so text inside them never reads as a command."""
    command = HEREDOC_BODY.sub(lambda m: m.group(1), command)
    return QUOTED.sub(" Q ", command)


def bash_writes(command: str) -> list[tuple[int, str]]:
    """(position, path) of each source file a shell command plainly writes."""
    text = _shell_words(command)
    out = [(m.start(), m.group(1)) for m in REDIRECT.finditer(text)]
    out += [(m.start(), m.group(1)) for m in TEE.finditer(text)]
    for m in IN_PLACE.finditer(text):
        out += [(m.start(), w) for w in m.group(0).split()[1:]]
    return sorted((pos, path) for pos, path in out if path.lower().endswith(SOURCE_EXT))


def test_runs(command: str) -> list[int]:
    """The position of each test command in a shell command line."""
    text = _shell_words(command)
    found, start = [], 0
    for m in SEGMENT.finditer(text + "\n"):
        segment = text[start:m.start()]
        stripped = segment.lstrip()
        offset = start + len(segment) - len(stripped)
        wrapped = WRAPPERS.match(stripped)
        rest = stripped[wrapped.end():] if wrapped else stripped
        if RUNNER.match(rest):
            found.append(offset)
        start = m.end()
    return found


def test_passed(output: str) -> bool:
    """The output of a test command shows a pass and no failure."""
    if FAILED.search(output) or FAIL_COUNT.search(output):
        return False
    return bool(PASSED.search(output) or (UNITTEST_RAN.search(output) and UNITTEST_OK.search(output))
                or LINE_OK.search(output))


def scratch(path: str) -> bool:
    """A file in the temp folder: a throwaway probe script, not the work a test claim is about."""
    if not os.path.isabs(path):
        return False
    real = os.path.realpath(path)
    return any(real.startswith(os.path.realpath(root) + os.sep) for root in SCRATCH_ROOTS)


def code_edits(calls) -> list[tuple[tuple[int, int], str]]:
    """((call order, position), path) for each code edit of the turn, scratch files left out."""
    out = []
    for call in calls:
        if call.name in EDIT_TOOLS:
            path = edit_path(call.input)
            if path and is_code_path(path) and not (call.answered and call.error):
                out.append(((call.order, 0), path))
        elif call.name == "Bash" and isinstance(call.input.get("command"), str):
            out += [((call.order, pos), path) for pos, path in bash_writes(call.input["command"])]
    return [(key, path) for key, path in out if not scratch(path)]


def tested_after(calls, last_edit: tuple[int, int]) -> bool:
    """A test command ran after last_edit, came back without error, and its output shows a pass."""
    for call in calls:
        if call.name != "Bash" or not call.answered or call.error or not isinstance(call.input.get("command"), str):
            continue
        if any((call.order, pos) > last_edit for pos in test_runs(call.input["command"])) and test_passed(call.result):
            return True
    return False


def spawned_agent(calls) -> bool:
    return any(call.name in AGENT_TOOLS and call.answered for call in calls)


# ---- dedupe -------------------------------------------------------------------------------------------

def state_path() -> str:
    return os.path.join(state_dir(), "verification-gate.json")


def _blocked() -> list:
    try:
        with open(state_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _remember(fingerprints: list[str]) -> None:
    keep = (_blocked() + fingerprints)[-KEEP_BLOCKS:]
    os.makedirs(state_dir(), mode=0o700, exist_ok=True)
    tmp = state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(keep, f)
    os.replace(tmp, state_path())


def fingerprint(session: str, turn: str, claim: str) -> str:
    return hashlib.sha256(f"{session}|{turn}|{claim.lower()}".encode()).hexdigest()[:16]


# ---- the hook -----------------------------------------------------------------------------------------

def _pass(why: str, claim: str) -> None:
    log_event({"hook": "verification_gate.py", "event": "Stop", "action": "pass", "reason": f"{why}: {claim[:120]}"})


def block_reason(found: list[str], files: list[str]) -> str:
    said = "; ".join(f'"{c}"' for c in found[:2])
    shown = ", ".join(os.path.basename(f) for f in files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
    return (f"JetOS verification gate: you wrote {said}, but this turn changed code ({shown}) and no test command "
            "passed after the last change. Run the tests now and report the real result, or restate the claim "
            'honestly (for example: "edited, tests not run yet"). It reads the transcript\'s tool results, so only a '
            "passing run after the last edit, or an honest restatement, clears it.")


def check(event: dict):
    if event.get("stop_hook_active") is True:
        return None  # Claude Code's second pass after a block: never trap the session
    message = event.get("last_assistant_message")
    if not isinstance(message, str) or not message.strip():
        message = reply_format.last_reply(reply_format._entries(event.get("transcript_path")))
    found = claims(message)
    if not found:
        return None
    try:
        calls, turn = turn_tool_calls(event.get("transcript_path"))
    except TranscriptUnreadable as e:
        return context(f"JetOS verification gate couldn't run ({e}), so the claim \"{found[0][:100]}\" "
                       "wasn't checked against this turn's tool results.")
    if spawned_agent(calls):
        _pass("a sub-agent ran this turn", found[0])
        return None
    edits = code_edits(calls)
    if not edits:
        _pass("no code edit this turn", found[0])
        return None
    last = max(key for key, _ in edits)
    if tested_after(calls, last):
        _pass("a test passed after the last edit", found[0])
        return None
    session = str(event.get("session_id") or "unknown")
    seen = set(_blocked())
    fresh = [c for c in found if fingerprint(session, turn, c) not in seen]
    if not fresh:
        _pass("already blocked this turn", found[0])
        return None
    _remember([fingerprint(session, turn, c) for c in fresh])
    files = list(dict.fromkeys(path for _, path in sorted(edits)))
    return deny(block_reason(fresh, files))


if __name__ == "__main__":
    raise SystemExit(run(check, "Stop"))
