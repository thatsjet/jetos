"""`jetos check`: every check JetOS can run without a network, in one command (ISA ISC-1 to 6, 8, 9).

    bin/jetos check                  run everything
    bin/jetos check isa tests        run some
    bin/jetos check --baseline REV   compare the ISA against REV instead of the upstream branch
    bin/jetos pre-push               what githooks/pre-push runs (reads git's refs on stdin)
    bin/jetos isa check|new [PATH]   validate or start an Ideal State Articulation in any repo (check/isa.py)
    bin/jetos grok "QUESTION"       ask xAI's Grok, key from the Keychain (lanes/jetos_grok.py)
    bin/jetos memory ...             search, eval, embed or measure memory (memory/jetos_memory.py)
    bin/jetos ram ...                Ram's ledger, mail triage and daily brief (ram/jetos_ram.py)
    bin/jetos compass ...            Compass: goals, life areas, check-ins and the state log (compass/jetos_compass.py)
    bin/jetos inbox ...              triage phone captures within 24 hours, and lint it (inbox/jetos_inbox.py)
    bin/jetos statusline [refresh]   render the statusline from stdin, or refresh its weather cache
    bin/jetos install / uninstall    wire JetOS into Claude Code (install/jetos_install.py)
    bin/jetos migrate [--apply]      replace an installed LifeOS with JetOS on this machine (install/migrate.py)
    bin/jetos doctor [--json]        read-only health check of this machine (doctor/jetos_doctor.py)
    bin/jetos budget [rebaseline]    always-loaded and per-prompt words, broken down (check/budget.py)

Checks: isa (ISA.md is valid), hooks (each hook has a test file, loads, and blocks on bad input when it
guards a tool call or prompt), skills (every JetOS skill has a name and description and runs a bin/jetos script
or carries an eval), budget (JetOS's words before the first prompt and on each prompt stay in budget, and
pstack's don't grow past their baseline), rules (every rule in claude/CLAUDE.md names its enforcer),
personal (no tracked file holds personal data: check/personal.py), tests (every unittest suite passes and no
test file sits outside a suite),
secrets (gitleaks finds nothing in any commit or in the working tree), pushgate (this clone runs the checks
before every push). Every check runs even if an earlier one fails. Exit 0 means all passed.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import budget  # noqa: E402
import personal  # noqa: E402
import isa as isa_lint  # noqa: E402
import prepush  # noqa: E402
import rules  # noqa: E402

ROOT = os.path.dirname(HERE)

# (name, directory to run in, directory to discover in), relative to the repo root.
SUITES = (
    ("hooks", ".", "hooks/tests"),
    ("capture", "capture", "."),
    ("check", ".", "check/tests"),
    ("memory", ".", "memory/tests"),
    ("statusline", ".", "statusline/tests"),
    ("install", ".", "install/tests"),
    ("ram", ".", "ram/tests"),
    ("voice", ".", "voice/tests"),
    ("compass", ".", "compass/tests"),
    ("inbox", ".", "inbox/tests"),
    ("doctor", ".", "doctor/tests"),
    ("claude", ".", "claude/tests"),
    ("lanes", ".", "lanes/tests"),
)
HOOK_MAIN = re.compile(r'^\s*raise SystemExit\(run\(check, "(\w+)"\)\)\s*$', re.M)
HOOK_EVENTS = ("PreToolUse", "UserPromptSubmit", "PostToolUse", "SessionStart", "Stop")
# git sets some of these for hooks; a test that runs git in a temp repo must not inherit them.
GIT_LOCATORS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX", "GIT_QUARANTINE_PATH")


@dataclass
class Result:
    name: str
    ok: bool
    summary: str
    details: list = field(default_factory=list)


def clean_env(**extra) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in GIT_LOCATORS}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["JETOS_VOICE_DISABLED"] = "1"  # nothing a check runs may speak aloud (voice/jetos_voice.py silenced)
    env.update(extra)
    return env


def git(root, *args, check=True) -> str:
    p = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, env=clean_env())
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout if p.returncode == 0 else ""


# ---- isa ----------------------------------------------------------------------------------------------

def baseline_text(root, rev):
    """ISA.md at rev, or at the upstream branch when rev is None. None when there's nothing to compare."""
    if rev is None:
        rev = git(root, "rev-parse", "--verify", "-q", "@{u}", check=False).strip()
        if not rev:
            return None, "no upstream to compare with"
    text = subprocess.run(["git", "-C", root, "show", f"{rev}:ISA.md"], capture_output=True, text=True,
                          env=clean_env())
    if text.returncode != 0:
        return None, f"no ISA.md at {rev[:12]}"
    return text.stdout, f"compared with {rev[:12]}"


