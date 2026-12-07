"""Blocks production release actions unless the user has explicitly gone ahead. A generic gate: what it protects
comes from a config file, `release-gate.json` in the JetOS config folder (`~/.config/jetos/`, or
`$JETOS_CONFIG_DIR`).

Ported from a LifeOS hook. Origin: an agent tagged a production release mid-feature on its own read of "let's
land it". Release ceremony is the user's call. A solo maintainer can't have a second reviewer approve a
deployment, so this hook plus the project's own release scripts are the production gate.

Runs on PreToolUse for `Bash` and for every MCP tool (`mcp__.*`): an MCP tool that isn't on a configured admin
server returns at once. (The file-tool rule, which stops Write/Edit forging the approval sentinel, is kept so
the hook is safe if those matchers are ever added.)

Config (all paths absolute or starting `~/`):

    {"projects": [{"name": "acme",
                   "scope_dirs": ["~/projects/acme"],
                   "approvals_dir": "~/projects/acme/.prod-approvals",
                   "ceremony_scripts": ["beta_release.sh", "prod_release.sh"],
                   "markers": ["acme-app"],
                   "remote_markers": ["acme-app", "acme-infra"]}],
     "admin_mcp_prefixes": ["mcp__cloud-admin__"]}

  name              shown in block messages.
  scope_dirs        folders the project lives in. A command run from inside one is in scope; so is any command
                    that names the last folder of one (`acme` in `~/projects/acme`, any case), so pick distinctive
                    folder names. Required, at least one.
  approvals_dir     where the user creates go-ahead sentinels. Required. Its last folder name is the sentinel
                    folder: no command or file tool of the agent may write there.
  ceremony_scripts  script names the agent may not run (see below). Optional.
  markers           extra text (any case) that puts a command in scope, such as a repo or org name. Optional.
  remote_markers    text that, found in a git remote URL, says the repo belongs to the project (used by the
                    non-project waiver below). Optional; defaults to the project's folder names and markers.
  admin_mcp_prefixes  MCP server prefixes (`mcp__<server>__`) that run with admin rights. Optional.

No config file: nothing is protected and every call is allowed. A config file that can't be read or parsed,
has the wrong shape, or has a key this hook doesn't know (a typo would silently protect nothing) blocks every
call it sees until it is fixed.

Blocks, when the command or cwd is in a configured project's scope (a project-folder cwd is waived when the
command opens with `cd` into a git repo outside every project, such as a blog):
  - git push of tags (`--tags`, `refs/tags/...`, CalVer refs like v2026.07.13.0900, SemVer refs like
    v1.2.3 or v1.2.3-rc.1), tolerant of global options (`git -C <path> push`, `git -c k=v push`)
  - git push to main/master (a bare ref token only; `feature/main` and `main-fix` are different)
  - gh release create, and `gh api .../releases` writes
  - any workflow dispatch or re-run (`gh workflow run`, `gh api .../dispatches`, `gh run rerun`)
  - `gh api .../pending_deployments` (deployment self-approval)
  - the project's ceremony scripts, by NAME in any command chunk, unless that chunk is a recognised
    read-only inspection. Wrappers (timeout, sudo, expect, xargs, newlines) are unbounded, so the default is
    block, not an allowlist of invokers.
  - the approvals folder, same chunk logic. Never unlockable by a sentinel.
Blocks every call on a configured admin MCP server that is not positively read-only: such a proxy runs with
admin rights from any cwd, so this lane is not scoped by command or cwd. The read-only recogniser knows the AWS
MCP proxy's tools (`aws___call_aws`, `aws___run_script` and its documentation tools); any other tool on a
configured server is gated.

The user's go-ahead: the user creates <approvals_dir>/<tag-or-action> (for example
`touch ~/projects/acme/.prod-approvals/v2026.07.13.0900`). Valid 30 minutes, single use: using it renames
it to <name>.used-<ms> (an audit record, never deleted). Tag pushes and release scripts that name a tag use
that tag; a bare main push uses `push-main`; any other gated action uses `dispatch`; an admin MCP tool uses
`<server>-<tool>` (for example `aws-run_script` for `mcp__aws-mcp__`: the server name, minus a trailing
`-mcp`). The block message prints the exact name. A command in scope of several projects needs the sentinel in
each of their approvals folders; an admin MCP call uses the first project's folder.

Fails closed:
  - Any error inside the hook blocks (run() denies).
  - If the sentinel can't be archived, the call is denied: single use can't be guaranteed.
  - Admin MCP payloads nested deeper than 6 levels, or with more than 256 strings, are not classifiable, so
    they are gated.
  - The run_script bare-call check also sees calls nested inside other calls (`print(x(...))`).
  - A non-string `command`, or a non-string `cwd`, is denied rather than guessed at.
  - The file-tool rule also covers `notebook_path` (NotebookEdit).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jetos_hook import config_dir, context, deny, run  # noqa: E402

APPROVAL_TTL_MS = 30 * 60 * 1000
CONFIG_FILE = "release-gate.json"
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
I = re.I | re.A
A = re.A


def home_dir() -> str:
    return os.environ.get("HOME") or ""


def config_path() -> str:
    return os.path.join(config_dir(), CONFIG_FILE)


# ---------------------------------------------------------------------------
# Config. Parsed on every call (a few hundred bytes), so editing it takes effect at once.
# ---------------------------------------------------------------------------
class ConfigError(Exception):
    """The config file exists but can't be used. The message says what is wrong."""


