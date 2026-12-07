"""Decide whether a Bash command or a file access may go ahead. PreToolUse on Bash, Write, Edit, MultiEdit and Read.

A Bash command meets three inspectors, in this order:

  command rules  data/security_patterns.json, "bash". The line is taken apart the way a shell reads it (quotes,
                 pipes, ; && ||, subshells, $(...), backticks, heredocs, and the script handed to sh -c, eval or
                 ssh), and every simple command in it is checked on its own, from its command word: in
                 `echo 'rm -rf /'` only echo runs, and in `ls; rm -rf ~` rm does. Leading VAR=value assignments and
                 wrappers (sudo, env, xargs, nohup, time...) are skipped first. A rule is a regex and a reason:
                 "blocked" denies, "confirm" asks, "alert" allows and logs. A "trusted" rule exempts only the one
                 command it matches, never the commands around it, so `playwright-cli x; rm -rf /` is denied.
  outbound       built in. Denies a shell reading its script from a pipe (`curl ... | sh`), a download piped into an
                 interpreter or run straight as code (`bash <(curl ...)`), and a literal credential anywhere in a
                 command that can send data off the machine. Logs other outbound channels: uploads, raw sockets,
                 mail, inline interpreter code.
  inline code    built in. Denies inline python, perl, ruby or php code (python3 -c, python3 - <<EOF, perl -e,
                 ruby -e, php -r) from any word of any command, so `docker run img python3 -c ...`, `uv run python
                 -c ...` and `find -exec python3 -c` count, and in a shell script a heredoc writes. The user's
                 permission deny list forbids that code, but Claude Code matches it only at a command's front.

Read, Write, Edit and MultiEdit meet the path rules ("paths"): zeroAccess denies any access, readOnly denies writes,
confirmAccess asks on any access, confirmWrite asks on writes, alertAccess logs, and noDelete denies a delete (no
tool deletes a file, so only callers of inspect_path() see it). A path is matched as given (~ expanded, .. resolved)
and through its symlinks. A shell redirect that writes to a path meets the same write rules. A Write, Edit or
MultiEdit that puts inline python, perl, ruby or php code into a shell script (a .sh-like name or a shell #! line)
asks first.

deny beats ask beats allow. An alert never blocks; it goes to the hook log with the inspector that raised it.
Fails closed: a missing, unreadable or invalid rules file, or input of the wrong shape, raises, and
jetos_hook.run() turns that into a deny.

    python3 security_pipeline.py --status    load and validate the rules, and count them
"""
from __future__ import annotations

import functools
import json
import os
import re
import sys
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from jetos_hook import ask, deny, log_event, run  # noqa: E402

PATTERNS_PATH = os.path.join(HERE, "data", "security_patterns.json")
TOP_KEYS = ("about", "fragments", "bash", "paths")
BASH_LISTS = ("trusted", "blocked", "confirm", "alert")
PATH_LISTS = ("zeroAccess", "readOnly", "noDelete", "confirmAccess", "confirmWrite", "alertAccess")
RULE_KEYS = ("pattern", "reason", "scope")
SCOPES = ("each", "line")  # each simple command (the default), or the whole command line as typed
LEVEL_ACTION = {"blocked": "deny", "confirm": "ask", "alert": "alert"}
SEVERITY = {"allow": 0, "alert": 1, "ask": 2, "deny": 3}
PATH_TOOLS = ("Read", "Write", "Edit", "MultiEdit")
PATH_PREFIXES = ("/", "~/", "**/")
FRAGMENT = re.compile(r"\{\{(\w+)\}\}")
MAX_DEPTH = 24
HOOK = "security_pipeline.py"

DENY_TEXT = "JetOS security blocked this: {}"
ASK_TEXT = "JetOS security check: {}\n\nAllow it?"
ALERT_SUFFIX = " (allowed, logged)"


@dataclass(frozen=True)
class Finding:
    action: str = "allow"  # allow | alert | ask | deny
    reason: str = ""


ALLOW = Finding()


def _worse(current: Finding, new: Finding) -> Finding:
    return new if SEVERITY[new.action] > SEVERITY[current.action] else current


# ---- the rules file -----------------------------------------------------------------------------------

def load_patterns(path: str | None = None) -> dict:
    with open(path or PATTERNS_PATH, encoding="utf-8") as f:
        config = json.load(f)
    return validate(config)


def validate(config) -> dict:
    """The config, unchanged, if every part of it is well formed; raises ValueError otherwise."""
    if not isinstance(config, dict):
        raise ValueError("the rules file must hold a JSON object")
    unknown = sorted(set(config) - set(TOP_KEYS))
    if unknown:
        raise ValueError(f"unknown keys in the rules file: {unknown}")
    _bash_rules(config)
    _path_rules(config)
    return config


@functools.lru_cache(maxsize=1024)
def _regex(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.IGNORECASE)


def _expand(pattern: str, fragments: dict) -> str:
    """Replace each {{NAME}} with its fragment, as a group. Fragments may use earlier fragments."""
    for _ in range(8):
        names = FRAGMENT.findall(pattern)
        if not names:
            return pattern
        for name in names:
            if name not in fragments:
                raise ValueError(f"unknown fragment {{{{{name}}}}}")
        pattern = FRAGMENT.sub(lambda m: f"(?:{fragments[m.group(1)]})", pattern)
    raise ValueError("fragments nest too deeply (or refer to each other)")