def check_isa(root, baseline_rev=None) -> Result:
    path = os.path.join(root, "ISA.md")
    if not os.path.exists(path):
        return Result("isa", False, "ISA.md not found", [f"expected {path}"])
    with open(path, encoding="utf-8") as f:
        text = f.read()
    base, note = baseline_text(root, baseline_rev)
    problems = isa_lint.lint(text, base)
    return Result("isa", not problems, f"{isa_lint.summary(text)}, {note}", problems)


# ---- hooks --------------------------------------------------------------------------------------------

def hook_files(root):
    d = os.path.join(root, "hooks")
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if f.endswith(".py") and f != "jetos_hook.py")


def run_hook_on_garbage(path, tmp):
    """Feed a hook input that isn't a JSON object. Returns its parsed stdout, or an error string."""
    try:
        p = subprocess.run([sys.executable, path], input="not json", capture_output=True, text=True,
                           timeout=30, env=clean_env(JETOS_STATE_DIR=tmp, JETOS_CONFIG_DIR=tmp))
    except subprocess.TimeoutExpired:
        return "timed out after 30s"
    if p.returncode != 0:
        tail = (p.stderr.strip().splitlines() or [""])[-1]
        return f"exited {p.returncode}: {tail}"
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        return f"printed something that isn't JSON: {p.stdout[:80]!r}"
    return out if isinstance(out, dict) else "printed JSON that isn't an object"


def fails_closed(event, out) -> bool:
    if event == "PreToolUse":
        return out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
    if event == "UserPromptSubmit":
        return out.get("decision") == "block"
    if event == "Stop":  # a Stop hook must never trap the session: it tells the user instead of blocking
        return "systemMessage" in out and "decision" not in out
    return "additionalContext" in out.get("hookSpecificOutput", {})


def check_hooks(root) -> Result:
    files = hook_files(root)
    if not files:
        return Result("hooks", False, "no hooks found", [f"expected hook scripts in {root}/hooks"])
    problems = []
    tests_dir = os.path.join(root, "hooks", "tests")
    for name in ["jetos_hook.py", *files]:
        if not os.path.exists(os.path.join(tests_dir, f"test_{name}")):
            problems.append(f"hooks/{name} has no test file. Add hooks/tests/test_{name}.")
    with tempfile.TemporaryDirectory() as tmp:
        for name in files:
            path = os.path.join(root, "hooks", name)
            with open(path, encoding="utf-8") as f:
                mains = HOOK_MAIN.findall(f.read())
            if len(mains) != 1 or mains[0] not in HOOK_EVENTS:
                problems.append(f"hooks/{name} must end with exactly one "
                                '`raise SystemExit(run(check, "<Event>"))`, so jetos_hook.run() handles its '
                                f"failures. Events: {', '.join(HOOK_EVENTS)}.")
                continue
            event = mains[0]
            out = run_hook_on_garbage(path, tmp)
            if isinstance(out, str):
                problems.append(f"hooks/{name} didn't load cleanly on bad input: {out}")
            elif not fails_closed(event, out):
                want = {"PreToolUse": "deny the call", "UserPromptSubmit": "block the prompt",
                        "Stop": "tell the user without blocking"}.get(event, "report the failure to Claude")
                problems.append(f"hooks/{name} ({event}) must {want} when its input is bad; it printed {out}")
    problems += manifest_problems(root, files)
    return Result("hooks", not problems, f"{len(files)} hooks load, have tests, fail closed, and are installed",
                  problems)