@dataclass(frozen=True)
class Project:
    name: str
    scope_dirs: tuple          # absolute, normalised
    text_re: re.Pattern        # any match in a command puts it in this project's scope
    waiver_re: re.Pattern      # any match in a command refuses the non-project waiver
    remote_re: re.Pattern      # any match in a git remote URL: the repo belongs to this project
    script_re: re.Pattern | None
    approvals_dir: str         # absolute
    approvals_shown: str       # as written in the config, for the hint the user copies
    sentinel_base: str         # last folder name of approvals_dir
    sentinel_token: re.Pattern  # the folder name in command text
    sentinel_path: re.Pattern   # the folder name in a file-tool path


@dataclass(frozen=True)
class Config:
    projects: tuple
    mcp_prefixes: tuple


def expand_path(value: str, where: str) -> str:
    path = os.path.join(home_dir(), value[2:]) if value == "~" or value.startswith("~/") else value
    if not os.path.isabs(path):
        raise ConfigError(f"{where} must be an absolute path or start with ~/ (got {value!r})")
    return os.path.normpath(path)


def text_list(obj: dict, key: str, where: str, required: bool = False) -> list:
    if key not in obj:
        if required:
            raise ConfigError(f"{where} needs {key!r}")
        return []
    v = obj[key]
    if not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() for x in v):
        raise ConfigError(f"{where}: {key!r} must be a list of non-empty text")
    if required and not v:
        raise ConfigError(f"{where}: {key!r} must not be empty")
    return [x.strip() for x in v]


def alternation(words, flags) -> re.Pattern:
    return re.compile("|".join(re.escape(w) for w in words), flags)