def _bash_rules(config: dict) -> dict:
    """{level: [(compiled regex, reason, scope)]}. Raises on any malformed or uncompilable rule."""
    bash = config.get("bash")
    if not isinstance(bash, dict):
        raise ValueError("the rules file has no 'bash' object")
    unknown = sorted(set(bash) - set(BASH_LISTS))
    if unknown:
        raise ValueError(f"unknown bash rule lists: {unknown}")
    fragments = config.get("fragments", {})
    if not isinstance(fragments, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                  for k, v in fragments.items()):
        raise ValueError("'fragments' must map names to regex text")
    out = {}
    for level in BASH_LISTS:
        rules = bash.get(level)
        if not isinstance(rules, list):
            raise ValueError(f"bash.{level} must be a list of rules")
        compiled = []
        for rule in rules:
            if not isinstance(rule, dict) or set(rule) - set(RULE_KEYS):
                raise ValueError(f"bash.{level}: a rule must be an object with only {RULE_KEYS}: {rule!r}")
            pattern, reason, scope = rule.get("pattern"), rule.get("reason"), rule.get("scope", "each")
            if not isinstance(pattern, str) or not pattern:
                raise ValueError(f"bash.{level}: a rule has no pattern: {rule!r}")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError(f"bash.{level}: a rule has no reason: {rule!r}")
            if scope not in SCOPES or (level == "trusted" and scope != "each"):
                raise ValueError(f"bash.{level}: bad scope {scope!r}")
            compiled.append((_regex(_expand(pattern, fragments)), reason, scope))
        out[level] = compiled
    return out


def _path_rules(config: dict) -> dict:
    paths = config.get("paths")
    if not isinstance(paths, dict):
        raise ValueError("the rules file has no 'paths' object")
    unknown = sorted(set(paths) - set(PATH_LISTS))
    if unknown:
        raise ValueError(f"unknown path rule lists: {unknown}")
    for name in PATH_LISTS:
        patterns = paths.get(name)
        if not isinstance(patterns, list):
            raise ValueError(f"paths.{name} must be a list")
        for pattern in patterns:
            if not isinstance(pattern, str) or not pattern.startswith(PATH_PREFIXES):
                raise ValueError(f"paths.{name}: each pattern must be text starting with / ~/ or **/: {pattern!r}")
    return paths


# ---- paths --------------------------------------------------------------------------------------------

@functools.lru_cache(maxsize=512)
def _glob(pattern: str, home: str) -> re.Pattern:
    """A path glob as a regex. ~ is the home folder, * stays inside one folder, ** crosses folders, a leading
    **/ also matches no folder at all, and a trailing / matches everything under that folder."""
    text = home + pattern[1:] if pattern.startswith("~") else pattern
    out, i = [], 0
    while i < len(text):
        if text.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif text.startswith("**", i):
            out.append(".*")
            i += 2
        elif text[i] == "*":
            out.append("[^/]*")
            i += 1
        elif text[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(text[i]))
            i += 1
    tail = ".*" if text.endswith("/") else ""
    return re.compile("^" + "".join(out) + tail + "$", re.IGNORECASE | re.DOTALL)


def matches_path(path: str, pattern: str) -> bool:
    return bool(_glob(pattern, os.path.expanduser("~")).match(path))


def _path_forms(path: str, cwd: str | None) -> list[str]:
    """The absolute, normalized path, and where its symlinks lead when that differs."""
    full = os.path.expanduser(path)
    if not os.path.isabs(full):
        full = os.path.join(cwd if isinstance(cwd, str) and cwd else os.getcwd(), full)
    forms = [os.path.normpath(full)]
    try:
        real = os.path.realpath(forms[0])
    except (OSError, ValueError):
        real = forms[0]
    if real != forms[0]:
        forms.append(real)
    return forms


def inspect_path(path: str, action: str, config: dict, cwd: str | None = None) -> Finding:
    """action is read, write or delete."""
    rules = _path_rules(config)
    forms = _path_forms(path, cwd)

    def hit(name):
        return next((p for p in rules[name] if any(matches_path(f, p) for f in forms)), None)

    p = hit("zeroAccess")
    if p:
        return Finding("deny", f"{path} is a secret file, off limits to every tool (rule {p}).")
    if action in ("write", "delete"):
        p = hit("readOnly")
        if p:
            return Finding("deny", f"{path} is read-only for agents (rule {p}).")
    if action == "delete":
        p = hit("noDelete")
        if p:
            return Finding("deny", f"{path} must not be deleted (rule {p}).")
    p = hit("confirmAccess")
    if p:
        return Finding("ask", f"{path} holds connection settings or secrets (rule {p}).")
    if action == "write":
        p = hit("confirmWrite")
        if p:
            return Finding("ask", f"changing {path} changes how Claude Code or git behaves (rule {p}).")
    p = hit("alertAccess")
    if p:
        return Finding("alert", f"File that may hold secrets touched: {path} (rule {p})")
    return ALLOW


# ---- reading a command line ---------------------------------------------------------------------------

@dataclass
class Command:
    """One simple command: its words with quotes removed, redirections, and what feeds or nests in it."""
    words: list = field(default_factory=list)
    redirects: list = field(default_factory=list)  # (operator with any fd, target)
    piped: bool = False                            # its input is the previous command's output
    upstream: list = field(default_factory=list)   # the commands before it in its pipeline
    heredocs: list = field(default_factory=list)   # (body, delimiter was quoted)
    subs: list = field(default_factory=list)       # command lists from $(...), `...`, <(...), >(...)
    depth: int = 0