def load_manifest(root):
    """install/jetos_install.py's MANIFEST for the repo at root, or None when there's no installer."""
    path = os.path.join(root, "install", "jetos_install.py")
    if not os.path.isfile(path):
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("jetos_install_for_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.MANIFEST


def manifest_problems(root, files) -> list:
    """Every hook file is in install's MANIFEST under the event its own code names, and nothing else is."""
    manifest = load_manifest(root)
    if manifest is None:
        return [f"install/jetos_install.py not found, so nothing registers the hooks in {root}/hooks."]
    listed = {name: event for event, entries in manifest.items() for _, name, _ in entries}
    problems = []
    for name in files:
        with open(os.path.join(root, "hooks", name), encoding="utf-8") as f:
            mains = HOOK_MAIN.findall(f.read())
        if name not in listed:
            problems.append(f"hooks/{name} isn't in MANIFEST in install/jetos_install.py, so it would never run. "
                            "Add it under its event with a matcher and timeout.")
        elif mains and listed[name] != mains[0]:
            problems.append(f"hooks/{name} runs as {mains[0]} but MANIFEST registers it under {listed[name]}.")
    for name in sorted(set(listed) - set(files)):
        problems.append(f"MANIFEST registers hooks/{name}, which doesn't exist.")
    return problems


# ---- tests --------------------------------------------------------------------------------------------

def test_files(root):
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        skip = {".git", "__pycache__", "node_modules"}
        if os.path.basename(dirpath) == ".claude":
            skip.add("worktrees")  # a helper's worktree is a copy of the repo, not part of it
        dirnames[:] = [d for d in dirnames if d not in skip]
        found += [os.path.relpath(os.path.join(dirpath, f), root)
                  for f in filenames if f.startswith("test_") and f.endswith(".py")]
    return sorted(found)


def orphans(root, files):
    """Test files no suite runs. A suite discovers only in its own directory, not below it."""
    covered = {os.path.normpath(os.path.join(cwd, start)) for _, cwd, start in SUITES}
    return [f for f in files if os.path.normpath(os.path.dirname(f)) not in covered]


RAN = re.compile(r"^Ran (\d+) tests?", re.M)


def check_tests(root) -> Result:
    problems, counts = [], []
    for f in orphans(root, test_files(root)):
        problems.append(f"{f} isn't in any suite, so nothing runs it. Move it into a suite directory or "
                        "add one to SUITES in check/runner.py.")
    with tempfile.TemporaryDirectory() as tmp:
        for name, cwd, start in SUITES:
            where = os.path.join(root, cwd)
            if not os.path.isdir(os.path.join(where, start)):
                problems.append(f"suite {name}: {os.path.normpath(os.path.join(cwd, start))} doesn't exist.")
                continue
            try:
                p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", start, "-q"], cwd=where,
                                   capture_output=True, text=True, timeout=600,
                                   env=clean_env(JETOS_STATE_DIR=tmp, JETOS_CONFIG_DIR=tmp))
            except subprocess.TimeoutExpired:
                problems.append(f"suite {name} timed out after 600s.")
                continue
            ran = RAN.findall(p.stderr)
            n = int(ran[-1]) if ran else 0
            if p.returncode != 0 or n == 0:
                tail = p.stderr.strip().splitlines()[-25:]
                problems.append(f"suite {name} failed ({n} tests ran). Run it: "
                                f"(cd {cwd} && python3 -m unittest discover -s {start} -v)")
                problems += ["    " + line for line in tail]
            counts.append(f"{name} {n}")
    return Result("tests", not problems, ", ".join(counts) or "no suites ran", problems)


# ---- secrets ------------------------------------------------------------------------------------------

def gitleaks(args, root):
    cfg = os.path.join(root, ".gitleaks.toml")
    cmd = ["gitleaks", *args, "--no-banner", "--redact", "--exit-code", "1", "--report-format", "json",
           "--report-path", "-", "--log-level", "error"]
    if os.path.exists(cfg):
        cmd += ["--config", cfg]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=clean_env())
    if p.returncode not in (0, 1):
        return None, f"gitleaks {args[0]} failed (exit {p.returncode}): {p.stderr.strip()[-300:]}"
    try:
        return json.loads(p.stdout or "[]"), None
    except json.JSONDecodeError:
        return None, f"couldn't read gitleaks {args[0]} output"


