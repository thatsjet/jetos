"""Runs SAST scanners on the file Claude just wrote or edited and tells Claude what they found (PostToolUse).

Ported from claude_secure_coder's PostToolUseSAST (LifeOS hooks/csc). It has no rules of its own: it runs
external scanners on the one file, in parallel, and reports. The scanners are semgrep (code patterns),
trufflehog (verified live secrets) and gitleaks (secret patterns).

  * HIGH or CRITICAL findings -> deny(): a blocking reason telling Claude to rewrite the file or justify each
    finding inline with `# nosec: <rule_id>`. At most 2 times per file per session, then the same findings
    are only reported.
  * MEDIUM, LOW and INFO findings, and the "max rewrites reached" report -> context().
  * A scanner that isn't installed is reported once per session; one that times out or errors is reported
    every time. Nothing passes silently because a scanner didn't run.

Severity mapping: semgrep ERROR=HIGH, WARNING=MEDIUM, anything else LOW; trufflehog verified=CRITICAL;
gitleaks=HIGH. The scanners are behind a runner, `runner(tool, abs_path) -> ScanResult`, so tests inject fakes.

Skips: node_modules, venv, dist, build, .git, lock and minified files, anything .gitignored, and anything
listed in <repo>/.claude/security/sast-ignore (globs) or sast-ignore.yaml (ignore_files, ignore_rules).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from jetos_hook import context, deny, run, state_dir  # noqa: E402

TOOLS = ("semgrep", "trufflehog", "gitleaks")
TOOL_TIMEOUT_S = 12
MAX_REGEN_PER_FILE = 2
HIGH = ("CRITICAL", "HIGH")
# The LifeOS hook used `--config auto`, which semgrep refuses together with `--metrics=off`, so semgrep never
# produced a finding there. p/default works with metrics off.
SEMGREP_CONFIG = os.environ.get("JETOS_SEMGREP_CONFIG", "p/default")
INSTALL_HINT = "brew install semgrep trufflehog gitleaks"
SKIP_RES = [re.compile(p) for p in (
    r"(^|/)node_modules(/|$)", r"(^|/)\.venv(/|$)", r"(^|/)venv(/|$)", r"(^|/)dist(/|$)", r"(^|/)build(/|$)",
    r"(^|/)\.next(/|$)", r"(^|/)\.git(/|$)", r"\.lock$", r"\.min\.js$", r"\.min\.css$")]


@dataclass
class Finding:
    tool: str
    severity: str
    rule_id: str
    message: str
    file: str
    line: int


@dataclass
class ScanResult:
    tool: str
    available: bool = True
    findings: list[Finding] = field(default_factory=list)
    error: str | None = None


# ---------- scanner output parsers (pure) ----------

def parse_semgrep(stdout: str, file: str) -> list[Finding]:
    out = []
    for it in json.loads(stdout).get("results") or []:
        extra = it.get("extra") or {}
        sev = {"ERROR": "HIGH", "WARNING": "MEDIUM"}.get(str(extra.get("severity", "")).upper(), "LOW")
        out.append(Finding("semgrep", sev, it.get("check_id") or "semgrep.unknown", extra.get("message") or "(no message)",
                           it.get("path") or file, (it.get("start") or {}).get("line") or 0))
    return out


def parse_trufflehog(stdout: str, file: str) -> list[Finding]:
    out = []
    for raw in stdout.splitlines():
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(obj, dict) or obj.get("Verified") is not True:
            continue
        name = obj.get("DetectorName") or "unknown"
        fs = (((obj.get("SourceMetadata") or {}).get("Data") or {}).get("Filesystem")) or {}
        out.append(Finding("trufflehog", "CRITICAL", f"trufflehog.{name}", f"Verified live secret detected ({name}).",
                           fs.get("file") or file, fs.get("line") or 0))
    return out


def parse_gitleaks(report: str, file: str) -> list[Finding]:
    if not report.strip():
        return []
    parsed = json.loads(report)
    if not isinstance(parsed, list):
        raise ValueError("gitleaks report is not a list")
    return [Finding("gitleaks", "HIGH", f"gitleaks.{it.get('RuleID') or 'unknown'}",
                    it.get("Description") or "Potential secret detected by gitleaks.",
                    it.get("File") or file, it.get("StartLine") or 0) for it in parsed]


# ---------- real scanner runner ----------

def _tail(text: str) -> str:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return lines[-1][:200] if lines else "no output"


def _exec(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=TOOL_TIMEOUT_S, stdin=subprocess.DEVNULL,
                          env={**os.environ, "NO_COLOR": "1"})


def default_runner(tool: str, path: str) -> ScanResult:
    exe = shutil.which(tool)
    if exe is None:
        return ScanResult(tool, available=False)
    try:
        if tool == "semgrep":
            p = _exec([exe, "--config", SEMGREP_CONFIG, "--json", "--quiet", "--timeout", str(TOOL_TIMEOUT_S),
                       "--metrics=off", path])
            if not p.stdout.strip():
                if p.returncode:
                    return ScanResult(tool, error=f"no output (exit {p.returncode}: {_tail(p.stderr)})")
                return ScanResult(tool)
            return ScanResult(tool, findings=parse_semgrep(p.stdout, path))
        if tool == "trufflehog":
            p = _exec([exe, "filesystem", "--no-update", "--json", "--only-verified", "--no-fail", path])
            if p.returncode:
                return ScanResult(tool, error=f"exit {p.returncode}: {_tail(p.stderr)}")
            return ScanResult(tool, findings=parse_trufflehog(p.stdout, path))
        with tempfile.TemporaryDirectory() as tmp:
            report = os.path.join(tmp, "report.json")
            p = _exec([exe, "detect", "--source", path, "--no-banner", "--report-format", "json",
                       "--report-path", report, "--no-git", "--exit-code", "0"])
            if not os.path.exists(report):
                return ScanResult(tool, error=f"wrote no report (exit {p.returncode}: {_tail(p.stderr)})")
            with open(report, encoding="utf-8") as f:
                return ScanResult(tool, findings=parse_gitleaks(f.read(), path))
    except subprocess.TimeoutExpired:
        return ScanResult(tool, error=f"timed out after {TOOL_TIMEOUT_S}s")
    except (OSError, ValueError) as e:
        return ScanResult(tool, error=f"{type(e).__name__}: {str(e)[:150]}")


# ---------- path skipping and ignore files ----------

def find_repo_root(path: str) -> str | None:
    cur = os.path.dirname(path)
    for _ in range(64):
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def glob_to_regex(glob: str, anchored: bool) -> re.Pattern:
    out, i = "", 0
    while i < len(glob):
        ch = glob[i]
        if ch == "*":
            if glob[i + 1:i + 2] == "*":
                out += ".*"
                i += 1
                if glob[i + 1:i + 2] == "/":
                    i += 1
            else:
                out += "[^/]*"
        elif ch == "?":
            out += "[^/]"
        elif ch in ".+^$(){}|[]\\":
            out += "\\" + ch
        else:
            out += ch
        i += 1
    return re.compile(("^" if anchored else "(^|/)") + out + "($|/)")


def _patterns(path: str) -> list[str]:
    with open(path, encoding="utf-8") as f:
        return [ln.strip() for ln in f.read().split("\n") if ln.strip() and not ln.strip().startswith("#")]


def _rel(root: str, path: str) -> str:
    return os.path.relpath(path, root).replace(os.sep, "/")


def gitignored(path: str) -> bool:
    root = find_repo_root(path)
    gi = os.path.join(root, ".gitignore") if root else None
    if not gi or not os.path.exists(gi):
        return False
    rel = _rel(root, path)
    for pat in _patterns(gi):
        if pat.startswith("!"):
            continue
        anchored = pat.startswith("/")
        pat = pat[1:] if anchored else pat
        pat = pat[:-1] if pat.endswith("/") else pat
        # unlike the TypeScript original, a pattern anchored with a leading "/" does not also match a bare path segment
        if glob_to_regex(pat, anchored).search(rel) or (not anchored and "/" not in pat and pat in rel.split("/")):
            return True
    return False


def parse_ignore_yaml(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"ignore_files": [], "ignore_rules": []}
    current = None
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if not line.strip() or line.strip().startswith("#"):
            continue
        top = re.match(r"^(ignore_files|ignore_rules)\s*:\s*$", line)
        if top:
            current = top.group(1)
            continue
        item = re.match(r"^\s*-\s*(.+?)\s*$", line)
        if item and current:
            v = item.group(1)
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[current].append(v)
    return out


def load_project_ignore(path: str) -> dict[str, list[str]] | None:
    root = find_repo_root(path)
    cfg = os.path.join(root, ".claude", "security", "sast-ignore.yaml") if root else None
    if not cfg or not os.path.exists(cfg):
        return None
    with open(cfg, encoding="utf-8") as f:
        return parse_ignore_yaml(f.read())


def ignored_by_project(path: str, cfg: dict[str, list[str]] | None) -> bool:
    root = find_repo_root(path)
    if not root:
        return False
    rel = _rel(root, path)
    plain = os.path.join(root, ".claude", "security", "sast-ignore")
    if os.path.exists(plain) and any(glob_to_regex(p, False).search(rel) for p in _patterns(plain)):
        return True
    return bool(cfg) and any(glob_to_regex(g, False).search(rel) for g in cfg["ignore_files"])


# ---------- per-session state ----------

def _session_file(prefix: str, session: str) -> str:
    return os.path.join(state_dir(), f"{prefix}-{re.sub(r'[^A-Za-z0-9_.-]', '_', session)}")


def load_regen(session: str) -> dict[str, int]:
    path = _session_file("sast-regen", session) + ".json"
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        state = json.load(f)  # a corrupt counter raises: better a loud failure than an unbounded rewrite loop
    if not isinstance(state, dict):
        raise ValueError("sast regen state is not an object")
    return state


def save_regen(session: str, state: dict[str, int]) -> None:
    path = _session_file("sast-regen", session) + ".json"
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f)


def first_time_this_session(session: str) -> bool:
    path = _session_file("sast-advised", session)
    if os.path.exists(path):
        return False
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("1")
    return True


# ---------- messages ----------

def truncate(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


def rewrite_message(path: str, findings: list[Finding]) -> str:
    high = [f for f in findings if f.severity in HIGH]
    lines = [f"SHIFT-LEFT SAST: {len(high)} high-severity finding(s) in {path}:"]
    lines += [f"  - [{f.tool}] {f.rule_id} at line {f.line}: {truncate(f.message, 240)}" for f in high]
    lines.append("ACTION: Rewrite this file to fix these findings before continuing. Each finding must be addressed "
                 "(or explicitly justified inline as a comment with `// nosec: <rule_id> - <reason>` or "
                 "`# nosec: <rule_id> - <reason>`).")
    return "\n".join(lines)


def advisory_message(path: str, findings: list[Finding], maxed_out: bool) -> str:
    lines = [f"SAST advisory for {path}: {len(findings)} finding(s):"]
    lines += [f"  - [{f.tool}/{f.severity}] {f.rule_id} at line {f.line}: {truncate(f.message, 240)}" for f in findings]
    if maxed_out:
        lines.append("Max rewrite iterations reached for this file; surface to user.")
    return "\n".join(lines)


def scan_all(runner, path: str) -> list[ScanResult]:
    def one(tool: str) -> ScanResult:
        try:
            return runner(tool, path)
        except Exception as e:  # a crashed scanner is reported, not swallowed
            return ScanResult(tool, error=f"{type(e).__name__}: {str(e)[:150]}")
    with ThreadPoolExecutor(max_workers=len(TOOLS)) as pool:
        return list(pool.map(one, TOOLS))


def check(event: dict, runner=None):
    tool_input = event.get("tool_input")
    file_path = tool_input.get("file_path") if isinstance(tool_input, dict) else None
    if not isinstance(file_path, str) or not file_path:
        return None
    path = file_path if os.path.isabs(file_path) else os.path.join(event.get("cwd") or os.getcwd(), file_path)
    if not os.path.isfile(path) or any(rx.search(path) for rx in SKIP_RES):
        return None
    cfg = load_project_ignore(path)
    if gitignored(path) or ignored_by_project(path, cfg):
        return None

    session = str(event.get("session_id") or "unknown")
    results = scan_all(runner or default_runner, path)
    findings = [f for r in results for f in r.findings]
    if cfg and cfg["ignore_rules"]:
        findings = [f for f in findings if f.rule_id not in set(cfg["ignore_rules"])]

    notes = [f"SAST scanner {r.tool} failed on {path}: {r.error}. Its findings are missing." for r in results if r.error]
    missing = [r.tool for r in results if not r.available]
    if missing and first_time_this_session(session):
        what = "SAST did not run" if len(missing) == len(TOOLS) else "SAST ran without"
        notes.append(f"{what}: {', '.join(missing)} not installed. Install: {INSTALL_HINT}")

    high = any(f.severity in HIGH for f in findings)
    regen = load_regen(session)
    count = regen.get(path, 0)
    if high and count < MAX_REGEN_PER_FILE:
        regen[path] = count + 1
        save_regen(session, regen)
        return deny("\n".join([rewrite_message(path, findings), *notes]))
    body = advisory_message(path, findings, maxed_out=high) if findings else None
    text = "\n".join(([body] if body else []) + notes)
    return context(text) if text else None


if __name__ == "__main__":
    raise SystemExit(run(check, "PostToolUse"))
