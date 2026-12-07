"""Tests for the post-edit SAST hook (PostToolUse on Edit, Write, MultiEdit).

The hook has no rules of its own. It runs semgrep, trufflehog and gitleaks, so the tests inject a fake runner
for the logic and put fake scanner scripts on PATH for the real-process tests. Nothing here needs a scanner
installed or network access.

"Past cases": the LifeOS telemetry for this hook (sast-scans.jsonl, 4,130 scans, 26 with findings, 15 rewrite
requests) holds counts and severities only. The cases reproduced here are the two shapes it recorded:
a HIGH finding on one file raised four times in a row in one session (rewrite requested twice, then only
reported), and a HIGH secret finding in a Markdown README (rewrite requested twice, then reported). Scanner
output samples are shaped like real semgrep, trufflehog and gitleaks output, with fake secrets.
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import post_tool_sast as s  # noqa: E402

FAKE_TOKEN = "gh" + "p_" + "x" * 36

SEMGREP_OUT = json.dumps({"version": "1.176.0", "results": [
    {"check_id": "javascript.browser.security.eval-detected.eval-detected", "path": "/p/a.js",
     "start": {"line": 1, "col": 11}, "extra": {"severity": "WARNING", "message": "Detected the use of eval().",
                                                "lines": "const x = eval(input);"}},
    {"check_id": "python.lang.security.audit.dangerous-system-call", "path": "/p/a.py",
     "start": {"line": 7}, "extra": {"severity": "ERROR", "message": "os.system with a variable"}},
    {"check_id": "generic.info", "path": "/p/a.py", "start": {"line": 9}, "extra": {"severity": "INFO", "message": "m"}},
    {"check_id": "generic.odd", "path": "/p/a.py", "start": {"line": 9}, "extra": {"message": "no severity"}}],
    "errors": []})
TRUFFLEHOG_OUT = "\n".join([
    json.dumps({"SourceMetadata": {"Data": {"Filesystem": {"file": "/p/a.py", "line": 3}}},
                "DetectorName": "Github", "Verified": True, "Raw": FAKE_TOKEN}),
    json.dumps({"SourceMetadata": {"Data": {"Filesystem": {"file": "/p/a.py", "line": 4}}},
                "DetectorName": "AWS", "Verified": False}),
    "not json at all", ""])
GITLEAKS_OUT = json.dumps([{"RuleID": "generic-api-key", "Description": "Detected a Generic API Key",
                            "File": "/p/README.md", "StartLine": 12, "Match": f"api_key = {FAKE_TOKEN}"}])


def finding(severity="HIGH", tool="gitleaks", rule="gitleaks.generic-api-key", line=3, message="Detected a secret"):
    return s.Finding(tool, severity, rule, message, "f", line)


class FakeRunner:
    """runner(tool, path) -> ScanResult, from {tool: ScanResult | Exception}; anything absent is installed and clean."""

    def __init__(self, **by_tool):
        self.by_tool, self.calls = by_tool, []

    def __call__(self, tool, path):
        self.calls.append((tool, path))
        r = self.by_tool.get(tool, s.ScanResult(tool))
        if isinstance(r, Exception):
            raise r
        return r


def only(tool, *findings):
    return FakeRunner(**{tool: s.ScanResult(tool, findings=list(findings))})


class StateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.repo)
        self.state = os.path.join(self.tmp.name, "state")
        os.environ["JETOS_STATE_DIR"] = self.state
        os.environ["JETOS_CONFIG_DIR"] = self.state

    def tearDown(self):
        os.environ.pop("JETOS_STATE_DIR", None)
        os.environ.pop("JETOS_CONFIG_DIR", None)
        self.tmp.cleanup()

    def make(self, rel, text="x = 1\n"):
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def event(self, path, session="sess-1", **extra):
        return {"session_id": session, "tool_name": "Write", "tool_input": {"file_path": path}, **extra}


class Parsers(unittest.TestCase):
    def test_semgrep_severity_mapping(self):
        got = s.parse_semgrep(SEMGREP_OUT, "/p/a.js")
        self.assertEqual([f.severity for f in got], ["MEDIUM", "HIGH", "LOW", "LOW"])
        self.assertEqual(got[0].rule_id, "javascript.browser.security.eval-detected.eval-detected")
        self.assertEqual((got[0].line, got[1].line), (1, 7))

    def test_semgrep_no_results(self):
        self.assertEqual(s.parse_semgrep('{"results": []}', "f"), [])

    def test_trufflehog_keeps_only_verified_live_secrets(self):
        got = s.parse_trufflehog(TRUFFLEHOG_OUT, "/p/a.py")
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0].severity, got[0].rule_id, got[0].line), ("CRITICAL", "trufflehog.Github", 3))
        self.assertNotIn(FAKE_TOKEN, got[0].message)

    def test_gitleaks_findings_are_high(self):
        got = s.parse_gitleaks(GITLEAKS_OUT, "f")
        self.assertEqual([(f.severity, f.rule_id, f.line) for f in got], [("HIGH", "gitleaks.generic-api-key", 12)])
        self.assertEqual(s.parse_gitleaks("[]", "f"), [])
        self.assertEqual(s.parse_gitleaks("  ", "f"), [])

    def test_unparseable_scanner_output_raises(self):
        for fn, text in ((s.parse_semgrep, "oops"), (s.parse_gitleaks, "{}"), (s.parse_gitleaks, "oops")):
            with self.assertRaises(ValueError):
                fn(text, "f")


class Severity(StateTest):
    def test_clean_file_is_silent(self):
        self.assertIsNone(s.check(self.event(self.make("a.py")), FakeRunner()))

    def test_high_and_critical_ask_for_a_rewrite(self):
        for sev in ("HIGH", "CRITICAL"):
            path = self.make(f"{sev}.py")
            d = s.check(self.event(path, session=sev), only("gitleaks", finding(sev, line=12)))
            self.assertEqual(d.action, "deny", sev)
            self.assertIn("ACTION: Rewrite this file", d.reason)
            self.assertIn("nosec: <rule_id>", d.reason)
            self.assertIn(f"{path}", d.reason)
            self.assertIn("gitleaks.generic-api-key at line 12", d.reason)

    def test_medium_low_and_info_only_report(self):
        for sev in ("MEDIUM", "LOW", "INFO"):
            path = self.make(f"{sev}.py")
            d = s.check(self.event(path, session=sev), only("semgrep", finding(sev, tool="semgrep", rule="r.x")))
            self.assertEqual(d.action, "context", sev)
            self.assertIn(f"[semgrep/{sev}] r.x", d.reason)
            self.assertNotIn("ACTION", d.reason)

    def test_mixed_findings_rewrite_message_lists_only_the_high_ones(self):
        path = self.make("a.py")
        runner = FakeRunner(semgrep=s.ScanResult("semgrep", findings=[finding("MEDIUM", "semgrep", "r.med")]),
                            gitleaks=s.ScanResult("gitleaks", findings=[finding("HIGH", rule="gitleaks.hi")]))
        d = s.check(self.event(path), runner)
        self.assertEqual(d.action, "deny")
        self.assertIn("gitleaks.hi", d.reason)
        self.assertNotIn("r.med", d.reason)

    def test_all_three_scanners_run_on_the_file(self):
        path = self.make("a.py")
        runner = FakeRunner()
        s.check(self.event(path), runner)
        self.assertEqual(sorted(t for t, _ in runner.calls), ["gitleaks", "semgrep", "trufflehog"])
        self.assertTrue(all(p == path for _, p in runner.calls))

    def test_long_messages_are_truncated(self):
        path = self.make("a.py")
        d = s.check(self.event(path), only("gitleaks", finding(message="m" * 1000)))
        self.assertLess(len(d.reason), 700)


class RewriteLoopIsBounded(StateTest):
    def test_same_file_raised_four_times_in_a_session(self):
        # telemetry session "loop...": regenerated true, true, false, false for one file with one HIGH finding
        path = self.make("sast-test-vuln.js")
        actions = [s.check(self.event(path, session="loop19248"), only("semgrep", finding(tool="semgrep"))).action
                   for _ in range(4)]
        self.assertEqual(actions, ["deny", "deny", "context", "context"])

    def test_after_the_limit_it_says_so(self):
        path = self.make("a.py")
        for _ in range(2):
            s.check(self.event(path), only("gitleaks", finding()))
        d = s.check(self.event(path), only("gitleaks", finding()))
        self.assertIn("surface to user", d.reason)
        self.assertIn("gitleaks.generic-api-key", d.reason)

    def test_secret_in_a_markdown_readme(self):
        # telemetry 2026-05-13: HIGH on a host README.md, rewrite requested twice then reported
        path = self.make("host_vars/app/README.md", f"api_key = {FAKE_TOKEN}\n")
        runner = lambda: only("gitleaks", finding(rule="gitleaks.generic-api-key", line=1))  # noqa: E731
        actions = [s.check(self.event(path, session="readme"), runner()).action for _ in range(3)]
        self.assertEqual(actions, ["deny", "deny", "context"])

    def test_the_count_is_per_file_and_per_session(self):
        a, b = self.make("a.py"), self.make("b.py")
        for _ in range(2):
            s.check(self.event(a, session="one"), only("gitleaks", finding()))
        self.assertEqual(s.check(self.event(a, session="one"), only("gitleaks", finding())).action, "context")
        self.assertEqual(s.check(self.event(b, session="one"), only("gitleaks", finding())).action, "deny")
        self.assertEqual(s.check(self.event(a, session="two"), only("gitleaks", finding())).action, "deny")

    def test_only_rewrite_requests_use_up_the_budget(self):
        path = self.make("a.py")
        for _ in range(5):
            s.check(self.event(path), only("semgrep", finding("MEDIUM", "semgrep")))
        self.assertEqual(s.check(self.event(path), only("gitleaks", finding())).action, "deny")

    def test_corrupt_counter_raises_rather_than_looping_forever(self):
        os.makedirs(self.state)
        with open(os.path.join(self.state, "sast-regen-sess-1.json"), "w") as f:
            f.write("{nope")
        with self.assertRaises(ValueError):
            s.check(self.event(self.make("a.py")), only("gitleaks", finding()))

    def test_session_id_cannot_escape_the_state_dir(self):
        path = self.make("a.py")
        s.check(self.event(path, session="../../escape"), only("gitleaks", finding()))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "escape")))
        self.assertTrue(any(n.startswith("sast-regen-") for n in os.listdir(self.state)))


class ScannersThatDidNotRun(StateTest):
    NOT_INSTALLED = {t: s.ScanResult(t, available=False) for t in s.TOOLS}

    def test_no_scanner_installed_is_reported_once_per_session(self):
        path = self.make("a.py")
        d = s.check(self.event(path), FakeRunner(**self.NOT_INSTALLED))
        self.assertEqual(d.action, "context")
        self.assertIn("SAST did not run: semgrep, trufflehog, gitleaks not installed", d.reason)
        self.assertIn("brew install", d.reason)
        self.assertIsNone(s.check(self.event(path), FakeRunner(**self.NOT_INSTALLED)))
        self.assertEqual(s.check(self.event(path, session="other"), FakeRunner(**self.NOT_INSTALLED)).action, "context")

    def test_one_missing_scanner_is_named_and_the_others_still_report(self):
        path = self.make("a.py")
        runner = FakeRunner(trufflehog=s.ScanResult("trufflehog", available=False),
                            semgrep=s.ScanResult("semgrep", findings=[finding("MEDIUM", "semgrep", "r.m")]))
        d = s.check(self.event(path), runner)
        self.assertIn("r.m", d.reason)
        self.assertIn("SAST ran without: trufflehog not installed", d.reason)

    def test_a_scanner_that_errors_is_reported_every_time(self):
        path = self.make("a.py")
        for _ in range(3):
            d = s.check(self.event(path), FakeRunner(semgrep=s.ScanResult("semgrep", error="timed out after 12s")))
            self.assertEqual(d.action, "context")
            self.assertIn("SAST scanner semgrep failed", d.reason)
            self.assertIn("timed out after 12s", d.reason)

    def test_a_scanner_that_crashes_is_reported_not_swallowed(self):
        d = s.check(self.event(self.make("a.py")), FakeRunner(gitleaks=RuntimeError("boom")))
        self.assertIn("SAST scanner gitleaks failed", d.reason)
        self.assertIn("RuntimeError", d.reason)

    def test_findings_still_block_when_another_scanner_failed(self):
        runner = FakeRunner(semgrep=s.ScanResult("semgrep", error="exit 2"),
                            gitleaks=s.ScanResult("gitleaks", findings=[finding()]))
        d = s.check(self.event(self.make("a.py")), runner)
        self.assertEqual(d.action, "deny")
        self.assertIn("SAST scanner semgrep failed", d.reason)


class WhatIsSkipped(StateTest):
    def assert_skipped(self, event):
        runner = only("gitleaks", finding())
        self.assertIsNone(s.check(event, runner))
        self.assertEqual(runner.calls, [])

    def test_vendored_generated_and_lock_files(self):
        for rel in ("node_modules/x/index.js", ".venv/lib/a.py", "venv/a.py", "dist/a.js", "build/a.js",
                    ".next/a.js", "yarn.lock", "static/app.min.js", "static/app.min.css"):
            self.assert_skipped(self.event(self.make(rel)))

    def test_nothing_to_scan(self):
        self.assert_skipped(self.event(os.path.join(self.repo, "gone.py")))
        self.assert_skipped(self.event(self.repo))
        self.assert_skipped({"session_id": "s", "tool_name": "Write", "tool_input": {}})
        self.assert_skipped({"session_id": "s", "tool_name": "Write"})
        self.assert_skipped(self.event(""))

    def test_relative_path_resolves_against_cwd(self):
        self.make("rel.py")
        runner = only("gitleaks", finding())
        d = s.check({"session_id": "s", "tool_input": {"file_path": "rel.py"}, "cwd": self.repo}, runner)
        self.assertEqual(d.action, "deny")

    def test_gitignored_files(self):
        os.makedirs(os.path.join(self.repo, ".git"))
        with open(os.path.join(self.repo, ".gitignore"), "w") as f:
            f.write("# comment\nsecrets/\n*.local\n/only-root.py\n!keep.local\n")
        for rel in ("secrets/a.py", "a/secrets/b.py", "x.local", "only-root.py"):
            self.assert_skipped(self.event(self.make(rel)))
        runner = only("gitleaks", finding())
        self.assertEqual(s.check(self.event(self.make("sub/only-root.py")), runner).action, "deny")
        self.assertEqual(s.check(self.event(self.make("main.py"), session="b"), only("gitleaks", finding())).action, "deny")

    def test_project_sast_ignore_globs(self):
        os.makedirs(os.path.join(self.repo, ".git"))
        os.makedirs(os.path.join(self.repo, ".claude", "security"))
        with open(os.path.join(self.repo, ".claude", "security", "sast-ignore"), "w") as f:
            f.write("# generated\ngenerated/**\n*.snap\n")
        for rel in ("generated/deep/a.py", "a/b.snap"):
            self.assert_skipped(self.event(self.make(rel)))
        self.assertEqual(s.check(self.event(self.make("real.py")), only("gitleaks", finding())).action, "deny")

    def test_project_sast_ignore_yaml_files_and_rules(self):
        os.makedirs(os.path.join(self.repo, ".git"))
        os.makedirs(os.path.join(self.repo, ".claude", "security"))
        with open(os.path.join(self.repo, ".claude", "security", "sast-ignore.yaml"), "w") as f:
            f.write("ignore_files:\n  - \"docs/**\"\nignore_rules:\n  - gitleaks.generic-api-key\n  - 'r.noisy'\n")
        self.assert_skipped(self.event(self.make("docs/a.md")))
        runner = FakeRunner(gitleaks=s.ScanResult("gitleaks", findings=[finding(rule="gitleaks.generic-api-key")]),
                            semgrep=s.ScanResult("semgrep", findings=[finding("HIGH", "semgrep", "r.noisy"),
                                                                       finding("MEDIUM", "semgrep", "r.kept")]))
        d = s.check(self.event(self.make("src/a.py")), runner)
        self.assertEqual(d.action, "context")
        self.assertIn("r.kept", d.reason)
        self.assertNotIn("noisy", d.reason)
        self.assertNotIn("generic-api-key", d.reason)

    def test_ignore_yaml_parser(self):
        got = s.parse_ignore_yaml("# c\nignore_files:\n  - a/**\n  - \"b\"\nignore_rules:\n  - 'x.y'\nother:\n  - z\n")
        self.assertEqual(got, {"ignore_files": ["a/**", "b"], "ignore_rules": ["x.y", "z"]})


class DefaultRunnerWithFakeScanners(StateTest):
    """default_runner against fake scanner executables on PATH."""

    def bin_dir(self, **scripts):
        d = os.path.join(self.tmp.name, "bin")
        os.makedirs(d, exist_ok=True)
        for name, body in scripts.items():
            p = os.path.join(d, name)
            with open(p, "w") as f:
                f.write("#!/bin/sh\n" + body)
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        return d

    def with_path(self, d, fn):
        old = os.environ["PATH"]
        os.environ["PATH"] = d
        try:
            return fn()
        finally:
            os.environ["PATH"] = old

    def test_installed_scanners_are_parsed(self):
        path = self.make("a.py")
        gitleaks = ('while [ $# -gt 0 ]; do [ "$1" = "--report-path" ] && out="$2"; shift; done\n'
                    f"printf '%s' '{GITLEAKS_OUT}' > \"$out\"\n")
        d = self.bin_dir(semgrep=f"printf '%s' '{SEMGREP_OUT}'\n", trufflehog=f"printf '%s\\n' '{TRUFFLEHOG_OUT}'\n",
                         gitleaks=gitleaks)
        got = {t: self.with_path(d, lambda t=t: s.default_runner(t, path)) for t in s.TOOLS}
        self.assertEqual(len(got["semgrep"].findings), 4)
        self.assertEqual(len(got["trufflehog"].findings), 1)
        self.assertEqual(len(got["gitleaks"].findings), 1)
        self.assertTrue(all(r.available and r.error is None for r in got.values()))

    def test_not_installed(self):
        r = self.with_path(self.bin_dir(), lambda: s.default_runner("semgrep", self.make("a.py")))
        self.assertFalse(r.available)

    def test_failures_become_errors(self):
        path = self.make("a.py")
        d = self.bin_dir(semgrep="echo 'Cannot create auto config' >&2\nexit 2\n", trufflehog="echo x >&2\nexit 1\n",
                         gitleaks="exit 0\n")
        sem = self.with_path(d, lambda: s.default_runner("semgrep", path))
        self.assertIn("exit 2", sem.error)
        self.assertIn("Cannot create auto config", sem.error)
        self.assertIn("exit 1", self.with_path(d, lambda: s.default_runner("trufflehog", path)).error)
        self.assertIn("no report", self.with_path(d, lambda: s.default_runner("gitleaks", path)).error)

    def test_garbage_output_becomes_an_error(self):
        d = self.bin_dir(semgrep="echo 'not json'\n")
        r = self.with_path(d, lambda: s.default_runner("semgrep", self.make("a.py")))
        self.assertIn("JSONDecodeError", r.error)

    def test_timeout_becomes_an_error(self):
        old = s.TOOL_TIMEOUT_S
        s.TOOL_TIMEOUT_S = 0.3
        try:
            r = self.with_path(self.bin_dir(trufflehog="while :; do :; done\n"), lambda: s.default_runner("trufflehog", self.make("a.py")))
        finally:
            s.TOOL_TIMEOUT_S = old
        self.assertIn("timed out", r.error)


class RealHookProcess(StateTest):
    """The script as Claude Code runs it: event JSON on stdin, decision JSON on stdout, PATH holding fake scanners."""

    def run_hook(self, event, scripts, raw_stdin=None):
        bindir = os.path.join(self.tmp.name, "bin")
        os.makedirs(bindir, exist_ok=True)
        for name, body in scripts.items():
            p = os.path.join(bindir, name)
            with open(p, "w") as f:
                f.write("#!/bin/sh\n" + body)
            os.chmod(p, 0o755)
        env = {**os.environ, "PATH": bindir, "JETOS_STATE_DIR": self.state, "JETOS_CONFIG_DIR": self.state}
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "post_tool_sast.py")],
                           input=raw_stdin if raw_stdin is not None else json.dumps(event),
                           capture_output=True, text=True, env=env, timeout=20, cwd=self.repo)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout else None

    def test_high_finding_asks_claude_to_rewrite(self):
        path = self.make("a.js", "const x = eval(input);\n")
        high = json.dumps({"results": [{"check_id": "js.eval", "path": path, "start": {"line": 1},
                                        "extra": {"severity": "ERROR", "message": "eval is dangerous"}}]})
        out = self.run_hook(self.event(path), {"semgrep": f"printf '%s' '{high}'\n"})
        self.assertEqual(out["decision"], "block")
        self.assertIn("ACTION: Rewrite this file", out["reason"])
        self.assertIn("js.eval at line 1", out["reason"])
        self.assertIn("SAST ran without: trufflehog, gitleaks not installed", out["reason"])

    def test_medium_finding_is_added_as_context(self):
        path = self.make("a.js")
        med = json.dumps({"results": [{"check_id": "js.warn", "path": path, "start": {"line": 2},
                                       "extra": {"severity": "WARNING", "message": "careful"}}]})
        out = self.run_hook(self.event(path), {"semgrep": f"printf '%s' '{med}'\n", "trufflehog": "exit 0\n",
                                               "gitleaks": 'while [ $# -gt 0 ]; do [ "$1" = "--report-path" ] && echo "[]" > "$2"; shift; done\n'})
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PostToolUse")
        self.assertIn("[semgrep/MEDIUM] js.warn at line 2", hso["additionalContext"])
        self.assertNotIn("decision", out)

    def test_no_scanners_installed_says_so_once(self):
        path = self.make("a.py")
        out = self.run_hook(self.event(path), {})
        self.assertIn("SAST did not run", out["hookSpecificOutput"]["additionalContext"])
        self.assertIsNone(self.run_hook(self.event(path), {}))

    def test_scanner_failure_is_reported(self):
        path = self.make("a.py")
        ok = {"trufflehog": "exit 0\n", "gitleaks": 'while [ $# -gt 0 ]; do [ "$1" = "--report-path" ] && echo "[]" > "$2"; shift; done\n'}
        out = self.run_hook(self.event(path), {"semgrep": "echo 'rules fetch failed' >&2\nexit 2\n", **ok})
        text = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("SAST scanner semgrep failed", text)
        self.assertIn("rules fetch failed", text)

    def test_unreadable_event_reports_without_blocking(self):
        out = self.run_hook(None, {}, raw_stdin="{not json")
        self.assertNotIn("decision", out)
        self.assertIn("check did not run", out["hookSpecificOutput"]["additionalContext"])

    def test_corrupt_counter_reports_without_blocking(self):
        path = self.make("a.py")
        os.makedirs(self.state, exist_ok=True)
        with open(os.path.join(self.state, "sast-regen-sess-1.json"), "w") as f:
            f.write("{nope")
        high = json.dumps({"results": [{"check_id": "r", "path": path, "start": {"line": 1},
                                        "extra": {"severity": "ERROR", "message": "m"}}]})
        out = self.run_hook(self.event(path), {"semgrep": f"printf '%s' '{high}'\n"})
        self.assertNotIn("decision", out)
        self.assertIn("check did not run", out["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__":
    unittest.main()