class TooDeep(Exception):
    pass


SEPARATORS = ("&&", "||", ";;&", ";;", ";&", "|&", "|", ";", "&")
REDIRECT_OPS = ("<<<", "<<-", "<<", "<>", "<&", "<", "&>>", "&>", ">>", ">|", ">&", ">")
ARRAY_START = re.compile(r"^[A-Za-z_]\w*\+?=$")


class _Reader:
    """Enough of the POSIX shell and bash grammar to find every command a line would run. It never runs or expands
    anything: a variable stays as written, and a substitution is read as the commands inside it."""

    def __init__(self, text: str):
        self.s = text
        self.i = 0
        self.pending = []  # heredocs waiting for the end of their line: (delimiter, strip tabs, quoted, command)

    def commands(self, closer: str | None = None, depth: int = 0) -> list:
        if depth > MAX_DEPTH:
            raise TooDeep()
        s = self.s
        out, pipeline = [], []
        state = {"cur": Command(depth=depth), "buf": [], "word": False, "op": None}

        def end_word():
            if state["word"]:
                text = "".join(state["buf"])
                if state["op"] is not None:
                    state["cur"].redirects.append((state["op"], text))
                    state["op"] = None
                else:
                    state["cur"].words.append(text)
            state["buf"], state["word"] = [], False

        def end_command(piped_next: bool):
            nonlocal pipeline
            end_word()
            cur = state["cur"]
            if state["op"] is not None:
                cur.redirects.append((state["op"], ""))
                state["op"] = None
            if cur.words or cur.redirects or cur.subs:
                out.append(cur)
                pipeline.append(cur)
            nxt = Command(depth=depth, piped=piped_next)
            if piped_next:
                nxt.upstream = list(pipeline)
            else:
                pipeline = []
            state["cur"] = nxt

        def add(text: str):
            state["buf"].append(text)
            state["word"] = True

        while self.i < len(s):
            c = s[self.i]
            cur = state["cur"]
            if closer is not None and c == closer:
                self.i += 1
                end_command(False)
                return out
            if c in " \t\r":
                end_word()
                self.i += 1
            elif c == "\n":
                end_command(False)
                self.i += 1
                self._heredoc_bodies()
            elif c == "#" and not state["word"]:
                nl = s.find("\n", self.i)
                self.i = len(s) if nl < 0 else nl
            elif c == "\\":
                nxt = s[self.i + 1:self.i + 2]
                if nxt != "\n":
                    add(nxt)
                self.i += 2
            elif c == "'":
                end = s.find("'", self.i + 1)
                end = len(s) if end < 0 else end
                add(s[self.i + 1:end])
                self.i = end + 1
            elif s.startswith("$'", self.i):
                self.i += 2
                add(self._ansi_c())
            elif c == '"':
                self.i += 1
                add(self._expanding(cur, depth, '"'))
            elif s.startswith("$((", self.i):
                add(self._parenthesized(self.i + 1))
            elif s.startswith("$(", self.i):
                start = self.i
                self.i += 2
                cur.subs.append(self.commands(")", depth + 1))
                add(s[start:self.i])
            elif s.startswith("${", self.i):
                add(self._braced())
            elif c == "`":
                start = self.i
                self.i += 1
                cur.subs.append(self.commands("`", depth + 1))
                add(s[start:self.i])
            elif c in "<>" and s.startswith("(", self.i + 1) and not state["word"]:
                start = self.i
                self.i += 2
                inner = self.commands(")", depth + 1)
                if c == ">" and inner:  # >(cmd) reads what the outer command writes
                    inner[0].piped, inner[0].upstream = True, [cur]
                cur.subs.append(inner)
                add(s[start:self.i])
            elif c in "<>" or s.startswith("&>", self.i):
                fd = ""
                if state["word"] and "".join(state["buf"]).isdigit():
                    fd = "".join(state["buf"])
                    state["buf"], state["word"] = [], False
                else:
                    end_word()
                op = next(o for o in REDIRECT_OPS if s.startswith(o, self.i))
                self.i += len(op)
                if op in ("<<", "<<-"):
                    delimiter, quoted = self._heredoc_word()
                    cur.redirects.append((fd + op, delimiter))
                    self.pending.append((delimiter, op == "<<-", quoted, cur))
                else:
                    state["op"] = fd + op
            elif c in "|&;":
                sep = next(x for x in SEPARATORS if s.startswith(x, self.i))
                self.i += len(sep)
                end_command(sep in ("|", "|&"))
            elif c == "(":
                if state["word"] and ARRAY_START.match("".join(state["buf"])):
                    add(self._parenthesized(self.i))  # name=(a b c) is an array, not a subshell
                elif not state["word"] and not cur.words:
                    self.i += 1
                    inner = self.commands(")", depth + 1)
                    if inner and cur.piped:
                        inner[0].piped, inner[0].upstream = True, list(cur.upstream)
                    out.extend(inner)
                    pipeline.extend(inner)
                else:
                    add(c)
                    self.i += 1
            elif c == ")":  # a stray one (a case pattern, a function's ()) ends the command
                self.i += 1
                end_command(False)
            else:
                add(c)
                self.i += 1
        end_command(False)
        return out

    def _ansi_c(self) -> str:
        s, out = self.s, []
        while self.i < len(s):
            c = s[self.i]
            if c == "\\" and self.i + 1 < len(s):
                out.append(s[self.i + 1] if s[self.i + 1] in "'\\" else s[self.i:self.i + 2])
                self.i += 2
            elif c == "'":
                self.i += 1
                break
            else:
                out.append(c)
                self.i += 1
        return "".join(out)

    def _expanding(self, cur: Command, depth: int, terminator: str | None) -> str:
        """Text in which $(...) and backticks still run: a double-quoted string, or an unquoted heredoc body."""
        s, out = self.s, []
        while self.i < len(s):
            c = s[self.i]
            if terminator is not None and c == terminator:
                self.i += 1
                break
            if c == "\\" and s[self.i + 1:self.i + 2] in ('"', "\\", "$", "`", "\n"):
                if s[self.i + 1] != "\n":
                    out.append(s[self.i + 1])
                self.i += 2
            elif s.startswith("$((", self.i):
                out.append(self._parenthesized(self.i + 1))
            elif s.startswith("$(", self.i):
                start = self.i
                self.i += 2
                cur.subs.append(self.commands(")", depth + 1))
                out.append(s[start:self.i])
            elif s.startswith("${", self.i):
                out.append(self._braced())
            elif c == "`":
                start = self.i
                self.i += 1
                cur.subs.append(self.commands("`", depth + 1))
                out.append(s[start:self.i])
            else:
                out.append(c)
                self.i += 1
        return "".join(out)

    def _parenthesized(self, open_at: int) -> str:
        """The text from self.i through the parenthesis that closes the one at open_at, taken literally."""
        s, level, j = self.s, 0, open_at
        while j < len(s):
            if s[j] == "(":
                level += 1
            elif s[j] == ")":
                level -= 1
                if level == 0:
                    j += 1
                    break
            j += 1
        text, self.i = s[self.i:j], j
        return text

    def _braced(self) -> str:
        s, level, j = self.s, 1, self.i + 2
        while j < len(s) and level:
            level += {"{": 1, "}": -1}.get(s[j], 0)
            j += 1
        text, self.i = s[self.i:j], j
        return text

    def _heredoc_word(self) -> tuple[str, bool]:
        s = self.s
        while self.i < len(s) and s[self.i] in " \t":
            self.i += 1
        out, quoted = [], False
        while self.i < len(s) and s[self.i] not in " \t\r\n;|&<>()":
            c = s[self.i]
            if c in "'\"":
                end = s.find(c, self.i + 1)
                end = len(s) if end < 0 else end
                out.append(s[self.i + 1:end])
                quoted, self.i = True, end + 1
            elif c == "\\":
                out.append(s[self.i + 1:self.i + 2])
                quoted, self.i = True, self.i + 2
            else:
                out.append(c)
                self.i += 1
        return "".join(out), quoted

    def _heredoc_bodies(self):
        """At the start of a line: read the bodies of the heredocs the previous line opened."""
        s = self.s
        while self.pending:
            delimiter, strip_tabs, quoted, cmd = self.pending.pop(0)
            lines = []
            while self.i < len(s):
                nl = s.find("\n", self.i)
                line = s[self.i:len(s) if nl < 0 else nl].rstrip("\r")
                self.i = len(s) if nl < 0 else nl + 1
                if strip_tabs:
                    line = line.lstrip("\t")
                if line == delimiter:
                    break
                lines.append(line)
            body = "\n".join(lines)
            cmd.heredocs.append((body, quoted))
            if not quoted:  # an unquoted heredoc still runs its $(...) and backticks
                inner = _Reader(body)
                inner._expanding(cmd, cmd.depth, None)