def parse_project(obj, n: int) -> Project:
    where = f"projects[{n}]"
    if not isinstance(obj, dict):
        raise ConfigError(f"{where} must be an object")
    unknown = sorted(set(obj) - {"name", "scope_dirs", "approvals_dir", "ceremony_scripts", "markers",
                                 "remote_markers"})
    if unknown:
        raise ConfigError(f"{where} has unknown key(s) {', '.join(map(repr, unknown))}")
    name = obj.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError(f"{where} needs a non-empty text 'name'")
    where = f"projects[{n}] ({name.strip()})"
    scope_written = text_list(obj, "scope_dirs", where, required=True)
    scope_dirs = tuple(expand_path(d, f"{where}: scope_dirs entry") for d in scope_written)
    if any(d == "/" for d in scope_dirs):
        raise ConfigError(f"{where}: a scope_dirs entry may not be the root folder")
    approvals_written = obj.get("approvals_dir")
    if not isinstance(approvals_written, str) or not approvals_written.strip():
        raise ConfigError(f"{where} needs a non-empty text 'approvals_dir'")
    approvals_written = approvals_written.strip().rstrip("/") or "/"
    approvals_dir = expand_path(approvals_written, f"{where}: approvals_dir")
    base = os.path.basename(approvals_dir)
    if not base:
        raise ConfigError(f"{where}: approvals_dir may not be the root folder")
    scripts = text_list(obj, "ceremony_scripts", where)
    if any(re.search(r"[\s;|&]", s) for s in scripts):
        raise ConfigError(f"{where}: ceremony_scripts are script names with no spaces or ; | & in them")
    markers = text_list(obj, "markers", where)
    folder_names = [os.path.basename(d) for d in scope_dirs]
    remote = text_list(obj, "remote_markers", where) if "remote_markers" in obj else folder_names + markers
    text_words = folder_names + markers + [approvals_dir, approvals_written]
    # The old hook refused the waiver on the sentinel folder's name without its leading dot.
    waiver_words = folder_names + markers + remote + [base.lstrip(".") or base]
    return Project(
        name=name.strip(),
        scope_dirs=scope_dirs,
        text_re=alternation(text_words, I),
        waiver_re=alternation(waiver_words, I),
        remote_re=alternation(remote, I) if remote else re.compile(r"(?!)"),
        script_re=re.compile("(?:" + "|".join(re.escape(s) for s in scripts) + r")(?!\w)", A) if scripts else None,
        approvals_dir=approvals_dir,
        approvals_shown=approvals_written,
        sentinel_base=base,
        # Path boundary, so `.prod-approvals-backup` (a different path) never matches.
        sentinel_token=re.compile(re.escape(base) + r"(?:/|\s|['\"]|\Z)", A),
        sentinel_path=re.compile(re.escape(base) + r"(?:/|\Z)", A),
    )


def parse_config(data) -> Config:
    if not isinstance(data, dict):
        raise ConfigError("must hold one JSON object")
    unknown = sorted(set(data) - {"projects", "admin_mcp_prefixes"})
    if unknown:
        raise ConfigError(f"has unknown key(s) {', '.join(map(repr, unknown))}")
    projects = data.get("projects", [])
    if not isinstance(projects, list):
        raise ConfigError("'projects' must be a list")
    parsed = tuple(parse_project(p, i) for i, p in enumerate(projects))
    prefixes = text_list(data, "admin_mcp_prefixes", "config")
    for p in prefixes:
        if not re.fullmatch(r"mcp__[A-Za-z0-9_.-]+__", p):
            raise ConfigError(f"admin_mcp_prefixes entry {p!r} must look like 'mcp__<server>__'")
    if prefixes and not parsed:
        raise ConfigError("admin_mcp_prefixes needs at least one project, whose approvals_dir holds the "
                          "user's go-ahead for admin MCP calls")
    return Config(parsed, tuple(prefixes))


def load_config() -> Config | None:
    """None when there is no config file (nothing protected). ConfigError when it exists but can't be used."""
    path = config_path()
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise ConfigError(f"can't be read ({type(e).__name__})")
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise ConfigError(f"isn't valid JSON ({e})")
    return parse_config(data)


def mcp_label(prefix: str) -> str:
    """`mcp__aws-mcp__` -> `aws`: the server name, minus a trailing -mcp / _mcp."""
    server = prefix[len("mcp__"):-2]
    for suffix in ("-mcp", "_mcp"):
        if server.endswith(suffix) and len(server) > len(suffix):
            return server[:-len(suffix)]
    return server


# ---------------------------------------------------------------------------
# Approval sentinel: one helper for the Bash release lane and the admin MCP lane.
# ---------------------------------------------------------------------------
def approval_status(tag: str, approvals_dir: str) -> str:
    """'fresh' | 'expired' | 'absent'."""
    sentinel = os.path.join(approvals_dir, tag)
    if not os.path.exists(sentinel):
        return "absent"
    age_ms = (time.time() - os.stat(sentinel).st_mtime) * 1000
    return "expired" if age_ms >= APPROVAL_TTL_MS else "fresh"


def archive_approval(tag: str, approvals_dir: str) -> bool:
    """A fresh sentinel is archived, never deleted. False when it can't be."""
    sentinel = os.path.join(approvals_dir, tag)
    try:
        os.rename(sentinel, f"{sentinel}.used-{int(time.time() * 1000)}")
    except OSError:
        return False
    return True