def check_secrets(root) -> Result:
    if not shutil.which("gitleaks"):
        return Result("secrets", False, "gitleaks isn't installed", ["Install it: brew install gitleaks"])
    problems = []
    found, err = gitleaks(["git", root], root)
    if err:
        problems.append(err)
    for f in found or []:
        problems.append(f"commit {f.get('Commit', '')[:8]}: {f.get('File')}:{f.get('StartLine')} "
                        f"{f.get('RuleID')}. It's in history, so rotate the secret, then rewrite or squash.")
    # The working tree as git would commit it: tracked files plus untracked files that aren't ignored.
    listing = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    with tempfile.TemporaryDirectory() as tmp:
        for rel in filter(None, listing.split("\0")):
            src = os.path.join(root, rel)
            if os.path.isfile(src) and not os.path.islink(src):
                dst = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
        tree, err = gitleaks(["dir", tmp], root)
        if err:
            problems.append(err)
        for f in tree or []:
            rel = os.path.relpath(f.get("File", ""), tmp)
            problems.append(f"{rel}:{f.get('StartLine')} {f.get('RuleID')}. Remove it and load the value "
                            "from the Keychain or an environment variable.")
    return Result("secrets", not problems, "no secrets in any commit or the working tree", problems)


# ---- pushgate -----------------------------------------------------------------------------------------

def hooks_path_ok(root, value: str) -> bool:
    """core.hooksPath runs this repo's githooks: `githooks`, or an absolute path to githooks in this clone or in
    the main checkout of the same repo (git sets an absolute one when a linked worktree is added)."""
    if value == "githooks":
        return True
    if not value or not os.path.isabs(value):
        return False
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False).strip()
    roots = {root} | ({os.path.dirname(common)} if common else set())
    return any(os.path.realpath(value) == os.path.realpath(os.path.join(r, "githooks")) for r in roots)


def check_pushgate(root) -> Result:
    if git(root, "rev-parse", "--is-inside-work-tree", check=False).strip() != "true":
        return Result("pushgate", False, "not a git checkout", [f"{root} isn't a git working tree"])
    problems = []
    hook = os.path.join(root, "githooks", "pre-push")
    if not os.access(hook, os.X_OK):
        problems.append("githooks/pre-push is missing or not executable. Restore it: chmod +x githooks/pre-push")
    if not hooks_path_ok(root, git(root, "config", "--get", "core.hooksPath", check=False).strip()):
        problems.append("this clone doesn't run the checks before a push. Turn it on: "
                        "git config core.hooksPath githooks")
    return Result("pushgate", not problems,
                  "checks run before every push" if not problems else "pushes are not checked", problems)


# ---- skills -------------------------------------------------------------------------------------------

def skill_frontmatter(text: str) -> dict:
    """name and description from a SKILL.md's frontmatter ('---' block at the top). {} when there's none."""
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    if end == -1:
        return {}
    out = {}
    for line in text[4:end].splitlines():
        m = re.match(r'^(name|description):\s*"?(.*?)"?\s*$', line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def check_skills(root) -> Result:
    """ISC-5: every JetOS skill (plugin/skills/*/SKILL.md) has a name and description, and either runs a
    bin/jetos script or carries an eval with at least one case (plugin/skills/NAME/evals/)."""
    base = os.path.join(root, "plugin", "skills")
    if not os.path.isdir(base):
        return Result("skills", False, "no plugin/skills folder", [f"expected JetOS's skills in {base}"])
    problems, words = [], 0
    names = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d)))
    for name in names:
        path = os.path.join(base, name, "SKILL.md")
        if not os.path.isfile(path):
            problems.append(f"plugin/skills/{name} has no SKILL.md.")
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        meta = skill_frontmatter(text)
        if not meta.get("name") or not meta.get("description"):
            problems.append(f"plugin/skills/{name}/SKILL.md needs frontmatter with name: and description:.")
        words += len(meta.get("description", "").split())
        evals = os.path.join(base, name, "evals")
        has_eval = os.path.isdir(evals) and any(not e.startswith(".") for e in os.listdir(evals))
        if "bin/jetos" not in text and not has_eval:
            problems.append(f"plugin/skills/{name} runs no bin/jetos script and has no evals/ case. Move what it "
                            "does into a script, or add plugin/skills/{name}/evals/ with at least one case (ISC-5).")
    return Result("skills", not problems,
                  f"{len(names)} skills run a script or carry an eval; descriptions {words} words", problems)


