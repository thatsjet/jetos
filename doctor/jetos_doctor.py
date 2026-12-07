"""`bin/jetos doctor`: is this machine healthy for JetOS? Read-only (ISA ISC-11, 20, 26, 35). Python standard library.

    bin/jetos doctor                 every check, one line each: ok, warn or FAIL, and every non-ok line names its fix
    bin/jetos doctor --json          the same as JSON
    bin/jetos doctor --only NAME     one check (or several, comma-separated)

Exit 1 when any check FAILs, else 0; a warning never fails. Checks:
  config     $JETOS_CONFIG_DIR/doctor.toml (default ~/.config/jetos/): role = "laptop"|"server"|"work" and servers = [...]
             Tailscale HostNames. The user's data, never in this repo. Missing: a warning, and role laptop, no servers.
  lifeos     ISC-20, the cutover checklist: LifeOS hooks or the settings.json generator in ~/.claude/settings.json,
             a LifeOS statusline, com.lifeos.*, com.pai.* or ai.hermes.gateway in launchd or ~/Library/LaunchAgents, Pulse on
             127.0.0.1:31337. Gateways with a suffix (ai.hermes.gateway-NAME) are other agents and out of scope.
  pstack     ISC-26: the vendored tree matches vendor/open-pstack.lock.json, the installed plugin is the pinned
             version, and its marketplace is this repo's local folder (a GitHub source could update itself).
  plugins    jetos@jetos is installed from this repo.
  tailscale  ISC-11: every server in doctor.toml is in the tailnet with key expiry off; warns 14 days before any
             node's key expires, and once for nodes already expired.
  power      ISC-35, server role only: `pmset -g custom` AC Power has sleep 0 and autorestart 1.
  install    `bin/jetos install --role ROLE --dry-run` would change nothing.
  memory     ISC-29: with LM Studio's app installed, its server answers on loopback and lists the embedding model,
             every memory note has a vector in the cache, and JetOS's LaunchAgent starts the server at login. Any
             gap is a warning: recall falls back to keywords. Without the app: ok, unless a JetOS agent is left.

Doctor never changes anything. Every read outside this repo (files under HOME, commands, the one local TCP probe,
the memory notes, and one GET to LM Studio's model list) goes through a Machine, which has no way to write; the
tests hand it a fake one.
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tomllib
import urllib.parse
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "install"))
import jetos_install as ji  # noqa: E402
import jetos_embed  # noqa: E402  (jetos_install put memory/ on the path)
import jetos_memory  # noqa: E402
import pstack  # noqa: E402

CHECKS = ("config", "lifeos", "pstack", "plugins", "tailscale", "power", "install", "memory")
ROLES = ji.ROLES
EXPIRY_WARN = dt.timedelta(days=14)
PULSE = ("127.0.0.1", 31337)
PROBE_TIMEOUT = 0.5
COMMAND_TIMEOUT = 15
TAILSCALE_CLIS = ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
GENERATORS = ("MergeSettings", "SettingsBackport")
HERMES = "ai.hermes.gateway"
ADMIN_CONSOLE = "Tailscale admin console > Machines"
LEVELS = ("ok", "warn", "FAIL")


# ---- the machine: every outside read, and nothing that writes ------------------------------------------

@dataclass(frozen=True)
class Ran:
    code: int
    stdout: str
    stderr: str


class Machine:
    """This machine, read-only. Tests replace it with a fake that serves canned files and command output."""

    def __init__(self, home: str | None = None, environ=None):
        self.home = home or os.path.expanduser("~")
        self._env = os.environ if environ is None else environ

    def env(self, name: str) -> str | None:
        return self._env.get(name) or None

    def read(self, path: str) -> str | None:
        """The file's text, or None when it doesn't exist. Other OS errors propagate: the check reports them."""
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def listdir(self, path: str) -> list[str] | None:
        try:
            return sorted(os.listdir(path))
        except FileNotFoundError:
            return None

    def run(self, argv: list[str], timeout: float = COMMAND_TIMEOUT) -> Ran | None:
        """The command's result, or None when it isn't installed. A timeout is exit 124."""
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except (FileNotFoundError, PermissionError, NotADirectoryError):
            return None
        except subprocess.TimeoutExpired:
            return Ran(124, "", f"timed out after {timeout:g}s")
        return Ran(p.returncode, p.stdout, p.stderr)

    def port_open(self, host: str, port: int, timeout: float = PROBE_TIMEOUT) -> bool:
        """Whether something accepts a TCP connection. Connects and closes; sends nothing."""
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    def which(self, name: str) -> str | None:
        """The command's path on this machine's PATH, or None. Runs nothing."""
        for folder in (self.env("PATH") or "").split(os.pathsep):
            path = os.path.join(folder, name)
            if folder and os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    def http_get(self, url: str, timeout: float = PROBE_TIMEOUT) -> tuple[int, str] | None:
        """(status, body) of one GET, or None when nothing answers. http.client, so no proxy setting applies."""
        where = urllib.parse.urlsplit(url)
        conn = http.client.HTTPConnection(where.hostname, where.port, timeout=timeout)
        try:
            conn.request("GET", where.path)
            response = conn.getresponse()
            return response.status, response.read().decode("utf-8", errors="replace")
        except (OSError, http.client.HTTPException):
            return None
        finally:
            conn.close()

    def notes(self, folder: str) -> list:
        """The memory notes under folder, as memory recall reads them ([] when there's no folder)."""
        return jetos_memory.load(folder)

    def now(self) -> dt.datetime:
        return dt.datetime.now(dt.timezone.utc)


# ---- results ------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    level: str  # "warn" or "FAIL"
    text: str
    fix: str


@dataclass
class Result:
    name: str
    summary: str
    findings: list = field(default_factory=list)

    @property
    def status(self) -> str:
        levels = {f.level for f in self.findings}
        return "FAIL" if "FAIL" in levels else "warn" if "warn" in levels else "ok"


@dataclass(frozen=True)
class Config:
    role: str
    servers: tuple
    path: str
    found: bool


class Context:
    """What the checks share: the machine, this repo, the config, and each HOME file read once."""

    def __init__(self, machine: Machine, root: str):
        self.machine, self.root = machine, root
        self._json: dict = {}
        self.config, self.config_findings = load_config(machine)

    def path(self, *parts) -> str:
        return os.path.join(self.machine.home, *parts)

    def json_file(self, *parts) -> tuple[dict | None, str | None]:
        """(parsed object or None when absent, error text or None). Cached per path."""
        path = self.path(*parts)
        if path not in self._json:
            try:
                text = self.machine.read(path)
            except OSError as e:
                self._json[path] = (None, f"{home_tilde(path, self.machine.home)} can't be read ({e})")
            else:
                if text is None:
                    self._json[path] = (None, None)
                else:
                    try:
                        data = json.loads(text)
                    except ValueError as e:
                        self._json[path] = (None, f"{home_tilde(path, self.machine.home)} isn't valid JSON ({e})")
                    else:
                        self._json[path] = (data, None) if isinstance(data, dict) else \
                            (None, f"{home_tilde(path, self.machine.home)} isn't a JSON object")
        return self._json[path]

    def settings(self):
        return self.json_file(".claude", "settings.json")


def home_tilde(path: str, home: str) -> str:
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


# ---- config -------------------------------------------------------------------------------------------

def config_path(machine: Machine) -> str:
    return os.path.join(machine.env("JETOS_CONFIG_DIR") or os.path.join(machine.home, ".config", "jetos"),
                        "doctor.toml")


EXAMPLE = 'role = "laptop"  # or "server" or "work"; servers = ["<Tailscale HostName>", ...]'


def load_config(machine: Machine) -> tuple[Config, list]:
    """(the config, problems with it). Any problem leaves the default: role laptop, no servers."""
    path = config_path(machine)
    default = Config("laptop", (), path, False)
    try:
        text = machine.read(path)
    except OSError as e:
        return default, [Finding("FAIL", f"{path} can't be read ({e})", "fix its permissions")]
    if text is None:
        return default, [Finding("warn", f"no {path}, so this machine is treated as a laptop with no servers",
                                 f"create {path} with: {EXAMPLE}")]
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return default, [Finding("FAIL", f"{path} isn't valid TOML ({e})", f"fix it; the format is: {EXAMPLE}")]
    problems = []
    role = data.get("role", "laptop")
    if role not in ROLES:
        problems.append(Finding("FAIL", f"{path}: role is {role!r}", 'set role = "laptop", "server" or "work"'))
    servers = data.get("servers", [])
    if not isinstance(servers, list) or not all(isinstance(s, str) and s for s in servers):
        problems.append(Finding("FAIL", f"{path}: servers must be a list of Tailscale HostNames",
                                'e.g. servers = ["mini"], each name exactly as `tailscale status` shows it'))
    unknown = sorted(set(data) - {"role", "servers"})
    if unknown:
        problems.append(Finding("warn", f"{path} has keys doctor doesn't read: {', '.join(unknown)}",
                                "remove them, or check their spelling (role, servers)"))
    if any(p.level == "FAIL" for p in problems):
        return default, problems
    return Config(role, tuple(servers), path, True), problems


def check_config(ctx: Context) -> Result:
    c = ctx.config
    if not c.found:
        return Result("config", "defaults: role laptop, no servers", ctx.config_findings)
    names = ", ".join(c.servers) if c.servers else "none"
    return Result("config", f"role {c.role}, servers: {names}", ctx.config_findings)


# ---- lifeos (ISC-20) ----------------------------------------------------------------------------------

def is_lifeos_label(label: str) -> bool:
    return label.startswith(ji.LIFEOS_AGENT_PREFIXES) or label == HERMES


def hook_entries(settings: dict):
    """(event, the hook's command or url) for every hook in a settings object, skipping malformed entries."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return
    for event, groups in hooks.items():
        for group in groups if isinstance(groups, list) else []:
            entries = group.get("hooks") if isinstance(group, dict) else None
            for hook in entries if isinstance(entries, list) else []:
                if isinstance(hook, dict):
                    target = hook.get("command") if hook.get("command") is not None else hook.get("url")
                    if isinstance(target, str):
                        yield event, target


def lifeos_hook_kind(target: str) -> str | None:
    """'generator', 'hook' or None. The generator rewrites settings.json every session, so it is its own kind."""
    if any(g in target for g in GENERATORS):
        return "generator"
    if ".hook.ts" in target or "/LIFEOS/" in target:
        return "hook"
    if re.search(r"^https?://(localhost|127\.0\.0\.1|\[::1\]):%d(/|$)" % PULSE[1], target):
        return "hook"  # an HTTP hook into Pulse, like skill-guard and agent-guard
    return None


def short_name(target: str) -> str:
    """A readable name for a hook: the script's base name, or the URL's path."""
    if target.startswith(("http://", "https://")):
        return target.split("/", 3)[-1] if target.count("/") >= 3 else target
    for word in target.replace('"', " ").split():
        if ".hook.ts" in word or "/LIFEOS/" in word or any(g in word for g in GENERATORS):
            base = os.path.basename(word.rstrip(";"))
            return base.removesuffix(".hook.ts").removesuffix(".ts")
    return target[:60]


def sample(names, limit: int = 6) -> str:
    names = sorted(set(names))
    head = ", ".join(names[:limit])
    return head + (f" and {len(names) - limit} more" if len(names) > limit else "")


def launchctl_labels(output: str) -> list[str]:
    """Labels from `launchctl list` (columns PID, Status, Label; the first line is the header)."""
    labels = []
    for line in output.splitlines():
        parts = line.split("\t") if "\t" in line else line.split(None, 2)
        if len(parts) == 3 and parts[2].strip() and parts[2].strip() != "Label":
            labels.append(parts[2].strip())
    return labels


def check_lifeos(ctx: Context) -> Result:
    m, uninstall = ctx.machine, "bin/jetos migrate --role ROLE (ISA ISC-40)"
    findings, counts = [], {}

    hooks, generators = set(), set()
    for parts in ((".claude", "settings.json"), (".claude", "settings.local.json")):
        data, err = ctx.json_file(*parts)
        where = "~/" + "/".join(parts)
        if err:
            findings.append(Finding("FAIL", f"{err}, so LifeOS hooks can't be ruled out",
                                    f"repair {where} (it must be a JSON object)"))
            continue
        if data is None:
            continue
        for _, target in hook_entries(data):
            kind = lifeos_hook_kind(target)
            if kind == "generator":
                generators.update(g for g in GENERATORS if g in target)
            elif kind == "hook":
                hooks.add(short_name(target))
        status_line = data.get("statusLine")
        if isinstance(status_line, dict) and "LIFEOS" in str(status_line.get("command", "")):
            counts["statusline"] = 1
            findings.append(Finding("FAIL", f"{where} statusLine runs LifeOS's ({status_line.get('command')})",
                                    uninstall))
    if hooks:
        counts["hooks"] = len(hooks)
        findings.append(Finding("FAIL", f"{len(hooks)} LifeOS hooks registered: {sample(hooks)}", uninstall))
    if generators:
        counts["generator"] = 1
        findings.append(Finding("FAIL", "the settings.json generator runs every session "
                                        f"({' + '.join(sorted(generators))}), so hand edits to settings.json are "
                                        "overwritten", uninstall))

    ran = m.run(["launchctl", "list"])
    if ran is None or ran.code != 0:
        why = "isn't available" if ran is None else f"exited {ran.code}: {ran.stderr.strip()[:120]}"
        findings.append(Finding("warn", f"`launchctl list` {why}, so LifeOS jobs weren't checked",
                                "run doctor in a normal login session on macOS"))
    else:
        jobs = [label for label in launchctl_labels(ran.stdout) if is_lifeos_label(label)]
        if jobs:
            counts["launchd jobs"] = len(jobs)
            findings.append(Finding("FAIL", f"{len(jobs)} LifeOS launchd jobs loaded: {sample(jobs)}", uninstall))

    agents_dir = ctx.path("Library", "LaunchAgents")
    plists = [n for n in m.listdir(agents_dir) or [] if n.endswith(".plist") and is_lifeos_label(n[:-6])]
    if plists:
        counts["plists"] = len(plists)
        findings.append(Finding("FAIL", f"{len(plists)} LifeOS plists in ~/Library/LaunchAgents: {sample(plists)}",
                                uninstall))

    if m.port_open(*PULSE):
        counts["pulse"] = 1
        findings.append(Finding("FAIL", f"something accepts connections on {PULSE[0]}:{PULSE[1]} (Pulse)", uninstall))

    if counts:
        summary = "LifeOS present: " + ", ".join(f"{k} {v}" for k, v in counts.items())
    else:
        summary = "no LifeOS hooks, generator, statusline, launchd jobs, plists or Pulse"
    return Result("lifeos", summary, findings)


# ---- pstack (ISC-26) and plugins ----------------------------------------------------------------------

def install_records(installed: dict | None, plugin: str) -> list[dict]:
    """installed_plugins.json's records for plugin: a list of {scope, version, ...} (older files hold one dict)."""
    plugins = (installed or {}).get("plugins")
    entry = plugins.get(plugin) if isinstance(plugins, dict) else None
    if isinstance(entry, dict):
        return [entry]
    return [r for r in entry if isinstance(r, dict)] if isinstance(entry, list) else []


def known_markets(ctx: Context) -> dict | None:
    """Claude Code's own marketplace list (None when absent or unreadable; market_findings reports that)."""
    return ctx.json_file(".claude", "plugins", "known_marketplaces.json")[0]


def market_findings(ctx: Context, component: str) -> tuple[list, bool]:
    """(findings, whether any marketplace entry names this component's market). An entry anywhere that isn't this
    repo's local folder is a FAIL: settings.json extraKnownMarketplaces and Claude Code's known_marketplaces.json."""
    market = ji.LOCAL_PLUGINS[component][0]
    want = ji.plugin_dir(component, ctx.root)
    findings, seen = [], False
    sources = [("~/.claude/settings.json extraKnownMarketplaces", ctx.settings(), "extraKnownMarketplaces"),
               ("~/.claude/plugins/known_marketplaces.json",
                ctx.json_file(".claude", "plugins", "known_marketplaces.json"), None)]
    for where, (data, err), key in sources:
        if err:
            findings.append(Finding("FAIL", f"{err}, so the {market} marketplace can't be checked",
                                    "repair the file (it must be a JSON object)"))
            continue
        markets = (data or {}).get(key) if key else data
        if not isinstance(markets, dict) or market not in markets:
            continue
        seen = True
        if not ji.is_our_market(markets[market], ctx.root, component):
            source = markets[market].get("source") if isinstance(markets[market], dict) else markets[market]
            findings.append(Finding("FAIL", f"{where}: the {market} marketplace is {json.dumps(source)}, not this "
                                            f"repo's {home_tilde(want, ctx.machine.home)}, so it could update itself",
                                    f"claude plugin marketplace remove {market}, then bin/jetos install "
                                    f"--role {ctx.config.role}"))
    return findings, seen


def check_pstack(ctx: Context) -> Result:
    findings = []
    tree_ok, line = pstack.status(ctx.root)
    if not tree_ok:
        findings.append(Finding("FAIL", line, "restore the vendored copy from git, or upgrade deliberately with "
                                              "bin/jetos pstack vendor TAG and a reviewed diff"))
    try:
        with open(pstack.lock_path(ctx.root), encoding="utf-8") as f:
            pinned = json.load(f).get("plugin_version")
    except (OSError, ValueError, AttributeError):
        pinned = None  # pstack.status above already failed and said why
    found, seen = market_findings(ctx, "pstack")
    findings += found
    installed, err = ctx.json_file(".claude", "plugins", "installed_plugins.json")
    records = install_records(installed, ji.PSTACK_PLUGIN)
    if err:
        findings.append(Finding("FAIL", f"{err}, so the installed pstack version can't be checked",
                                "repair it; Claude Code rewrites it on the next plugin install"))
    elif not records:
        findings.append(Finding("warn", f"{ji.PSTACK_PLUGIN} isn't installed yet",
                                ji.plugin_install_command("pstack", ctx.root, known_markets(ctx))))
    elif pinned:
        wrong = sorted({str(r.get("version")) for r in records if r.get("version") != pinned})
        if wrong:
            findings.append(Finding("FAIL", f"{ji.PSTACK_PLUGIN} is installed at {', '.join(wrong)}, but the lock "
                                            f"pins {pinned}",
                                    f"claude plugin uninstall {ji.PSTACK_PLUGIN}, then "
                                    f"claude plugin install {ji.PSTACK_PLUGIN}"))
    if records and not seen:
        findings.append(Finding("warn", f"{ji.PSTACK_PLUGIN} is installed but no marketplace entry names "
                                        f"{ji.PSTACK_MARKET}", f"bin/jetos install --role {ctx.config.role}"))
    elif not records and not seen:
        findings.append(Finding("warn", f"the {ji.PSTACK_MARKET} marketplace isn't registered",
                                f"bin/jetos install --role {ctx.config.role}"))
    summary = line if tree_ok else "the vendored copy doesn't match the lock"
    if tree_ok and records and pinned and not any(f.level == "FAIL" for f in findings):
        summary += "; installed at the pinned version"
    return Result("pstack", summary, findings)


def check_plugins(ctx: Context) -> Result:
    plugin = ji.LOCAL_PLUGINS["skills"][1]
    findings, seen = market_findings(ctx, "skills")
    installed, err = ctx.json_file(".claude", "plugins", "installed_plugins.json")
    if err:
        findings.append(Finding("FAIL", f"{err}, so {plugin} can't be checked",
                                "repair it; Claude Code rewrites it on the next plugin install"))
    elif not install_records(installed, plugin):
        findings.append(Finding("warn", f"{plugin} isn't installed",
                                ji.plugin_install_command("skills", ctx.root, known_markets(ctx))))
    if not seen:
        findings.append(Finding("warn", f"the {ji.LOCAL_PLUGINS['skills'][0]} marketplace isn't registered",
                                f"bin/jetos install --role {ctx.config.role}"))
    return Result("plugins", f"{plugin} installed from this repo" if not findings else f"{plugin} not ready",
                  findings)


# ---- tailscale (ISC-11) -------------------------------------------------------------------------------

def parse_time(value: str) -> dt.datetime | None:
    """An ISO-8601 time from Go (RFC 3339, maybe with nanoseconds), as UTC. None when it can't be read."""
    if not isinstance(value, str):
        return None
    text = re.sub(r"(\.\d{6})\d+", r"\1", value.strip()).replace("Z", "+00:00")
    try:
        t = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return t.astimezone(dt.timezone.utc) if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def node_labels(nodes: list[dict]) -> list[str]:
    """Each node's HostName, with its DNS name's first label when two nodes share a HostName."""
    names = [str(n.get("HostName", "")) for n in nodes]
    out = []
    for node, name in zip(nodes, names):
        dns = str(node.get("DNSName") or "").split(".")[0]
        out.append(f"{name} ({dns})" if names.count(name) > 1 and dns else name or dns or "unnamed node")
    return out


def tailscale_status(m: Machine) -> tuple[dict | None, str | None]:
    """(parsed status, why it couldn't be read)."""
    ran = None
    for cli in TAILSCALE_CLIS:
        ran = m.run([cli, "status", "--json"])
        if ran is not None:
            break
    if ran is None:
        return None, "tailscale isn't installed"
    if ran.code != 0:
        tail = (ran.stderr.strip().splitlines() or [""])[-1][:160]
        return None, f"`tailscale status --json` exited {ran.code}: {tail}"
    try:
        data = json.loads(ran.stdout)
    except ValueError:
        return None, "`tailscale status --json` didn't print JSON"
    return (data, None) if isinstance(data, dict) else (None, "`tailscale status --json` didn't print an object")


def check_tailscale(ctx: Context) -> Result:
    data, err = tailscale_status(ctx.machine)
    if err:
        return Result("tailscale", "not checked", [Finding(
            "warn", f"{err}, so key expiry (ISC-11) wasn't checked",
            "install Tailscale (brew install tailscale) and log in" if "installed" in err
            else "open Tailscale, log in, and run doctor again")])
    state = data.get("BackendState")
    if state is not None and state != "Running":
        return Result("tailscale", f"backend {state}", [Finding(
            "warn", f"Tailscale is {state}, so the tailnet can't be read", "open Tailscale and connect")])

    peers = data.get("Peer")
    nodes = [n for n in [data.get("Self"), *(peers.values() if isinstance(peers, dict) else [])]
             if isinstance(n, dict)]
    labels = node_labels(nodes)
    now = ctx.machine.now()
    findings, flagged = [], set()

    for server in ctx.config.servers:
        matches = [i for i, n in enumerate(nodes) if n.get("HostName") == server]
        if not matches:
            findings.append(Finding("FAIL", f"server {server!r} isn't in the tailnet",
                                    f"use its exact HostName from `tailscale status` in {ctx.config.path}, "
                                    "or add the machine to the tailnet"))
        for i in matches:
            if nodes[i].get("KeyExpiry"):
                flagged.add(i)
                when = parse_time(nodes[i]["KeyExpiry"])
                date = when.date().isoformat() if when else nodes[i]["KeyExpiry"]
                findings.append(Finding("FAIL", f"server {labels[i]} has key expiry on (expires {date})",
                                        f"{ADMIN_CONSOLE} > {nodes[i].get('HostName')} > ... > Disable key expiry"))

    expired, soon, unreadable = [], [], []
    for i, node in enumerate(nodes):
        if i in flagged:
            continue
        when = parse_time(node.get("KeyExpiry")) if node.get("KeyExpiry") else None
        if node.get("KeyExpiry") and when is None:
            unreadable.append(labels[i])
        if node.get("Expired") is True or (when is not None and when <= now):
            expired.append(labels[i])
        elif when is not None and when - now <= EXPIRY_WARN:
            days = (when - now).days
            soon.append(Finding("warn", f"{labels[i]}'s key expires {when.date().isoformat()} "
                                        f"(in {days} day{'s' if days != 1 else ''})",
                                f"re-authenticate it (tailscale up --force-reauth on that machine), or "
                                f"{ADMIN_CONSOLE} > {node.get('HostName')} > ... > Disable key expiry"))
    findings += soon
    if expired:
        noun = "node has an expired key" if len(expired) == 1 else "nodes have expired keys"
        findings.append(Finding("warn", f"{len(expired)} {noun}: {', '.join(expired)}",
                                f"{ADMIN_CONSOLE} > ... > Remove, for each one you no longer use"))
    if unreadable:
        findings.append(Finding("warn", f"couldn't read KeyExpiry for {', '.join(unreadable)}",
                                "check `tailscale status --json` by hand"))
    servers = len(ctx.config.servers)
    summary = f"{len(nodes)} nodes; {servers} server{'s' if servers != 1 else ''} checked"
    if not findings:
        summary += ", key expiry off on every server, nothing expires within 14 days"
    return Result("tailscale", summary, findings)


# ---- power (ISC-35) -----------------------------------------------------------------------------------

def pmset_sections(output: str) -> dict:
    """`pmset -g custom` as {section: {key: value}}. Sections are unindented lines ending in ':' ("AC Power:");
    settings are indented `key value` lines, and a key may hold spaces ("Sleep On Power Button 1")."""
    sections, current = {}, None
    for raw in output.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if not line[0].isspace() and line.endswith(":"):
            current = sections.setdefault(line[:-1].strip(), {})
        elif current is not None and line[0].isspace():
            words = re.sub(r"\s*\(.*\)$", "", line.strip()).rsplit(None, 1)
            if len(words) == 2:
                current[words[0].strip()] = words[1]
    return sections


def check_power(ctx: Context) -> Result:
    if ctx.config.role != "server":
        return Result("power", "skipped (laptop)" if ctx.config.found else "skipped (laptop, no doctor.toml)")
    ran = ctx.machine.run(["pmset", "-g", "custom"])
    if ran is None or ran.code != 0:
        why = "isn't available" if ran is None else f"exited {ran.code}"
        return Result("power", "not checked", [Finding("FAIL", f"`pmset -g custom` {why}, so sleep settings "
                                                               "can't be confirmed", "run doctor on the Mac itself")])
    ac = pmset_sections(ran.stdout).get("AC Power")
    if ac is None:
        return Result("power", "no AC Power section", [Finding(
            "FAIL", "`pmset -g custom` has no AC Power section", "check `pmset -g custom` by hand")])
    findings = []
    if ac.get("sleep") != "0":
        findings.append(Finding("FAIL", f"AC Power sleep is {ac.get('sleep', 'unset')}, so the server idle-sleeps",
                                "sudo pmset -c sleep 0"))
    if ac.get("autorestart") != "1":
        findings.append(Finding("FAIL", f"AC Power autorestart is {ac.get('autorestart', 'unset')}, so it stays "
                                        "off after a power cut", "sudo pmset -c autorestart 1"))
    return Result("power", "AC Power: sleep 0, autorestart 1" if not findings else "server can sleep or stay off",
                  findings)


# ---- install ------------------------------------------------------------------------------------------

def jetos_hooks(settings: dict) -> set:
    return {target for _, target in hook_entries(settings) if ji.is_jetos(target)}


def check_install(ctx: Context) -> Result:
    """What `bin/jetos install --role ROLE --dry-run` would change, from install's own functions (plan_and_apply
    prints rather than returns, and runs git directly, so its pieces are called here instead)."""
    role, findings = ctx.config.role, []
    fix = f"bin/jetos install --role {role} (bin/jetos migrate first while LifeOS is installed)"
    current, err = ctx.settings()
    if err:
        findings.append(Finding("warn", f"{err}, so install would refuse", "repair ~/.claude/settings.json"))
    else:
        current = current or {}
        desired = ji.with_jetos(current, ctx.root, list(ji.COMPONENTS),
                                os.path.dirname(config_path(ctx.machine)))
        if desired != current:
            pending = []
            added = len(jetos_hooks(desired) - jetos_hooks(current))
            removed = len(jetos_hooks(current) - jetos_hooks(desired))
            if added or removed:
                pending.append(f"{added} hooks to add" + (f", {removed} to remove" if removed else ""))
            if desired.get("statusLine") != current.get("statusLine"):
                pending.append("statusline")
            for component, (market, plugin, _) in ji.LOCAL_PLUGINS.items():
                if (desired.get("extraKnownMarketplaces") or {}).get(market) != \
                        (current.get("extraKnownMarketplaces") or {}).get(market) or \
                        (desired.get("enabledPlugins") or {}).get(plugin) != \
                        (current.get("enabledPlugins") or {}).get(plugin):
                    pending.append(component)
            findings.append(Finding("warn", f"~/.claude/settings.json would change: "
                                            f"{', '.join(pending) or 'entries reordered'}", fix))
    inside = ctx.machine.run(["git", "-C", ctx.root, "rev-parse", "--is-inside-work-tree"])
    if inside is not None and inside.code == 0 and inside.stdout.strip() == "true":
        value = ctx.machine.run(["git", "-C", ctx.root, "config", "--get", "core.hooksPath"])
        if value is None or value.stdout.strip() != "githooks":
            findings.append(Finding("warn", "this clone doesn't run the checks before a push",
                                    "git config core.hooksPath githooks (or bin/jetos install)"))
    return Result("install", f"bin/jetos install --role {role} would change nothing" if not findings
                  else "install has pending changes", findings)


# ---- memory (ISC-29) ----------------------------------------------------------------------------------

def memory_notes_dir(m: Machine) -> str:
    """$JETOS_MEMORY_DIR/notes, by memory/jetos_memory.py's rule, for this machine."""
    memory = m.env("JETOS_MEMORY_DIR") or os.path.join(m.env("JETOS_CONFIG_DIR") or os.path.join(
        m.env("XDG_CONFIG_HOME") or os.path.join(m.home, ".config"), "jetos"), "memory")
    return os.path.join(memory, "notes")


def vector_cache(m: Machine) -> str:
    """The vector cache, in the state dir by hooks/jetos_hook.py's rule, for this machine."""
    state = m.env("JETOS_STATE_DIR") or os.path.join(
        m.env("XDG_STATE_HOME") or os.path.join(m.home, ".local", "state"), "jetos")
    return os.path.join(state, jetos_embed.CACHE_FILE)


def served_models(answer: tuple[int, str] | None) -> list[str] | None:
    """The model ids in a /v1/models answer, or None when the server didn't answer with a list."""
    if answer is None or answer[0] != 200:
        return None
    try:
        data = json.loads(answer[1]).get("data")
        return [str(model.get("id")) for model in data if isinstance(model, dict)]
    except (ValueError, AttributeError, TypeError):
        return None


def check_memory(ctx: Context) -> Result:
    m = ctx.machine
    if all(m.listdir(app) is None for app in ji.lmstudio_app_paths(m.home)):
        agent = m.read(ji.lmstudio_agent_path(m.home))
        if agent is not None and ji.is_our_agent(agent.encode("utf-8")):
            return Result("memory", "memory recall uses keywords only", [Finding(
                "warn", f"JetOS's LaunchAgent {ji.LMSTUDIO_LABEL} starts LM Studio's server at login, but LM Studio "
                        "isn't installed here, so it fails each time", "jetos install")])
        return Result("memory", "memory recall uses keywords only (LM Studio isn't installed here)")
    findings = []
    if "lms" in (m.listdir(ctx.path(".lmstudio", "bin")) or []):  # where install finds it to write the agent
        agent = m.read(ji.lmstudio_agent_path(m.home))
        ran = m.run(["launchctl", "list"])
        if agent is None or not ji.is_our_agent(agent.encode("utf-8")):
            findings.append(Finding("warn", "nothing starts LM Studio's server at login (no JetOS LaunchAgent "
                                            f"{ji.LMSTUDIO_LABEL})", "jetos install"))
        elif ran is not None and ran.code == 0 and ji.LMSTUDIO_LABEL not in launchctl_labels(ran.stdout):
            findings.append(Finding("warn", f"JetOS's LaunchAgent {ji.LMSTUDIO_LABEL} isn't loaded, so LM Studio's "
                                            "server won't start at login", "jetos install"))
    models = served_models(m.http_get(jetos_embed.MODELS_URL))
    if models is None:
        findings.append(Finding("warn", "LM Studio's server is off, so memory recall uses keywords only",
                                "lms server start"))
        return Result("memory", "keywords only for now", findings)
    if jetos_embed.MODEL not in models:
        findings.append(Finding("warn", f"LM Studio's server doesn't list {jetos_embed.MODEL}, so memory recall "
                                        "uses keywords only", "lms get nomic-embed-text-v1.5"))
        return Result("memory", "keywords only for now", findings)
    notes = m.notes(memory_notes_dir(m))
    vectors = jetos_embed.parse_cache(m.read(vector_cache(m)))
    keys, _ = jetos_embed.note_keys(notes)
    have = sum(k in vectors for k in keys.values())
    if have < len(notes):
        findings.append(Finding("warn", f"{len(notes) - have} of {len(notes)} memory notes have no vector yet, so "
                                        "recall can't find them by meaning", "jetos memory embed"))
    return Result("memory", f"memory recall uses keywords and meaning; {have} of {len(notes)} notes have vectors",
                  findings)


# ---- cli ----------------------------------------------------------------------------------------------

RUNNERS = {"config": check_config, "lifeos": check_lifeos, "pstack": check_pstack, "plugins": check_plugins,
           "tailscale": check_tailscale, "power": check_power, "install": check_install, "memory": check_memory}


def run_checks(names, machine: Machine, root: str = ROOT) -> list[Result]:
    ctx = Context(machine, root)
    results = []
    for name in names:
        try:
            results.append(RUNNERS[name](ctx))
        except Exception as e:  # a check that crashes is a failed check, never a pass
            results.append(Result(name, "the check itself crashed", [Finding(
                "FAIL", f"{type(e).__name__}: {e}", "run bin/jetos doctor --only " + name + " and fix the bug")]))
    return results


def verdict(results: list[Result]) -> str:
    failed = [r.name for r in results if r.status == "FAIL"]
    warned = [r.name for r in results if r.status == "warn"]
    if failed:
        return f"{', '.join(failed)} failed" + (f"; warnings in {', '.join(warned)}" if warned else "")
    if warned:
        return f"no failures; warnings in {', '.join(warned)}"
    return "all ok" if len(results) != 1 else "ok"


def render_text(results: list[Result], out) -> None:
    for r in results:
        print(f"{r.status:<4}  {r.name:<9} {r.summary}", file=out)
        for f in r.findings:
            print(f"      {f.level}: {f.text}. Fix: {f.fix}", file=out)
    print(f"jetos doctor: {verdict(results)}", file=out)


def render_json(results: list[Result], out) -> None:
    doc = {"ok": not any(r.status == "FAIL" for r in results), "verdict": verdict(results),
           "checks": [{"name": r.name, "status": r.status, "summary": r.summary,
                       "findings": [{"level": f.level, "text": f.text, "fix": f.fix} for f in r.findings]}
                      for r in results]}
    print(json.dumps(doc, indent=2, ensure_ascii=False), file=out)


USAGE = __doc__.split("\n\n")[1]


def main(argv, machine: Machine | None = None, root: str = ROOT, out=None, err=None) -> int:
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    as_json, names, args = False, [], list(argv)
    while args:
        a = args.pop(0)
        if a == "--json":
            as_json = True
        elif a == "--only" and args:
            wanted = [n.strip() for n in args.pop(0).split(",") if n.strip()]
            bad = [n for n in wanted if n not in CHECKS]
            if not wanted or bad:
                print(f"unknown check {', '.join(bad) or '(none)'}. Checks: {', '.join(CHECKS)}", file=err)
                return 2
            names += [n for n in wanted if n not in names]
        else:
            print(USAGE, file=err)
            return 2
    results = run_checks([n for n in CHECKS if n in names] or CHECKS, machine or Machine(), root)
    (render_json if as_json else render_text)(results, out)
    return 1 if any(r.status == "FAIL" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