def approval_decision(tag: str, approvals_dirs: list, block_message: str):
    """None-or-Decision for a gated action: the user's go-ahead (a fresh sentinel in every folder) lets it
    through once, otherwise deny."""
    dirs = list(dict.fromkeys(approvals_dirs))
    for d in dirs:
        status = approval_status(tag, d)
        if status == "expired":
            return deny(f"release_gate: approval for {tag} expired (over 30 min). Ask the user to re-approve.")
        if status == "absent":
            return deny(block_message)
    for d in dirs:
        if not archive_approval(tag, d):
            return deny(f"release_gate: the user's approval for {tag} exists but could not be archived, so "
                        f"single use can't be guaranteed. Check permissions on {d}.")
    return context(f"release_gate: approval sentinel for {tag} consumed, proceeding.")


def approve_hint(tag: str, shown_dirs: list) -> str:
    steps = " && ".join(f"mkdir -p {d} && touch {d}/{tag}" for d in dict.fromkeys(shown_dirs))
    return f"The user approves by running: {steps}\n(valid 30 min, single-use)."


# ---------------------------------------------------------------------------
# Non-project repo waiver. A session launched at a project root keeps cwd there for every Bash call, so
# pushing an unrelated repo (a blog) to master was blocked like a release. The cwd-only scope is waived when
# the command OPENS with a single `cd` into a git repo outside every project's folders, with no project
# remote, and nothing after that cd can reach outside the repo. Anything unclear returns False (scoped). It
# never waives a command whose text names a project.
# ---------------------------------------------------------------------------
WAIVER_OPEN = re.compile(r"\s*cd\s+(~/[\w./-]+|/[\w./-]+)\s*(?:&&|;|\n)([\s\S]*)\Z", A)
WAIVER_SECOND_DIR = re.compile(r"\b(?:cd|pushd|popd)\b", A)
WAIVER_RETARGET = re.compile(r"\s-C\b|--git-dir|--work-tree|GIT_DIR|GIT_WORK_TREE|\s-R\b|--repo\b", A)
WAIVER_ESCAPE = re.compile(r"\.\.|~|\$|`|(?:^|[\s=:])/", A)