# ---- what each command is ------------------------------------------------------------------------------

ASSIGNMENT = re.compile(r"^[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")
RESERVED = {"!", "{", "}", "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "esac", "coproc"}
WRAPPERS = {  # commands that run the rest of the line, with their options that take a separate argument
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-U", "-r", "-t", "-D", "-R", "-T", "--user", "--group", "--host",
             "--prompt", "--close-from", "--other-user", "--role", "--type", "--chdir", "--chroot"},
    "doas": {"-u", "-C"},
    "command": set(), "builtin": set(), "exec": {"-a"}, "nohup": set(), "time": set(), "nice": {"-n"},
    "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"},
    "xargs": {"-n", "-I", "-L", "-P", "-s", "-d", "-E", "-a", "-J", "-R", "-S"},
    "stdbuf": {"-i", "-o", "-e"}, "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "caffeinate": {"-t", "-w"}, "noglob": set(), "nocorrect": set(), "unbuffer": set(), "chronic": set(),
}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "fish", "csh", "tcsh"}
INTERPRETER = re.compile(r"^(?:(python)[\d.]*|(node)(?:js)?|(ruby)|(perl)[\d.]*|(php)[\d.]*|(lua)[\d.]*|"
                         r"(osascript))$")
DOWNLOADERS = {"curl", "wget", "fetch", "aria2c", "http", "https", "httpie", "xh", "xhs"}
SCRIPT_RUNNERS = {"source", ".", "eval"}
SSH_VALUE_OPTIONS = set("BbcDEeFIiJLlmOoPpQRSWw")


def _base(word: str) -> str:
    return word.rsplit("/", 1)[-1] if "/" in word.rstrip("/") else word