# ---- budget and rules ---------------------------------------------------------------------------------

def check_budget(root) -> Result:
    """ISC-1: JetOS's always-loaded words, its per-prompt words, and pstack against its baseline (check/budget.py)."""
    manifest = load_manifest(root)
    if manifest is None:
        return Result("budget", False, "install/jetos_install.py not found",
                      ["the budget runs the hooks in install's MANIFEST; restore install/jetos_install.py"])
    b = budget.measure(root, manifest, clean_env())
    return Result("budget", not b.problems, budget.summary(b), b.problems)


def core_path() -> str:
    """The user's memory core: $JETOS_MEMORY_DIR/core.md, by the same rule hooks/memory_core.py loads it with."""
    sys.path.insert(0, os.path.join(ROOT, "memory"))
    import jetos_memory
    return os.path.join(jetos_memory.memory_dir(), "core.md")


def check_rules(root, core=None) -> Result:
    """ISC-2: every rule line in claude/CLAUDE.md ends with an enforcer tag whose paths exist (check/rules.py).
    The user's memory core is linted too when it exists, but only reported: it's personal and not in this repo."""
    path = os.path.join(root, budget.CLAUDE_MD)
    if not os.path.isfile(path):
        return Result("rules", False, f"{budget.CLAUDE_MD} not found", ["it is JetOS's one CLAUDE.md (ISA D8)"])
    with open(path, encoding="utf-8") as f:
        lint = rules.lint(f.read(), root, CHECKS)
    problems = list(lint.problems)
    if lint.rules == 0:
        problems.append(f"{budget.CLAUDE_MD} has no rule lines the lint can see. Put rules as list items under a "
                        "heading that names rules, each ending in its enforcer tag.")
    if lint.judgment > rules.MAX_JUDGMENT:
        problems.append(f"{budget.CLAUDE_MD} has {lint.judgment} (judgment) rules, over {rules.MAX_JUDGMENT}. Turn one "
                        "into a hook, lint or test, and tag it with that enforcer.")
    summary = f"{budget.CLAUDE_MD}: {lint.rules} rules name their enforcer ({lint.judgment} judgment)"
    core = core_path() if core is None else core
    details = [f"{budget.CLAUDE_MD} {p}" for p in problems]
    if os.path.isfile(core):
        with open(core, encoding="utf-8") as f:
            personal = rules.lint(f.read(), root, CHECKS)
        summary += f"; core.md: {personal.rules} rules, {len(personal.untagged)} untagged (reported, never failed)"
        details += [f"core.md (reported only) {p}" for p in personal.problems]
    else:
        summary += "; no core.md on this machine"
    return Result("rules", not problems, summary, details)


# ---- cli ----------------------------------------------------------------------------------------------

def check_personal(root) -> Result:
    """ISC-41: no tracked file holds personal data (check/personal.py)."""
    ok, summary, details = personal.run(root)
    return Result("personal", ok, summary, details)


CHECKS = ("isa", "hooks", "skills", "budget", "rules", "personal", "tests", "secrets", "pushgate")


def run_checks(root, names, baseline=None, out=sys.stdout) -> bool:
    results = []
    for name in names:
        try:
            if name == "isa":
                r = check_isa(root, baseline)
            else:
                r = {"hooks": check_hooks, "skills": check_skills, "budget": check_budget, "rules": check_rules,
                     "personal": check_personal, "tests": check_tests, "secrets": check_secrets,
                     "pushgate": check_pushgate}[name](root)
        except Exception as e:  # a check that crashes is a failed check, never a pass
            r = Result(name, False, f"the check itself crashed: {type(e).__name__}: {e}")
        results.append(r)
        print(f"{'ok  ' if r.ok else 'FAIL'}  {r.name:<9} {r.summary}", file=out)
        for line in r.details:
            print(f"      {line}", file=out)
        out.flush()
    failed = [r.name for r in results if not r.ok]
    if failed:
        verdict = f"{', '.join(failed)} failed"
    else:
        verdict = "passed" if len(results) == 1 else f"all {len(results)} passed"
    print(f"jetos check: {verdict}", file=out)
    return not failed