def run_git(args: list[str]) -> tuple[int, str]:
    """Run git; (exit code, stdout). Any failure is (1, '')."""
    try:
        r = subprocess.run(["git", *args], capture_output=True, text=True, timeout=10)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def under_dir(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def path_forms(path: str) -> list:
    """The path as given and with symlinks resolved (it may not exist)."""
    return list(dict.fromkeys([os.path.normpath(path), os.path.realpath(path)]))


def in_project_dirs(cfg: Config, path: str) -> bool:
    forms = path_forms(path)
    return any(under_dir(f, d) or under_dir(f, os.path.realpath(d)) for p in cfg.projects for d in p.scope_dirs
               for f in forms)


def cwd_in_project(project: Project, cwd: str) -> bool:
    if not cwd:
        return False
    forms = path_forms(cwd) if os.path.isabs(cwd) else [cwd]
    return any(under_dir(f, d) or under_dir(f, os.path.realpath(d)) for d in project.scope_dirs for f in forms)


def non_project_repo_waiver(cmd: str, cfg: Config, git=run_git) -> bool:
    try:
        if any(p.waiver_re.search(re.sub(r"[\"'\\]", "", cmd)) for p in cfg.projects):
            return False
        m = WAIVER_OPEN.match(cmd)
        if not m:
            return False
        raw_target, rest = m.group(1), m.group(2)
        if ".." in raw_target:
            return False
        if WAIVER_SECOND_DIR.search(rest) or WAIVER_RETARGET.search(rest) or WAIVER_ESCAPE.search(rest):
            return False
        target = os.path.realpath(
            os.path.join(home_dir(), raw_target[2:]) if raw_target.startswith("~/") else raw_target, strict=True)
        if in_project_dirs(cfg, target):
            return False
        code, top = git(["-C", target, "rev-parse", "--show-toplevel"])
        if code != 0 or in_project_dirs(cfg, os.path.realpath(top.strip(), strict=True)):
            return False
        code, remotes = git(["-C", target, "remote", "-v"])
        if code != 0:
            return False
        return not any(p.remote_re.search(remotes) for p in cfg.projects)
    except (OSError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Admin MCP classification. Every call on this path executes with admin rights, so classification is
# affirmative: a call passes only when positively recognised as read-only. Names arrive as
# mcp__<server>__aws___<tool> (the AWS MCP proxy's shape); anything else on the server is gated.
# ---------------------------------------------------------------------------
# The ONLY tools that pass on name alone: an explicit allowlist, never a verb heuristic, because
# aws___get_presigned_url is "get"-named yet mints S3 upload URLs.
AWS_READ_TOOLS = re.compile(
    r"retrieve_skill|search_documentation|read_documentation|list_regions|get_regional_availability|get_tasks", A)
# Credential/URL minting is never auto-passed, even when read-shaped.
CRED_MINT = re.compile(
    r"session[-_]?token|federation[-_]?token|presign|authorization[-_]?token|login[-_]?password|assume[-_]?role"
    r"|web[-_]?identity|import[-_]?key|saml", I)
# Read-shaped operation names. Case-sensitive on purpose: kebab/snake forms are all-lowercase with a separator
# ("describe-instances", "list_buckets"), camel forms are TitleCase ("DescribeInstances"), so "getawaydeleteall"
# can't ride the "get" prefix.
READ_OP_KEBAB_SNAKE = re.compile(
    r"(?:batch[-_]?get|describe|get|head|list|lookup|search|retrieve|read|check|estimate|preview)(?:[-_][\w-]+)?"
    r"|(?:query|scan|ls|help|wait)", A)
READ_OP_CAMEL = re.compile(
    r"(?:BatchGet|Describe|Get|Head|List|Lookup|Search|Retrieve|Read|Check|Estimate|Preview)(?:[A-Z0-9]\w*)?"
    r"|(?:Query|Scan)", A)
OPERATION_KEY = re.compile(r"(?:operation(?:_?name)?|action|api(?:_?operation)?)", I)
AWS_SERVICE_TOKEN = re.compile(r"[a-z0-9-]+", A)
SHELL_CHAINING = re.compile(r"[;&|<>`$\\\n(){}]")


def is_read_op(s: str) -> bool:
    return bool(READ_OP_KEBAB_SNAKE.fullmatch(s) or READ_OP_CAMEL.fullmatch(s)) and not CRED_MINT.search(s)


class Unclassifiable(Exception):
    """The payload is too large or too deep to be fully examined, so it can't be called read-only."""


def collect_strings(v, out: list[str] | None = None, depth: int = 0) -> list[str]:
    out = [] if out is None else out
    if depth > 6 or len(out) > 256:
        raise Unclassifiable
    if isinstance(v, str):
        out.append(v)
    elif isinstance(v, list):
        for x in v:
            collect_strings(x, out, depth + 1)
    elif isinstance(v, dict):
        for x in v.values():
            collect_strings(x, out, depth + 1)
    return out


def call_aws_is_read_only(tool_input) -> bool:
    """call_aws: every AWS-CLI-shaped string and every operation-style param must be read-shaped, and at
    least one such candidate must exist. Chaining characters or an unrecognised schema gate it."""
    candidates = 0
    for s in collect_strings(tool_input):
        if not re.match(r"\s*aws\s", s, A):
            continue
        candidates += 1
        if SHELL_CHAINING.search(s) or CRED_MINT.search(s):
            return False
        toks = s.strip().split()
        svc = toks[1] if len(toks) > 1 else ""
        act = toks[2] if len(toks) > 2 else ""
        if not AWS_SERVICE_TOKEN.fullmatch(svc) or not is_read_op(act):
            return False
    if isinstance(tool_input, dict):
        for k, v in tool_input.items():
            if not OPERATION_KEY.fullmatch(k):
                continue
            if not isinstance(v, str):
                return False
            candidates += 1
            if not is_read_op(v.strip()):
                return False
    return candidates > 0


# run_script: arbitrary Python running with admin rights. An AFFIRMATIVE grammar: every import, attribute call
# and bare call must be recognised as read-only or inert, and no indirection primitive may appear.
# Over-blocking a fancy read script is the accepted cost; the fix is a plainer script or a sentinel from the user.
SCRIPT_HARD_BANS = [
    re.compile(r"[^\x00-\x7F]"),      # non-ASCII: homoglyph / fullwidth identifier smuggling
    re.compile(r"\\\r?\n"),           # line continuation hides `name \<newline>(...)`
    re.compile(r"[)\]]\s*\("),        # call-of-expression: `(x.delete_y)()`, `[m][0]()`
    re.compile(r"__"),                # dunders: __import__, __getattribute__
    re.compile(r"\b(?:getattr|setattr|delattr|eval|exec|globals|locals|vars|breakpoint|input|open|iter|next|map|filter)\b", A),
    re.compile(r"\b(?:importlib|subprocess|os|sys|builtins|socket|requests|urllib|httpx|pickle|marshal|shlex|pty|ctypes"
               r"|functools|operator|threading|concurrent|multiprocessing|asyncio|base64|codecs)\b", A),
]
SCRIPT_IMPORT_ALLOW = {"boto3", "botocore", "json", "datetime", "time", "re", "collections", "math"}
# Inert helpers. Deliberately absent: update/add/copy/delete/put/pop/remove and any name a boto3 client,
# resource or transfer manager could read as a mutation.
SCRIPT_METHOD_ALLOW = re.compile(
    r"paginate|build_full_result|wait|can_paginate|client|resource|Session|append|join|split|splitlines|strip|lstrip"
    r"|rstrip|startswith|endswith|lower|upper|title|replace|format|items|keys|values|sort|reverse|index|count|group"
    r"|groups|match|fullmatch|findall|finditer|sub|dumps|loads|isoformat|strftime|strptime|now|utcnow|today"
    r"|fromtimestamp|fromisoformat|timestamp|total_seconds|astimezone|date|timedelta|timezone|datetime|sleep"
    r"|setdefault|most_common|Counter|defaultdict|OrderedDict", A)
# Bare calls: inert builtins, common exception types, keywords that can precede "(". No map/filter/iter/next,
# no type/getattr/eval family, no user-defined functions: single linear scripts only, by design.
SCRIPT_BARE_ALLOW = re.compile(
    r"print|len|str|int|float|bool|list|dict|set|tuple|sorted|reversed|enumerate|range|zip|min|max|sum|any|all|round"
    r"|abs|repr|isinstance|Counter|defaultdict|OrderedDict|Exception|ValueError|KeyError|TypeError|IndexError"
    r"|RuntimeError|StopIteration|AttributeError|ZeroDivisionError|if|elif|while|return|yield|assert|not|and|or|in"
    r"|is|except|else|for|with|try|raise|pass|del|lambda", A)
SCRIPT_METHOD_CALL = re.compile(r"\.\s*([A-Za-z_]\w*)\s*\(", A)
# Lookbehind rather than a consumed character, so `print(x(...))` checks `x` as well as `print`.
SCRIPT_BARE_CALL = re.compile(r"(?<![.\w])([A-Za-z_]\w*)\s*\(", A)
IMPORT_LINE = re.compile(r"(?:import|from)\s", A)
FROM_IMPORT = re.compile(r"from\s+([\w.]+)\s+import\b", A)
PLAIN_IMPORT = re.compile(r"import\s+(.+)", A)


def script_is_read_only(tool_input) -> bool:
    text = "\n".join(collect_strings(tool_input))
    if not re.search(r"\S", text):
        return False
    if any(ban.search(text) for ban in SCRIPT_HARD_BANS) or CRED_MINT.search(text):
        return False
    for line in text.split("\n"):
        t = line.strip()
        if not IMPORT_LINE.match(t):
            continue
        frm = FROM_IMPORT.match(t)
        if frm:
            mods = [frm.group(1)]
        else:
            im = PLAIN_IMPORT.fullmatch(t)
            if not im:
                return False
            mods = [(m.strip().split() or [""])[0] for m in im.group(1).split(",")]
        if any(m.split(".")[0] not in SCRIPT_IMPORT_ALLOW for m in mods):
            return False
    for m in SCRIPT_METHOD_CALL.finditer(text):
        if not SCRIPT_METHOD_ALLOW.fullmatch(m.group(1)) and not is_read_op(m.group(1)):
            return False
    for m in SCRIPT_BARE_CALL.finditer(text):
        if not SCRIPT_BARE_ALLOW.fullmatch(m.group(1)):
            return False
    return True


def mcp_lane(cfg: Config, prefix: str, tool_name: str, tool_input):
    op = tool_name[len(prefix):]
    short_op = re.sub(r"^aws___", "", op)
    if AWS_READ_TOOLS.fullmatch(short_op):
        return None
    try:
        if short_op == "call_aws":
            is_read = call_aws_is_read_only(tool_input)
        elif short_op == "run_script":
            is_read = script_is_read_only(tool_input)
        else:
            is_read = False
    except Unclassifiable:
        is_read = False
    if is_read:
        return None
    # Gated: mutation, credential/URL minting, unknown tool, or an unclassifiable payload.
    label = mcp_label(prefix)
    tag = re.sub(r"[^\w.-]+", "-", f"{label}-{short_op}", flags=A)[:64]
    preview = json.dumps(tool_input if tool_input is not None else {}, separators=(",", ":"))[:160]
    return approval_decision(
        tag,
        [cfg.projects[0].approvals_dir],
        f'release_gate: BLOCKED. {prefix[len("mcp__"):-2]} is a configured admin MCP server (it runs with admin '
        f'rights) and "{op}" is not a recognized read-only call.\n'
        f"Tool: {tool_name}  Input: {preview}\n{approve_hint(tag, [cfg.projects[0].approvals_shown])} Reads "
        "(docs/search, list_regions, get_tasks, read-only call_aws/run_script) pass without approval.")


# ---------------------------------------------------------------------------
# Bash lane. Split at statement boundaries (newlines included: a multi-line script is many commands). A gated
# TOKEN in a chunk passes only if that chunk is a recognised read-only inspection; enumeration goes on the
# small stable READER side, never the invoker side.
# ---------------------------------------------------------------------------
CHUNK_SPLIT = re.compile(r"[\n;|&]+")
SCRIPT_READER = re.compile(
    r"\s*(?:shellcheck|cat|bat|less|more|head|tail|wc|grep|rg|diff|stat|file|md5|shasum|ls"
    r"|git\s+(?:add|commit|diff|show|status|log|checkout|restore|mv|rm)|gh\s+(?:pr|issue))\b", A)
SENTINEL_READER = re.compile(r"\s*(?:ls|cat|bat|less|more|head|tail|stat|file|find|grep|rg|wc|test|\[\[?)\b", A)

# git push of tags, `git` with any global options before `push` (-C, -c, ...). CalVer refs need the trailing
# time-segment dot so date-shaped BRANCH names (v2026.07.13-hotfix) don't false-positive.
TAG_PUSH = re.compile(
    r"\bgit\b[^\n]*?\bpush\b(?=[\s\S]*?(refs/tags/|--tags\b|\sv\d{4}\.\d{2}\.\d{2}\.|\sv\d+\.\d+\.\d+(?:-[a-z]+\.\d+)?\b))", A)
RELEASE_CREATE = re.compile(r"\bgh\s+release\s+create\b", A)
# gh api .../releases with any write-ish flag (creation via the raw API).
RELEASE_API = re.compile(r"\bgh\s+api\b[^\n]*/releases\b[^\n]*(?:\s-[fF]\b|--method\b|--input\b|-X\b)", A)
# ANY dispatch or re-run in scope: workflow name, numeric-id dispatch, or a re-run of an existing run.
PROD_DISPATCH = re.compile(
    r"\bgh\s+workflow\s+run\b|\bgh\s+api\b[^\n]*/dispatches\b|\bgh\s+run\s+rerun\b|\bgh\s+api\b[^\n]*/rerun\b", A)
SELF_APPROVE = re.compile(r"\bgh\s+api\b[^\n]*pending_deployments", A)
# git push to main/master: a bare ref token only (`feature/main` and `main-fix` don't match).
MAIN_PUSH = re.compile(r"\bgit\b[\s\S]*?\bpush\b[^\n;|&]*(?<![\w/.-])(?:main|master)(?![\w/.-])", A)
CALVER_TAG = re.compile(r"v\d{4}\.\d{2}\.\d{2}\.\d{4}(?:-rc\.\d+)?", A)
SEMVER_TAG = re.compile(r"v\d+\.\d+\.\d+(?:-[a-z]+\.\d+)?", A)


def file_tool_lane(cfg: Config, tool_input):
    paths = [tool_input.get(k) for k in ("file_path", "notebook_path")] if isinstance(tool_input, dict) else []
    if any(not isinstance(p, str) for p in paths if p is not None):
        return deny("release_gate: a file tool's path is not text, so it can't be checked. Fix the call.")
    if any(p and pr.sentinel_path.search(p) for p in paths for pr in cfg.projects):
        return deny("release_gate: the prod-approval sentinel is created by the user only. File tools may not "
                    "touch it.")
    return None


def scoped_projects(cfg: Config, command: str, cwd: str, git) -> list:
    """The projects this command is in scope of: it names them, or runs from inside them (and the non-project
    waiver doesn't apply). The waiver is only worked out when a cwd needs it, because it runs git."""
    in_cwd = [p for p in cfg.projects if cwd_in_project(p, cwd)]
    waived = bool(in_cwd) and non_project_repo_waiver(command, cfg, git)
    return [p for p in cfg.projects if p.text_re.search(command) or (p in in_cwd and not waived)]


def bash_lane(cfg: Config, command: str, cwd: str, git):
    scoped = scoped_projects(cfg, command, cwd, git)
    if not scoped:
        return None
    chunks = CHUNK_SPLIT.split(command)
    script_violation = any(p.script_re and p.script_re.search(c) and not SCRIPT_READER.match(c)
                           for p in scoped for c in chunks)
    sentinel_write = any(p.sentinel_token.search(c) and not SENTINEL_READER.match(c) for p in scoped for c in chunks)
    if sentinel_write:
        # Never sentinel-unlockable: that would be circular.
        return deny("release_gate: the prod-approval sentinel is created by the user only. Do not create, "
                    "change or remove anything in the approvals folder.")
    main_push = bool(MAIN_PUSH.search(command))
    matched = (TAG_PUSH.search(command) or RELEASE_CREATE.search(command) or RELEASE_API.search(command)
               or PROD_DISPATCH.search(command) or SELF_APPROVE.search(command) or main_push or script_violation)
    if not matched:
        return None
    # A tag named in the command selects its own sentinel; a bare main push uses "push-main"; else "dispatch".
    tag_match = CALVER_TAG.search(command) or SEMVER_TAG.search(command)
    tag = tag_match.group(0) if tag_match else ("push-main" if main_push else "dispatch")
    return approval_decision(
        tag,
        [p.approvals_dir for p in scoped],
        f"release_gate: BLOCKED. Production release action in {', '.join(p.name for p in scoped)} requires the "
        f"user's explicit approval.\nAction: {command[:160]}\n"
        f"{approve_hint(tag, [p.approvals_shown for p in scoped])} Full validation on a pre-production "
        "environment comes first.")


def check(event: dict, git=None):
    git = git or run_git
    try:
        cfg = load_config()
    except ConfigError as e:
        return deny(f"release_gate: {config_path()} {e}. Every call it sees is blocked until the file is "
                    'fixed or removed. Shape: {"projects": [{"name", "scope_dirs", "approvals_dir", '
                    '"ceremony_scripts"}], "admin_mcp_prefixes": []}. See hooks/README.md.')
    if cfg is None or not (cfg.projects or cfg.mcp_prefixes):
        return None
    tool_name = event.get("tool_name") or ""
    tool_input = event.get("tool_input")
    if not isinstance(tool_name, str):
        return deny("release_gate: tool_name is not text, so this call can't be checked.")
    if tool_name in FILE_TOOLS:
        return file_tool_lane(cfg, tool_input)
    for prefix in cfg.mcp_prefixes:
        if tool_name.startswith(prefix):
            return mcp_lane(cfg, prefix, tool_name, tool_input)
    if tool_name != "Bash":
        return None
    command = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
    cwd = event.get("cwd")
    cwd = "" if cwd is None else cwd
    if command is None:
        command = ""
    if not isinstance(command, str) or not isinstance(cwd, str):
        return deny("release_gate: the Bash command or cwd is not text, so it can't be checked. Fix the call.")
    return bash_lane(cfg, command, cwd, git)


if __name__ == "__main__":
    raise SystemExit(run(check, "PreToolUse"))
