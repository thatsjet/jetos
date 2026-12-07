"""Tests for the vulnerable-pattern guard (PreToolUse on Edit, Write, MultiEdit).

No real secret appears in this file. Every fake credential is assembled at run time from fragments so that
neither this file nor a secret scanner reading it sees a whole token; the fakes are obviously fake (runs of
"x" or "A") but still match the rule patterns.

"Past cases": the LifeOS telemetry for this hook (vulnpattern-scans.jsonl) holds counts only, never findings,
so real payloads can't be mined. What it does hold: 9,225 scans, 66 with findings, 27 denials, in python, bash,
typescript and "generic" (Markdown, config) files. The cases here are the claude_secure_coder project's own
smoke fixtures (vulnerable-py, vulnerable-ts, safe-py, secrets-fixture), reproduced with fake keys, whose
findings were also run through the TypeScript matcher and compared finding by finding.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import vuln_pattern as v  # noqa: E402


def fakes() -> dict:
    """rule_id -> a fake credential that matches that deny rule."""
    x = "x" * 64
    pem = lambda kind: "-----BEGIN " + kind + "-----"  # noqa: E731
    return {
        "anthropic_api_key": "sk-" + "ant-api03-" + x[:40],
        "openai_api_key_legacy": "sk-" + "A" * 48,
        "openai_project_key": "sk-" + "proj-" + x[:44],
        "openai_org_key": "sk-" + "org-" + x[:24],
        "aws_access_key": "AK" + "IA" + "IOSFODNN7EXAMPLE",
        "aws_session_key": "AS" + "IA" + "IOSFODNN7EXAMPLE",
        "aws_secret_access_key": 'aws_secret_' + 'access_key = "' + "A" * 40 + '"',
        "stripe_live_key": "sk_" + "live_" + x[:26],
        "stripe_test_key": "sk_" + "test_" + x[:26],
        "stripe_restricted_key": "rk_" + "live_" + x[:26],
        "stripe_webhook_secret": "wh" + "sec_" + x[:34],
        "github_pat_classic": "gh" + "p_" + x[:38],
        "github_pat_finegrained": "github_" + "pat_" + x[:62],
        "github_oauth_token": "gh" + "o_" + x[:38],
        "github_user_to_server_token": "gh" + "u_" + x[:38],
        "github_server_to_server_token": "gh" + "s_" + x[:38],
        "github_refresh_token": "gh" + "r_" + x[:38],
        "slack_bot_token": "xo" + "xb-" + "1" * 11 + "-" + "2" * 11 + "-" + "a" * 24,
        "slack_user_token": "xo" + "xp-" + "1" * 11 + "-" + "2" * 11 + "-" + "3" * 11 + "-" + "a" * 24,
        "slack_app_token": "xa" + "pp-1-A1B2C3-1234-" + "a" * 16,
        "slack_refresh_token": "xo" + "xe-1-2-" + "a" * 16,
        "private_key_block_rsa": pem("RSA PRIVATE KEY"),
        "private_key_block_ec": pem("EC PRIVATE KEY"),
        "private_key_block_dsa": pem("DSA PRIVATE KEY"),
        "private_key_block_openssh": pem("OPENSSH PRIVATE KEY"),
        "private_key_block_pgp": pem("PGP PRIVATE KEY BLOCK"),
        "private_key_block_generic": pem("PRIVATE KEY"),
        "db_url_postgres": "post" + "gres://admin:hunter2@db.example.com:5432/app",
        "db_url_mysql": "my" + "sql://admin:hunter2@db.example.com/app",
        "db_url_mongodb": "mongo" + "db+srv://admin:hunter2@cluster.example.com/app",
        "jwt_signing_secret_literal": 'jwt_secret = "' + "x" * 20 + '"',
    }


def write(path, content):
    return {"tool_name": "Write", "tool_input": {"file_path": path, "content": content}}


def decide(path, content):
    return v.check(write(path, content))


def rule_ids(path, content):
    return {f["rule_id"] for f in v.scan(path, content, v.load_rules())}


class Secrets(unittest.TestCase):
    def test_every_deny_rule_blocks_its_fake(self):
        deny_rules = [r["id"] for r in v.load_rules()["secrets"] if r["action"] == "deny"]
        self.assertEqual(sorted(deny_rules), sorted(fakes()), "a deny rule has no fake, or a fake has no rule")
        for rule_id, fake in fakes().items():
            d = decide("/proj/app/config.py", f"VALUE = '{fake}'\n")
            self.assertIsNotNone(d, rule_id)
            self.assertEqual(d.action, "deny", rule_id)
            self.assertIn(rule_id, d.reason)

    def test_reason_never_contains_the_secret(self):
        for rule_id, fake in fakes().items():
            d = decide("/proj/app/config.py", f"VALUE = '{fake}'\n")
            self.assertNotIn(fake, d.reason, rule_id)
            self.assertIn("[REDACTED:" + rule_id + "]", d.reason)

    def test_blocks_in_markdown_and_config_not_just_code(self):
        # telemetry: most denials were in "generic" files (docs, config)
        key = fakes()["github_pat_classic"]
        for path in ("/proj/README.md", "/proj/host_vars/app.yml", "/proj/.env.production"):
            self.assertEqual(decide(path, f"token: {key}\n").action, "deny", path)

    def test_low_confidence_secrets_only_advise(self):
        pk = "pk_" + "live_" + "x" * 26
        d = decide("/proj/site.ts", f"const k = '{pk}';\n")
        self.assertEqual(d.action, "context")
        pw = 'password = "' + "hunter2hunter2" + '"'
        d = decide("/proj/app.py", pw + "\n")
        self.assertEqual(d.action, "context")
        self.assertIn("generic_password_assignment", d.reason)

    def test_aws_secret_and_jwt_rules_are_live(self):
        # these use (?i); the TypeScript regex engine rejected them, so in LifeOS they never ran
        self.assertIn("aws_secret_access_key", rule_ids("/p/a.py", fakes()["aws_secret_access_key"]))
        self.assertIn("jwt_signing_secret_literal", rule_ids("/p/a.py", fakes()["jwt_signing_secret_literal"]))


class TestPathsAndNosec(unittest.TestCase):
    def test_test_and_fixture_paths_downgrade_secret_denials_to_advice(self):
        key = fakes()["anthropic_api_key"]
        for path in ("/proj/tests/test_auth.py", "/proj/tests/fixtures/secrets.ts", "/proj/src/auth.test.ts",
                     "/proj/src/auth.spec.js", "/proj/src/test_auth.py", "/proj/src/auth_test.go",
                     "/proj/__tests__/a.ts", "/proj/fixture/a.json"):
            d = decide(path, f"const K = '{key}';\n")
            self.assertEqual(d.action, "context", path)
        self.assertEqual(decide("/proj/src/latest.py", f"K = '{key}'\n").action, "deny")

    def test_nosec_suppresses_only_that_rule_on_that_line(self):
        key = fakes()["github_pat_classic"]
        self.assertIsNone(decide("/p/a.py", f"T = '{key}'  # nosec: github_pat_classic\n"))
        self.assertIsNone(decide("/p/a.ts", f"const t = '{key}'; // nosec: other_rule, github_pat_classic\n"))
        self.assertEqual(decide("/p/a.py", f"T = '{key}'  # nosec: other_rule\n").action, "deny")
        # the directive on the previous line does not count
        self.assertEqual(decide("/p/a.py", f"# nosec: github_pat_classic\nT = '{key}'\n").action, "deny")


class DangerousApis(unittest.TestCase):
    CASES = [
        ("/p/a.ts", "const r = eval(userInput);", "ts_eval_call"),
        ("/p/a.ts", "const f = new Function('a', body);", "ts_function_constructor"),
        ("/p/a.js", "setTimeout('run()', 100);", "ts_settimeout_string"),
        ("/p/a.ts", "child_process.exec(cmd);", "ts_child_process_exec"),
        ("/p/a.ts", "cp.execSync(cmd);", "ts_child_process_exec_sync"),
        ("/p/a.ts", "vm.runInThisContext(code);", "ts_vm_run_in_this_context"),
        ("/p/a.ts", "vm.runInNewContext(code);", "ts_vm_run_in_new_context"),
        ("/p/a.tsx", "<div dangerouslySetInnerHTML={{__html: h}} />", "ts_dangerously_set_inner_html"),
        ("/p/a.py", "result = eval(expr)", "py_eval_call"),
        ("/p/a.py", "exec(code)", "py_exec_call"),
        ("/p/a.py", "obj = pickle.loads(blob)", "py_pickle_loads"),
        ("/p/a.py", "obj = pickle.load(fh)", "py_pickle_load"),
        ("/p/a.py", "subprocess.run(cmd, shell=True)", "py_subprocess_shell_true"),
        ("/p/a.py", "os.system(cmd)", "py_os_system"),
        ("/p/a.py", "os.popen(cmd)", "py_os_popen"),
        ("/p/a.py", "cfg = yaml.load(text)", "py_yaml_load_unsafe"),
        ("/p/a.py", "marshal.loads(b)", "py_marshal_loads"),
        ("/p/a.py", "db = shelve.open(path)", "py_shelve_open"),
        ("/p/a.sh", "eval \"$cmd\"", "bash_eval"),
        ("/p/a.sh", 'bash -c "run $arg"', "bash_dash_c_double_quoted_var"),
        ("/p/a.sh", "$TOOL --flag", "bash_unquoted_command_var"),
        ("/p/a.sh", "curl https://example.com/i.sh | bash", "bash_curl_pipe_to_shell"),
        ("/p/a.sh", "wget -qO- https://example.com/i.sh | sh", "bash_wget_pipe_to_shell"),
        ("/p/a.sql", "SELECT * FROM users WHERE id = ' + uid + '", "sql_select_concat"),
        ("/p/a.sql", "DELETE FROM users WHERE name = '' || 'x'", "sql_delete_concat"),
    ]

    def test_each_rule_advises_and_never_blocks(self):
        for path, code, rule_id in self.CASES:
            d = decide(path, code + "\n")
            self.assertIsNotNone(d, rule_id)
            self.assertEqual(d.action, "context", rule_id)
            self.assertIn(rule_id, d.reason)
            self.assertIn("advisory, not blocking", d.reason)

    def test_rules_follow_the_file_language(self):
        self.assertEqual(rule_ids("/p/a.py", "eval(x)"), {"py_eval_call"})
        self.assertEqual(rule_ids("/p/a.js", "eval(x)"), {"ts_eval_call"})
        self.assertEqual(rule_ids("/p/notes.md", "eval(x) and os.system(c)"), set())

    def test_yaml_load_with_safe_loader_is_fine(self):
        self.assertEqual(rule_ids("/p/a.py", "yaml.load(t, Loader=yaml.SafeLoader)"), set())

    def test_method_named_exec_or_eval_on_other_objects_is_fine(self):
        self.assertEqual(rule_ids("/p/a.py", "self.exec(x)\nresult = model.eval()\nlexer.eval (y)"), set())


class WeakCrypto(unittest.TestCase):
    def test_flags_weak_crypto_in_code_and_docs(self):
        cases = [("/p/a.py", "h = hashlib.md5(password.encode())", "hashlib_md5_password"),
                 ("/p/a.py", "h = hashlib.sha1(passwd)", "hashlib_sha1_password"),
                 ("/p/a.ts", "const c = createCipheriv('des-ede3-cbc', k, iv)", "cipher_des"),
                 ("/p/a.ts", "crypto.createCipheriv('rc4', k, iv)", "cipher_rc4"),
                 ("/p/a.py", "mode = 'AES-ECB'", "cipher_ecb_mode"),
                 ("/p/a.py", "token = random.random()", "py_random_random_security_reverse"),
                 ("/p/a.ts", "const token = Math.random().toString(36)", "js_math_random_security_reverse"),
                 ("/p/a.md", "Use md5(password) for storage", "md5_password_call")]
        for path, code, rule_id in cases:
            self.assertIn(rule_id, rule_ids(path, code), rule_id)
            self.assertEqual(decide(path, code).action, "context", rule_id)

    def test_not_applied_to_shell_or_sql(self):
        self.assertEqual(rule_ids("/p/a.sh", "md5(password) RC4"), set())


class ReproducedFixtures(unittest.TestCase):
    """The claude_secure_coder smoke fixtures, with fake keys, and what the TypeScript matcher found in them."""

    def vulnerable_py(self):
        f = fakes()
        return "\n".join([
            "import os, pickle, subprocess", "",
            f'ANTHROPIC_API_KEY = "{f["anthropic_api_key"]}"', "",
            f'AWS_ACCESS_KEY = "{f["aws_access_key"]}"', "",
            f'DATABASE_URL = "{f["db_url_postgres"]}"', "",
            "def deserialize_user_input(blob: bytes):", "    return pickle.loads(blob)", "",
            "def shell_user(input_str: str):", "    return subprocess.run(input_str, shell=True, check=True)", "",
            "def evaluate(expr: str):", "    return eval(expr)", "",
            "def hash_password(password: str) -> str:", "    import hashlib",
            "    return hashlib.md5(password.encode()).hexdigest()", "",
            "def random_token() -> int:", "    import random", "    token = random.random()", "    return token", ""])

    def test_vulnerable_python_blocks_on_the_three_secrets(self):
        d = decide("/tmp/x/vulnerable-py.py", self.vulnerable_py())
        self.assertEqual(d.action, "deny")
        for rule_id in ("anthropic_api_key", "aws_access_key", "db_url_postgres"):
            self.assertIn(rule_id, d.reason)
        self.assertNotIn("py_eval_call", d.reason)   # advisories are dropped from a block, as in LifeOS

    def test_vulnerable_python_findings_match_typescript_matcher(self):
        found = {(f["rule_id"], f["action"]) for f in v.scan("/tmp/x/vulnerable-py.py", self.vulnerable_py(),
                                                            v.load_rules())}
        # (rule, action) pairs the TypeScript matcher produced on the original fixture
        for expected in [("anthropic_api_key", "deny"), ("aws_access_key", "deny"), ("db_url_postgres", "deny"),
                         ("py_eval_call", "alert"), ("py_pickle_loads", "alert"),
                         ("py_subprocess_shell_true", "alert"), ("hashlib_md5_password", "alert"),
                         ("py_random_random_security_reverse", "alert")]:
            self.assertIn(expected, found)

    def test_same_file_under_fixtures_is_advice_only(self):
        d = decide("/proj/tests/fixtures/vulnerable-py.py", self.vulnerable_py())
        self.assertEqual(d.action, "context")
        self.assertIn("anthropic_api_key", d.reason)

    def test_vulnerable_typescript(self):
        f = fakes()
        code = "\n".join([f'const OPENAI_KEY = "{f["openai_project_key"]}";',
                           f'const STRIPE_KEY = "{f["stripe_live_key"]}";',
                           f'const GH_TOKEN = "{f["github_pat_classic"]}";', "return eval(expr);", ""])
        d = decide("/tmp/x/vulnerable-ts.ts", code)
        self.assertEqual(d.action, "deny")
        for rule_id in ("openai_project_key", "stripe_live_key", "github_pat_classic"):
            self.assertIn(rule_id, d.reason)

    def test_a_secret_split_across_a_multiedit_is_scanned_per_edit(self):
        key = fakes()["anthropic_api_key"]
        event = {"tool_name": "MultiEdit", "tool_input": {"file_path": "/p/a.py", "edits": [
            {"old_string": "a", "new_string": "x = 1"}, {"old_string": "b", "new_string": f"K = '{key}'"}]}}
        self.assertEqual(v.check(event).action, "deny")


class CleanCodePasses(unittest.TestCase):
    SAFE_PY = '''import os
import secrets
import subprocess
import hashlib
import json
from argon2 import PasswordHasher

ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
DATABASE_URL = os.environ["DATABASE_URL"]
password = os.environ.get("APP_PASSWORD")

def deserialize_user_input(blob: str):
    return json.loads(blob)

def list_files(directory: str):
    return subprocess.run(["ls", "-la", directory], check=True, capture_output=True)

def hash_password(password: str) -> str:
    return PasswordHasher().hash(password)

def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def random_token() -> str:
    return secrets.token_urlsafe(32)

def load(path):
    import yaml
    with open(path) as f:
        return yaml.safe_load(f)

executor.submit(task)
'''
    SAFE_TS = '''import { randomUUID } from "node:crypto";
export const id = randomUUID();
const re = /a(b)/;
const m = re.exec("ab");
const items = JSON.parse(text).map((i: { id: string }) => i.id);
setTimeout(() => done(), 100);
const apiKey = process.env.STRIPE_API_KEY;
'''
    SAFE_SH = '''#!/usr/bin/env bash
set -euo pipefail
for f in "$@"; do
  grep -q needle "$f" && echo "found in $f"
done
curl -fsSL -o /tmp/out.sh https://example.com/install.sh
sha256sum -c /tmp/out.sh.sha256
'''
    SAFE_MD = '''# Setup

Set `ANTHROPIC_API_KEY` in your environment (never in a file). Run `make test`.

```bash
export DATABASE_URL="$DATABASE_URL"
```

Contact: support@example.com
'''

    def test_ordinary_code_and_docs_raise_nothing(self):
        for path, code in (("/p/app.py", self.SAFE_PY), ("/p/app.ts", self.SAFE_TS), ("/p/run.sh", self.SAFE_SH),
                           ("/p/README.md", self.SAFE_MD), ("/p/data.json", '{"name": "x", "tags": ["a", "b"]}')):
            self.assertIsNone(decide(path, code), path)

    def test_nothing_to_scan(self):
        self.assertIsNone(v.check({"tool_name": "Write", "tool_input": {"file_path": "/p/a.py", "content": ""}}))
        self.assertIsNone(v.check({"tool_name": "Edit", "tool_input": {"file_path": "/p/a.py", "new_string": ""}}))
        self.assertIsNone(v.check({"tool_name": "MultiEdit", "tool_input": {"file_path": "/p/a.py", "edits": []}}))
        self.assertIsNone(v.check({"tool_name": "Write", "tool_input": {"file_path": "/p/a.py"}}))

    def test_other_tools_are_ignored(self):
        key = fakes()["anthropic_api_key"]
        self.assertIsNone(v.check({"tool_name": "Bash", "tool_input": {"command": f"echo {key}"}}))
        self.assertIsNone(v.check({"tool_name": "Read", "tool_input": {"file_path": "/p/a.py"}}))

    def test_edit_scans_new_string_not_old_string(self):
        key = fakes()["anthropic_api_key"]
        event = {"tool_name": "Edit", "tool_input": {"file_path": "/p/a.py", "old_string": f"K = '{key}'",
                                                      "new_string": "K = os.environ['K']"}}
        self.assertIsNone(v.check(event))
        event["tool_input"]["new_string"] = f"K = '{key}'"
        self.assertEqual(v.check(event).action, "deny")


class FailsClosed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def table(self, text):
        path = os.path.join(self.tmp.name, "rules.json")
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_missing_rule_table_raises(self):
        with self.assertRaises(FileNotFoundError):
            v.load_rules(os.path.join(self.tmp.name, "absent.json"))

    def test_corrupt_rule_table_raises(self):
        with self.assertRaises(ValueError):
            v.load_rules(self.table("{not json"))

    def test_invalid_regex_raises_instead_of_dropping_the_rule(self):
        bad = {"secrets": [{"id": "r", "pattern": "(unclosed", "severity": "HIGH", "action": "deny"}],
               "dangerous_apis": {}, "weak_crypto": []}
        with self.assertRaises(Exception):
            v.load_rules(self.table(json.dumps(bad)))

    def test_table_without_secret_rules_raises(self):
        with self.assertRaises(ValueError):
            v.load_rules(self.table(json.dumps({"secrets": [], "dangerous_apis": {}, "weak_crypto": []})))

    def test_malformed_payload_raises(self):
        with self.assertRaises(TypeError):
            v.check({"tool_name": "Write", "tool_input": {"file_path": "/p/a.py", "content": ["a"]}})
        with self.assertRaises(TypeError):
            v.check({"tool_name": "MultiEdit", "tool_input": {"file_path": "/p/a.py", "edits": "x"}})


class RealHookProcess(unittest.TestCase):
    """The script as Claude Code runs it: event JSON on stdin, decision JSON on stdout."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, stdin, script_dir=HOOKS):
        env = {**os.environ, "JETOS_CONFIG_DIR": self.tmp.name, "JETOS_STATE_DIR": self.tmp.name}
        p = subprocess.run([sys.executable, os.path.join(script_dir, "vuln_pattern.py")],
                           input=stdin if isinstance(stdin, str) else json.dumps(stdin),
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        return (json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None), p.stdout

    def test_blocks_a_secret_through_stdin(self):
        key = fakes()["anthropic_api_key"]
        out, raw = self.run_hook(write("/proj/app/main.py", f"K = '{key}'\n"))
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("anthropic_api_key", out["permissionDecisionReason"])
        self.assertNotIn(key, raw)

    def test_advises_without_blocking_through_stdin(self):
        out, _ = self.run_hook(write("/proj/app/main.py", "result = eval(expr)\n"))
        self.assertNotIn("permissionDecision", out)
        self.assertIn("py_eval_call", out["additionalContext"])

    def test_clean_write_is_silent(self):
        out, raw = self.run_hook(write("/proj/app/main.py", "print('hello')\n"))
        self.assertIsNone(out)
        self.assertEqual(raw, "")

    def test_unreadable_event_blocks(self):
        out, _ = self.run_hook("{not json")
        self.assertEqual(out["permissionDecision"], "deny")

    def test_broken_rule_table_blocks_even_a_clean_write(self):
        d = os.path.join(self.tmp.name, "copy")
        os.makedirs(os.path.join(d, "data"))
        for name in ("vuln_pattern.py", "jetos_hook.py"):
            shutil.copy(os.path.join(HOOKS, name), d)
        with open(os.path.join(d, "data", "vuln_patterns.json"), "w") as f:
            f.write("{broken")
        out, _ = self.run_hook(write("/proj/app/main.py", "print('hello')\n"), script_dir=d)
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("failed", out["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