def _unwrap(words: list) -> list:
    """The words that run, without leading assignments, reserved words and wrappers like sudo or xargs."""
    i = 0
    while i < len(words):
        if ASSIGNMENT.match(words[i]) or words[i] in RESERVED:
            i += 1
            continue
        name = _base(words[i])
        takes = WRAPPERS.get(name)
        if takes is None:
            break
        j = i + 1
        while j < len(words) and words[j].startswith("-") and words[j] != "-":
            if words[j] == "--":
                j += 1
                break
            j += 2 if words[j] in takes else 1
        if name == "env":
            while j < len(words) and ASSIGNMENT.match(words[j]):
                j += 1
        if name == "timeout" and j < len(words):
            j += 1
        if j >= len(words):
            break  # nothing follows, so the wrapper itself runs (a bare `env` prints the environment)
        i = j
    rest = list(words[i:])
    if rest:
        rest[0] = _base(rest[0])
    return rest


def _text(cmd: Command) -> str:
    """The command as the rules see it: the words that run, then its redirections, one space apart."""
    parts = [" ".join(w.split()) for w in _unwrap(cmd.words)]
    parts += [op + " ".join(target.split()) for op, target in cmd.redirects]
    return " ".join(p for p in parts if p)


def _interpreter(name: str) -> str | None:
    m = INTERPRETER.match(name)
    return next((g for g in m.groups() if g), None) if m else None


def _shell_reads_stdin(args: list) -> bool:
    """A shell with these arguments takes its script from standard input (or from -c's argument)."""
    k = 0
    while k < len(args):
        a = args[k]
        if a == "-":
            return True
        if a == "--":
            return k + 1 >= len(args) or args[k + 1] == "-"
        if a in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            k += 2
            continue
        if a == "--command":
            return True
        if a.startswith("--"):
            k += 1
            continue
        if len(a) > 1 and a[0] in "-+":
            if set(a[1:]) & {"c", "s"}:
                return True
            k += 1
            continue
        return False  # a script file: the pipe is that script's input, not its code
    return True


# family: (letters that hand over the program as text, letters whose value may be the next word, letters whose value
# is only the rest of their own word)
SHORT_OPTIONS = {
    "python": ("c", "WX", ""),
    "node": ("ep", "r", ""),
    "ruby": ("e", "IrCE", "FxKTW"),
    "perl": ("eE", "", "IMmxdDCi"),
    "php": ("rRBE", "dcztf", ""),
    "lua": ("e", "l", ""),
    "osascript": ("e", "ls", ""),
}


def _program(family: str, args: list) -> str:
    """What an interpreter given these arguments runs: "inline" code handed over as text (python -c, perl -e, php -r,
    node --eval), a python -m "module", a "file" named in the arguments, or "stdin" (no script, or -). Reads only the
    interpreter's own options, so `python3 tool.py -c x` runs a file."""
    inline, takes_next, takes_rest = SHORT_OPTIONS[family]
    k = 0
    while k < len(args):
        a = args[k]
        if a == "--":
            k += 1
            break
        if a == "-" or not a.startswith("-"):
            break
        if a.startswith("--"):
            if family == "node" and a.split("=", 1)[0] in ("--eval", "--print"):
                return "inline"
            k += 1
            continue
        for n, letter in enumerate(a[1:], start=1):
            if family == "python" and letter == "m":
                return "module"
            if letter in inline:
                return "inline"
            if letter in takes_next:
                if n == len(a) - 1:
                    k += 1  # nothing follows it in this word, so its value is the next word
                break
            if letter in takes_rest or not letter.isalpha():
                break
        k += 1
    rest = args[k:]
    return "stdin" if not rest or rest[0] == "-" else "file"


def _dash_c_script(args: list) -> str | None:
    for k, a in enumerate(args):
        if a == "--":
            return None
        if len(a) > 1 and a[0] == "-" and a[1] != "-" and "c" in a[1:]:
            return args[k + 1] if k + 1 < len(args) else None
    return None


def _nested_scripts(cmd: Command) -> list:
    """Shell text this command runs as commands: sh -c's argument, eval's, ssh's remote command, or a heredoc or
    here-string fed to a shell that has no script file."""
    words = _unwrap(cmd.words)
    if not words:
        return []
    name, args = words[0].lower(), words[1:]
    if name in SHELLS or name == "su":
        script = _dash_c_script(args)
        if script is not None:
            return [script]
        if name in SHELLS and _shell_reads_stdin(args):
            return [body for body, _ in cmd.heredocs] + [t for op, t in cmd.redirects if op.endswith("<<<")]
        return []
    if name == "eval":
        return [" ".join(args)]
    if name == "ssh":
        k = 0
        while k < len(args) and args[k].startswith("-"):
            k += 2 if len(args[k]) == 2 and args[k][1] in SSH_VALUE_OPTIONS else 1
        return [" ".join(args[k + 1:])] if k + 1 < len(args) else []
    return []


def _walk(commands: list):
    for cmd in commands:
        yield cmd
        for sub in cmd.subs:
            yield from _walk(sub)
        for script in _nested_scripts(cmd):
            yield from _walk(_Reader(script).commands(None, cmd.depth + 1))


@functools.lru_cache(maxsize=64)
def _plan(command: str) -> tuple:
    """Every simple command the line would run, nested ones included, in reading order."""
    return tuple(_walk(_Reader(command).commands()))


# ---- the command rules ---------------------------------------------------------------------------------

WRITE_REDIRECTS = (">", ">>", ">|", "&>", "&>>", "<>")