def main(argv, root=ROOT) -> int:
    if argv[:1] == ["pstack"]:
        sys.path.insert(0, os.path.join(root, "install"))
        import pstack
        return pstack.main(argv[1:])
    if argv[:1] in (["install"], ["uninstall"]):
        sys.path.insert(0, os.path.join(root, "install"))
        import jetos_install
        return jetos_install.plan_and_apply(argv, os.path.expanduser("~"), root)
    if argv[:1] == ["statusline"]:
        sys.path.insert(0, os.path.join(root, "statusline"))
        import jetos_statusline
        return jetos_statusline.main(argv[1:])
    if argv[:1] == ["memory"]:
        sys.path.insert(0, os.path.join(root, "memory"))
        import jetos_memory
        return jetos_memory.main(argv[1:])
    if argv[:1] == ["voice"]:
        sys.path.insert(0, os.path.join(root, "voice"))
        import jetos_voice
        return jetos_voice.main(argv[1:])
    if argv[:1] == ["ram"]:
        sys.path.insert(0, os.path.join(root, "ram"))
        import jetos_ram
        return jetos_ram.main(argv[1:])
    if argv[:1] == ["compass"]:
        sys.path.insert(0, os.path.join(root, "compass"))
        import jetos_compass
        return jetos_compass.main(argv[1:])
    if argv[:1] == ["inbox"]:
        sys.path.insert(0, os.path.join(root, "inbox"))
        import jetos_inbox
        return jetos_inbox.main(argv[1:])
    if argv[:1] == ["doctor"]:
        sys.path.insert(0, os.path.join(root, "doctor"))
        import jetos_doctor
        return jetos_doctor.main(argv[1:])
    if argv[:1] == ["budget"]:
        manifest = load_manifest(root)
        if manifest is None:
            print("install/jetos_install.py not found; the budget runs the hooks in its MANIFEST", file=sys.stderr)
            return 1
        return budget.main(argv[1:], root, manifest, clean_env())
    if argv[:1] == ["grok"]:
        sys.path.insert(0, os.path.join(root, "lanes"))
        import jetos_grok
        return jetos_grok.main(argv[1:])
    if argv[:1] == ["isa"]:
        return isa_lint.main(argv[1:])
    if argv[:1] == ["migrate"]:
        sys.path.insert(0, os.path.join(root, "install"))
        import migrate
        return migrate.main(argv[1:], os.path.expanduser("~"), root)
    if argv[:1] == ["pre-push"]:
        refused = prepush.role_plan(*prepush.role_from_file(prepush.role_file()))
        if refused:
            print(f"push refused: {refused.reason}", file=sys.stderr)
            return 1
        for k in GIT_LOCATORS:
            os.environ.pop(k, None)
        head = git(root, "rev-parse", "HEAD").strip()
        dirty = bool(git(root, "status", "--porcelain", "--untracked-files=normal").strip())

        def have(sha):
            return subprocess.run(["git", "-C", root, "cat-file", "-e", f"{sha}^{{commit}}"],
                                  capture_output=True, env=clean_env()).returncode == 0

        p = prepush.plan(sys.stdin.read().splitlines(), head, dirty, have)
        if not p.ok:
            print(f"push refused: {p.reason}", file=sys.stderr)
            return 1
        if p.reason:
            return 0
        print("jetos: checking before push", file=sys.stderr)
        if not run_checks(root, CHECKS, p.baseline, out=sys.stderr):
            print("push refused: fix the failures above, commit, and push again.", file=sys.stderr)
            return 1
        return 0
    if argv[:1] != ["check"]:
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 2
    args, names, baseline = argv[1:], [], None
    while args:
        a = args.pop(0)
        if a == "--baseline" and args:
            baseline = args.pop(0)
        elif a == "--root" and args:
            root = os.path.abspath(args.pop(0))
        elif a in CHECKS:
            names.append(a)
        else:
            print(f"unknown argument {a!r}. Checks: {', '.join(CHECKS)}", file=sys.stderr)
            return 2
    return 0 if run_checks(root, names or CHECKS, baseline) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