def _redirect_target(op: str, target: str) -> str | None:
    """The file a redirection writes to, when it writes to one named absolutely."""
    bare = op.lstrip("0123456789")
    if bare not in WRITE_REDIRECTS and not (bare == ">&" and target and not target.isdigit() and target != "-"):
        return None
    for var in ("${HOME}", "$HOME"):
        if target.startswith(var):
            target = "~" + target[len(var):]
    return target if target.startswith(("/", "~")) else None


def inspect_bash(command: str, config: dict) -> Finding:
    """The command rules' verdict on the whole line: the most severe finding of any command in it."""
    rules = _bash_rules(config)
    try:
        commands = _plan(command)
    except TooDeep:
        return Finding("deny", "the command nests shells or substitutions too deeply to check.")
    worst = ALLOW
    for level in ("blocked", "confirm", "alert"):
        for regex, reason, scope in rules[level]:
            if scope == "line" and regex.search(command):
                worst = _worse(worst, Finding(LEVEL_ACTION[level], reason))
    if worst.action == "deny":
        return worst
    for cmd in commands:
        text = _text(cmd)
        if not text or any(regex.search(text) for regex, _, _ in rules["trusted"]):
            continue
        for level in ("blocked", "confirm", "alert"):
            hit = next((reason for regex, reason, scope in rules[level] if scope == "each" and regex.search(text)),
                       None)
            if hit:
                worst = _worse(worst, Finding(LEVEL_ACTION[level], hit))
                break
        if worst.action == "deny":
            return worst
    if "paths" in config:
        for cmd in commands:
            for op, target in cmd.redirects:
                path = _redirect_target(op, target)
                found = inspect_path(path, "write", config) if path else ALLOW
                if found.action in ("deny", "ask"):
                    worst = _worse(worst, Finding(found.action, f"a shell redirect writes to it: {found.reason}"))
    return worst


# ---- the outbound check ---------------------------------------------------------------------------------

SECRETS = (  # (what it is, its shape); the prefixes alone count, since a redacted key is still a pasted key
    ("an Anthropic API key", re.compile(r"sk-ant-[\w-]*")),
    ("an OpenAI project key", re.compile(r"sk-proj-[\w-]*")),
    ("a Stripe live secret key", re.compile(r"\b[rs]k_live_\w*")),
    ("a Stripe test secret key", re.compile(r"\b[rs]k_test_\w*")),
    ("a webhook signing secret", re.compile(r"\bwhsec_\w*")),
    ("private key material", re.compile(r"private[ _-]?keys?\b", re.IGNORECASE)),
    ("a GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,})")),
    ("an AWS access key ID", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("a Slack token", re.compile(r"\bxox[abposr]-[\w-]{10,}")),
    ("a Google API key", re.compile(r"\bAIza[\w-]{35}")),
)
NETWORK_COMMANDS = DOWNLOADERS | {"nc", "ncat", "netcat", "socat", "telnet", "ssh", "scp", "sftp", "rsync", "ftp",
                                  "sendmail", "mail", "mailx", "mutt", "msmtp", "gh", "deno", "bun"}
# Unambiguous tool names, found anywhere in the text (a heredoc'd PR body that shows a curl line counts).
NETWORK_ANYWHERE = re.compile(r"(?<![\w./-])(curl|wget|aria2c|ncat|netcat|socat|telnet|sendmail|scp|sftp|rsync)"
                              r"(?![\w-])", re.IGNORECASE)
CURL_UPLOAD_LONG = ("--data", "--form", "--upload-file", "--json")
CURL_VALUE_LETTERS = set("AbcCdDeEFHKmoQrtTuUwxXyYz")
UPLOAD_METHODS = ("POST", "PUT", "PATCH")
SOCKETS = {"nc", "ncat", "netcat", "socat", "telnet"}
MAILERS = {"sendmail", "mail", "mailx", "mutt", "msmtp"}

PIPED_SHELL = ("a shell that reads its script from a pipe runs whatever the earlier command printed. "
               "Save it to a file, read it, then run the file.")
DOWNLOAD_RUN = "{} would run whatever the server sent. Save the download to a file, read it, then run the file."
SECRET_OUT = ("{} is in a command that runs {}, which can send it off this machine. Load secrets from the Keychain "
              "or an environment variable instead of writing them into a command.")


def _curl_uploads(args: list) -> bool:
    for k, a in enumerate(args):
        if a.startswith(CURL_UPLOAD_LONG):
            return True
        if a.startswith("--request"):
            method = a.split("=", 1)[1] if "=" in a else (args[k + 1] if k + 1 < len(args) else "")
            if method.upper() in UPLOAD_METHODS:
                return True
        elif a.startswith("-") and not a.startswith("--"):
            for n, letter in enumerate(a[1:], start=1):
                if letter in "dFT":
                    return True
                if letter == "X":
                    method = a[n + 1:] or (args[k + 1] if k + 1 < len(args) else "")
                    if method.upper() in UPLOAD_METHODS:
                        return True
                if letter in CURL_VALUE_LETTERS:
                    break  # the rest of the cluster is this option's value
    return False


def _channel(name: str, args: list) -> str | None:
    """The outbound data channel this command opens, if any, in a few words."""
    if name == "curl" and _curl_uploads(args):
        return "an HTTP upload with curl"
    if name == "wget" and any(a.startswith(("--post-data", "--post-file", "--body-data", "--body-file")) or
                              (a.startswith("--method") and (a.split("=", 1)[1] if "=" in a else
                                                             " ".join(args[k + 1:k + 2])).upper() in UPLOAD_METHODS)
                              for k, a in enumerate(args)):
        return "an HTTP upload with wget"
    if name in ("http", "https", "xh", "xhs") and any(a.upper() in UPLOAD_METHODS or re.match(r"^[\w.-]+:?=", a)
                                                      for a in args):
        return f"an HTTP upload with {name}"
    if name in SOCKETS:
        return f"a raw network connection with {name}"
    if name in MAILERS:
        return f"mail sent with {name}"
    if name in ("scp", "sftp") or (name == "rsync" and any(":" in a.split("/")[0] for a in args
                                                          if not a.startswith("-"))):
        return f"a copy to another host with {name}"
    family = _interpreter(name)
    if family and _program(family, args) == "inline":
        return f"inline {name} code"
    return None


def _script_word(args: list) -> str:
    """The argument a shell or interpreter runs as its program."""
    script = _dash_c_script(args)
    if script is not None:
        return script
    return next((a for a in args if not a.startswith("-")), "")


def _name(cmd: Command) -> str:
    words = _unwrap(cmd.words)
    return words[0].lower() if words else ""


def inspect_outbound(command: str) -> Finding:
    """Denies code fed to a shell from a pipe, downloads run as code and secrets in outbound commands; logs the
    other outbound channels."""
    try:
        commands = _plan(command)
    except TooDeep:
        return Finding("deny", "the command nests shells or substitutions too deeply to check.")
    tools, channels = [], []
    for cmd in commands:
        words = _unwrap(cmd.words)
        if not words:
            continue
        name, args = words[0].lower(), words[1:]
        family = _interpreter(name)
        if cmd.piped and name in SHELLS and _shell_reads_stdin(args):
            return Finding("deny", f"Code piped into a shell: {PIPED_SHELL}")
        if cmd.piped and family and _program(family, args) == "stdin" and \
                any(_name(u) in DOWNLOADERS for u in cmd.upstream):
            return Finding("deny", f"A download piped into {name}: {DOWNLOAD_RUN.format(name)}")
        if name in SHELLS or family or name in SCRIPT_RUNNERS:
            sources = list(args) if name in SCRIPT_RUNNERS else [_script_word(args)]
            sources += [t for op, t in cmd.redirects if op.lstrip("0123456789") == "<"]
            if any(re.search(r"\$\(|<\(|`", src) for src in sources) and \
                    any(_name(c) in DOWNLOADERS for sub in cmd.subs for c in _walk(sub)):
                return Finding("deny", f"Downloaded code run directly: {DOWNLOAD_RUN.format(name)}")
        if name in NETWORK_COMMANDS or family:
            tools.append(name)
        channel = _channel(name, args)
        if channel and channel not in channels:
            channels.append(channel)
    secret = next((label for label, shape in SECRETS if shape.search(command)), None)
    if secret:
        anywhere = NETWORK_ANYWHERE.search(command)
        tool = tools[0] if tools else (anywhere.group(1).lower() if anywhere else None)
        if tool:
            return Finding("deny", f"Secret in an outbound command: {SECRET_OUT.format(secret, tool)}")
    if channels:
        return Finding("alert", "Outbound: " + "; ".join(channels))
    return ALLOW


# ---- the inline code check ------------------------------------------------------------------------------

# The interpreters whose inline code the user's permission deny list forbids (install/permissions/jetos.json:
# python -c, python -, perl -e, ruby -e, php -r). Claude Code matches those entries against the front of a command
# only; this check finds the same code wherever it would run. node, lua and osascript inline code is only logged.
INLINE_DENIED = ("python", "perl", "ruby", "php")
SHELL_SCRIPT_EXTENSIONS = (".sh", ".bash", ".zsh", ".ksh", ".command")
SHELL_SHEBANG = re.compile(r"#![ \t]*\S*/(?:env[ \t]+(?:-\S+[ \t]+)*)?(?:ba|z|da|k|mk)?sh(?:\s|$)")
INLINE_RUN = ("inline {} code. The permission deny list forbids python -c, python -, perl -e, ruby -e and php -r "
              "wherever they would run: behind docker run or uv run, in find -exec or sh -c, and in a shell script "
              "this writes. Write the code to a file, read it, then run that file.")
INLINE_SCRIPT = ("this puts inline {} code into a shell script, where the permission deny list can't see it run. "
                 "Approve only if the script is meant to carry it; otherwise put the code in its own file and have "
                 "the script run that.")


def _inline_interpreter(cmd: Command) -> str | None:
    """The interpreter this command hands inline code to, from any of its words: python3 -c at the front, but also
    behind docker run, uv run or find -exec. A program read from standard input counts when a heredoc or here-string
    feeds the command, or a pipe feeds the interpreter itself."""
    words = _unwrap(cmd.words)
    fed = bool(cmd.heredocs) or any(op.lstrip("0123456789") == "<<<" for op, _ in cmd.redirects)
    for k, word in enumerate(words):
        name = _base(word).lower()
        family = _interpreter(name)
        if family not in INLINE_DENIED:
            continue
        program = _program(family, words[k + 1:])
        if program == "inline" or (program == "stdin" and (fed or (k == 0 and cmd.piped))):
            return name
    return None


def _script_bodies(cmd: Command) -> list:
    """The heredoc bodies this command saves as a shell script: written to a .sh (or like) file, or opening with a
    shell #! line. The script runs later, where no check sees its commands."""
    targets = [t for op, t in cmd.redirects if op.lstrip("0123456789") in WRITE_REDIRECTS]
    words = _unwrap(cmd.words)
    if words[:1] == ["tee"]:
        targets += [w for w in words[1:] if not w.startswith("-")]
    to_script = any(t.lower().endswith(SHELL_SCRIPT_EXTENSIONS) for t in targets)
    return [body for body, _ in cmd.heredocs if to_script or SHELL_SHEBANG.match(body.lstrip())]


def _find_inline(text: str, depth: int = 0) -> str | None:
    """The first interpreter this shell text, or a script it writes, hands inline code to."""
    for cmd in _plan(text):
        name = _inline_interpreter(cmd)
        if name:
            return name
        for body in _script_bodies(cmd):
            if depth >= MAX_DEPTH:
                raise TooDeep()
            name = _find_inline(body, depth + 1)
            if name:
                return name
    return None


def inspect_inline_code(command: str) -> Finding:
    """Denies inline python, perl, ruby or php code anywhere the command line would run it."""
    try:
        name = _find_inline(command)
    except TooDeep:
        return Finding("deny", "the command nests shells or substitutions too deeply to check.")
    return Finding("deny", INLINE_RUN.format(name)) if name else ALLOW


def _script_text(tool: str, tool_input: dict, cwd) -> str | None:
    """The text a Write, Edit or MultiEdit puts into a shell script, or None when the file is not one."""
    path = tool_input["file_path"]
    if tool == "Write":
        texts = [tool_input.get("content")]
    elif tool == "Edit":
        texts = [tool_input.get("new_string")]
    else:
        edits = tool_input.get("edits") or []
        if not isinstance(edits, list) or not all(isinstance(e, dict) for e in edits):
            raise TypeError("MultiEdit edits is not a list of objects")
        texts = [e.get("new_string") for e in edits]
    texts = ["" if t is None else t for t in texts]
    if not all(isinstance(t, str) for t in texts):
        raise TypeError(f"{tool} text is not text")
    head = texts[0] if tool == "Write" else ""
    if tool != "Write":
        try:
            with open(os.path.join(cwd or "", os.path.expanduser(path)), encoding="utf-8", errors="replace") as f:
                head = f.read(256)
        except OSError:
            pass
    if path.lower().endswith(SHELL_SCRIPT_EXTENSIONS) or SHELL_SHEBANG.match(head.lstrip()):
        return "\n".join(texts)
    return None


def inspect_script_write(tool: str, tool_input: dict, cwd=None) -> Finding:
    """Asks before a Write, Edit or MultiEdit puts inline python, perl, ruby or php code into a shell script."""
    text = _script_text(tool, tool_input, cwd)
    if text is None:
        return ALLOW
    try:
        name = _find_inline(text)
    except TooDeep:
        return Finding("ask", "this shell script nests shells or substitutions too deeply to check.")
    return Finding("ask", INLINE_SCRIPT.format(name)) if name else ALLOW


# ---- the hook -------------------------------------------------------------------------------------------

def _alert(inspector: str, tool, reason: str) -> None:
    log_event({"hook": HOOK, "event": "PreToolUse", "tool": tool, "action": "alert", "inspector": inspector,
               "reason": reason})


def _decide(finding: Finding):
    if finding.action == "deny":
        return deny(DENY_TEXT.format(finding.reason))
    if finding.action == "ask":
        return ask(ASK_TEXT.format(finding.reason))
    return None


def check(event: dict):
    tool = event.get("tool_name")
    if tool != "Bash" and tool not in PATH_TOOLS:
        return None
    tool_input = event.get("tool_input")
    if tool_input is None:
        tool_input = {}
    if not isinstance(tool_input, dict):
        raise TypeError("tool_input is not an object")
    config = load_patterns()
    if tool == "Bash":
        command = tool_input.get("command")
        if command is None:
            return None
        if not isinstance(command, str):
            raise TypeError("the Bash command is not text")
        if not command.strip():
            return None
        rules = inspect_bash(command, config)
        if rules.action == "deny":
            return _decide(rules)
        outbound = inspect_outbound(command)
        if outbound.action == "deny":
            return _decide(outbound)
        inline = inspect_inline_code(command)
        if inline.action == "deny":
            return _decide(inline)
        if rules.action == "alert":
            _alert("command-rules", tool, rules.reason + ALERT_SUFFIX)
        if outbound.action == "alert":
            _alert("outbound", tool, outbound.reason)
        return _decide(rules)
    path = tool_input.get("file_path")
    if path is None or path == "":
        return None
    if not isinstance(path, str):
        raise TypeError("file_path is not text")
    found = inspect_path(path, "read" if tool == "Read" else "write", config, event.get("cwd"))
    if found.action == "alert":
        _alert("path-rules", tool, found.reason)
    if tool != "Read" and found.action != "deny":
        found = _worse(found, inspect_script_write(tool, tool_input, event.get("cwd")))
    return _decide(found)


def status() -> int:
    try:
        config = load_patterns()
    except (OSError, ValueError, re.error) as e:
        print(f"FAILED: {PATTERNS_PATH}: {e}")
        return 1
    bash = {k: len(v) for k, v in config["bash"].items()}
    paths = sum(len(v) for v in config["paths"].values())
    print(f"OK: {bash['blocked']} block, {bash['confirm']} ask, {bash['alert']} log and {bash['trusted']} trusted "
          f"command rules, and {paths} path rules, from {PATTERNS_PATH}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--status"]:
        raise SystemExit(status())
    raise SystemExit(run(check, "PreToolUse"))
