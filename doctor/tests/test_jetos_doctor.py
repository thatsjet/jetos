"""Tests for `bin/jetos doctor` (ISA ISC-11, 20, 26, 35).

Nothing here reads a real machine: every file under HOME, every command and the :31337 probe go through FakeMachine,
which serves synthetic fixtures (invented hostnames, a fake settings.json, canned `launchctl list`, `pmset -g custom`
in the real macOS format, and canned `tailscale status --json`), with a fixed clock for the expiry math. The repo
side (vendored pstack and its lock) is a throwaway copy built per test. Only LocalMachine's own tests touch the OS,
and only with a missing command name, a child python and a socket they open themselves.
"""
import base64
import copy
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import socket
import struct
import sys
import tempfile
import unittest
from collections import Counter
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "doctor"))
sys.path.insert(0, os.path.join(REPO, "check"))
import jetos_doctor as jd  # noqa: E402
import jetos_install as ji  # noqa: E402  (jetos_doctor put install/ on the path)
import jetos_memory  # noqa: E402  (and memory/)
import pstack  # noqa: E402

# Monday 2027-01-04, 14:05 UTC.
FIXED_NOW = dt.datetime(2027, 1, 4, 14, 5, tzinfo=dt.timezone.utc)
MINI = "Kestrel’s Mini"   # curly apostrophe, as Tailscale reports Mac names
EDGE = "edge-relay"

LAUNCHCTL_CLEAN = ("PID\tStatus\tLabel\n"
                   "-\t0\tcom.apple.SafariHistoryServiceAgent\n"
                   "4120\t0\tcom.jetos.capture-pull\n"
                   "-\t0\tai.hermes.gateway-acme-ceo\n")
AGENTS_CLEAN = ["ai.hermes.gateway-acme-ceo.plist", "com.jetos.capture-pull.plist", "homebrew.mxcl.thing.plist"]

# `pmset -g custom` on a desktop Mac (AC Power only), in the exact layout macOS prints.
PMSET_SERVER = ("AC Power:\n"
                " Sleep On Power Button 1\n"
                " autorestart          1\n"
                " hibernatefile        /var/vm/sleepimage\n"
                " powernap             1\n"
                " networkoversleep     0\n"
                " disksleep            10\n"
                " sleep                0\n"
                " ttyskeepawake        1\n"
                " displaysleep         10\n"
                " tcpkeepalive         1\n"
                " powermode            0\n"
                " womp                 1\n")
# A laptop's: a Battery Power section that sleeps, and an AC section with no autorestart line.
PMSET_LAPTOP = ("Battery Power:\n"
                " Sleep On Power Button 1\n"
                " standby              1\n"
                " sleep                1\n"
                " displaysleep         10\n"
                "AC Power:\n"
                " Sleep On Power Button 1\n"
                " standby              1\n"
                " sleep                0\n"
                " displaysleep         30\n"
                " womp                 1\n")


def node(host, dns, expiry=None, expired=None, online=True):
    n = {"HostName": host, "DNSName": f"{dns}.tail0000.ts.net.", "OS": "macOS", "Online": online}
    if expiry is not None:
        n["KeyExpiry"] = expiry
    if expired is not None:
        n["Expired"] = expired
    return n


def tailnet(*peers, self_node=None):
    me = self_node or node("wren-laptop", "wren-laptop", expiry="2027-06-04T18:24:23Z")
    return {"Version": "1.102.4", "BackendState": "Running", "Self": me,
            "Peer": {f"nodekey:{i:04x}": p for i, p in enumerate(peers)}}


HEALTHY_TAILNET = tailnet(node(MINI, "kestrels-mini"), node(EDGE, "edge-relay"),
                          node("finch-tablet", "finch-tablet", expiry="2027-03-01T00:00:00Z", expired=False))


class FakeMachine(jd.Machine):
    """Files keyed by absolute path (an OSError value is raised), directory listings, canned commands (a missing
    key means the command isn't installed), the ports that accept a connection, a fixed clock, commands on PATH,
    canned HTTP answers by URL (a missing URL means nothing answers), and memory notes by folder."""

    def __init__(self, home, files, dirs, commands, open_ports=(), environ=None, on_path=None, http=None,
                 notes=None):
        super().__init__(home, environ or {})
        self.files, self.dirs, self.commands, self.open_ports = files, dirs, commands, set(open_ports)
        self.on_path, self.http, self.note_sets = on_path or {}, http or {}, notes or {}
        self.ran, self.probed, self.fetched = [], [], []

    def which(self, name):
        return self.on_path.get(name)

    def http_get(self, url, timeout=jd.PROBE_TIMEOUT):
        self.fetched.append(url)
        return self.http.get(url)

    def notes(self, folder):
        return self.note_sets.get(folder, [])

    def read(self, path):
        value = self.files.get(path)
        if isinstance(value, OSError):
            raise value
        return value

    def listdir(self, path):
        return sorted(self.dirs[path]) if path in self.dirs else None

    def run(self, argv, timeout=jd.COMMAND_TIMEOUT):
        self.ran.append(tuple(argv))
        return self.commands.get(tuple(argv))

    def port_open(self, host, port, timeout=jd.PROBE_TIMEOUT):
        self.probed.append((host, port))
        return (host, port) in self.open_ports

    def now(self):
        return FIXED_NOW


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class DoctorCase(unittest.TestCase):
    """A healthy server: every check ok. Each test breaks one thing."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.root = os.path.join(self.tmp, "home", "projects", "jetos")
        os.makedirs(self.home)
        self.env = mock.patch.dict(os.environ, {"HOME": self.home})  # install's home_form reads HOME
        self.env.start()
        market = {"name": "open-pstack", "plugins": [{"name": "pstack", "source": "./plugins/pstack",
                                                      "version": "9.4.0"}]}
        vendored = os.path.join(self.root, "vendor", "open-pstack")
        write(os.path.join(vendored, ".claude-plugin", "marketplace.json"), json.dumps(market))
        write(os.path.join(vendored, "plugins", "pstack", "skills", "x", "SKILL.md"), "---\nname: x\n---\n")
        digest, count = pstack.tree_hash(vendored)
        write(pstack.lock_path(self.root), json.dumps({"repo": "example/open-pstack", "tag": "v9.4.0",
                                                       "plugin_version": "9.4.0", "marketplace": "open-pstack",
                                                       "files": count, "tree_sha256": digest}))
        write(os.path.join(self.root, ".claude-plugin", "marketplace.json"), json.dumps({"name": "jetos"}))
        # install's "permissions" component (ISC-33) reads the carried rules from the repo.
        real_repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        shutil.copytree(os.path.join(real_repo, "install", "permissions"),
                        os.path.join(self.root, "install", "permissions"))
        self.config_dir = os.path.join(self.home, ".config", "jetos")
        self.files = {
            self.p(".claude", "settings.json"): json.dumps(ji.with_jetos({"model": "opus"}, self.root,
                                                                         list(ji.COMPONENTS))),
            self.p(".claude", "plugins", "installed_plugins.json"): json.dumps({"version": 2, "plugins": {
                "pstack@open-pstack": [{"scope": "user", "version": "9.4.0"}],
                "jetos@jetos": [{"scope": "user", "version": "0.1.0"}]}}),
            self.p(".claude", "plugins", "known_marketplaces.json"): json.dumps({"claude-plugins-official": {
                "source": {"source": "git", "url": "https://github.com/anthropics/claude-plugins-official.git"}}}),
            os.path.join(self.config_dir, "doctor.toml"): f'role = "server"\nservers = ["{MINI}", "{EDGE}"]\n',
        }
        self.dirs = {self.p("Library", "LaunchAgents"): list(AGENTS_CLEAN)}
        self.commands = {
            ("launchctl", "list"): jd.Ran(0, LAUNCHCTL_CLEAN, ""),
            ("tailscale", "status", "--json"): jd.Ran(0, json.dumps(HEALTHY_TAILNET), ""),
            ("pmset", "-g", "custom"): jd.Ran(0, PMSET_SERVER, ""),
            ("git", "-C", self.root, "rev-parse", "--is-inside-work-tree"): jd.Ran(0, "true\n", ""),
            ("git", "-C", self.root, "config", "--get", "core.hooksPath"): jd.Ran(0, "githooks\n", ""),
        }
        self.open_ports = set()
        self.on_path, self.http, self.note_sets = {}, {}, {}
        self.machine = None

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def p(self, *parts):
        return os.path.join(self.home, *parts)

    # fixtures -------------------------------------------------------------------------------------------
    def settings(self):
        return json.loads(self.files[self.p(".claude", "settings.json")])

    def set_settings(self, data):
        self.files[self.p(".claude", "settings.json")] = json.dumps(data)

    def add_hook(self, event, command, matcher=None, kind="command"):
        s = self.settings()
        hook = {"type": kind, ("url" if kind == "http" else "command"): command}
        group = {"hooks": [hook]} if matcher is None else {"matcher": matcher, "hooks": [hook]}
        s.setdefault("hooks", {}).setdefault(event, []).append(group)
        self.set_settings(s)

    def set_config(self, text):
        path = os.path.join(self.config_dir, "doctor.toml")
        if text is None:
            self.files.pop(path, None)
        else:
            self.files[path] = text

    def set_tailnet(self, data):
        self.commands[("tailscale", "status", "--json")] = jd.Ran(0, json.dumps(data), "")

    def installed(self, plugins):
        self.files[self.p(".claude", "plugins", "installed_plugins.json")] = json.dumps({"version": 2,
                                                                                        "plugins": plugins})

    # running --------------------------------------------------------------------------------------------
    def run_doctor(self, *argv):
        self.machine = FakeMachine(self.home, self.files, self.dirs, self.commands, self.open_ports,
                                   on_path=self.on_path, http=self.http, notes=self.note_sets)
        out, err = io.StringIO(), io.StringIO()
        code = jd.main(list(argv), machine=self.machine, root=self.root, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def check(self, name):
        self.machine = FakeMachine(self.home, self.files, self.dirs, self.commands, self.open_ports,
                                   on_path=self.on_path, http=self.http, notes=self.note_sets)
        (result,) = jd.run_checks([name], self.machine, self.root)
        return result

    def assertStatus(self, result, status):
        self.assertEqual(result.status, status, f"{result.summary}: {result.findings}")

    def finding(self, result, needle):
        hits = [f for f in result.findings if needle in f.text]
        self.assertTrue(hits, f"no finding mentions {needle!r}: {result.findings}")
        return hits[0]


class Healthy(DoctorCase):
    def test_a_healthy_server_is_all_ok_and_exits_0(self):
        code, out, _ = self.run_doctor()
        self.assertEqual(code, 0, out)
        lines = out.splitlines()
        self.assertEqual([line.split()[0] for line in lines[:-1]], ["ok"] * len(jd.CHECKS), out)
        self.assertEqual([line.split()[1] for line in lines[:-1]], list(jd.CHECKS))
        self.assertEqual(lines[-1], "jetos doctor: all ok")

    def test_lines_are_padded_like_jetos_check(self):
        _, out, _ = self.run_doctor()
        self.assertRegex(out.splitlines()[0], r"^ok    config    role server, servers: ")
        self.assertIn("ok    power     AC Power: sleep 0, autorestart 1", out)

    def test_doctor_only_reads(self):
        self.run_doctor()
        allowed = {("launchctl", "list"), ("tailscale", "status", "--json"), ("pmset", "-g", "custom"),
                   ("git", "-C", self.root, "rev-parse", "--is-inside-work-tree"),
                   ("git", "-C", self.root, "config", "--get", "core.hooksPath")}
        self.assertLessEqual(set(self.machine.ran), allowed)
        self.assertEqual(self.machine.probed, [("127.0.0.1", 31337)])

    def test_the_module_has_no_way_to_write(self):
        with open(jd.__file__, encoding="utf-8") as f:
            source = f.read()
        for pattern in (r"open\([^)]*['\"][wax]", r"os\.(remove|unlink|rename|replace|makedirs|mkdir|chmod)",
                        r"shutil\.", r"\.write\(", r"subprocess\.(Popen|call|check_call|check_output)"):
            self.assertIsNone(re.search(pattern, source), pattern)
        self.assertEqual(source.count("subprocess.run("), 1)  # Machine.run, and nowhere else


class ConfigFile(DoctorCase):
    def test_missing_config_warns_with_the_file_to_create_and_defaults_to_laptop(self):
        self.set_config(None)
        r = self.check("config")
        self.assertStatus(r, "warn")
        path = os.path.join(self.config_dir, "doctor.toml")
        self.assertIn(f"create {path}", r.findings[0].fix)
        self.assertEqual(self.check("power").summary, "skipped (laptop, no doctor.toml)")
        self.assertNotIn(path, self.machine.files)  # nothing created

    def test_jetos_config_dir_moves_the_file(self):
        other = os.path.join(self.tmp, "elsewhere")
        self.files[os.path.join(other, "doctor.toml")] = 'role = "laptop"\n'
        self.machine = FakeMachine(self.home, self.files, self.dirs, self.commands, environ={"JETOS_CONFIG_DIR": other})
        (r,) = jd.run_checks(["config"], self.machine, self.root)
        self.assertStatus(r, "ok")
        self.assertEqual(r.summary, "role laptop, servers: none")

    def test_invalid_toml_fails(self):
        self.set_config("role = \n")
        r = self.check("config")
        self.assertStatus(r, "FAIL")
        self.assertIn("isn't valid TOML", r.findings[0].text)

    def test_an_unknown_role_fails_and_falls_back_to_laptop(self):
        self.set_config('role = "desktop"\n')
        self.assertStatus(self.check("config"), "FAIL")
        self.assertEqual(self.check("power").summary, "skipped (laptop, no doctor.toml)")

    def test_servers_must_be_a_list_of_names(self):
        for bad in ('servers = "mini"\n', "servers = [1]\n", 'servers = [""]\n'):
            self.set_config(bad)
            self.assertStatus(self.check("config"), "FAIL")

    def test_an_unknown_key_warns(self):
        self.set_config('role = "laptop"\nservrs = ["x"]\n')
        r = self.check("config")
        self.assertStatus(r, "warn")
        self.assertIn("servrs", r.findings[0].text)

    def test_an_unreadable_config_fails(self):
        self.files[os.path.join(self.config_dir, "doctor.toml")] = PermissionError(13, "Permission denied")
        self.assertStatus(self.check("config"), "FAIL")


class Lifeos(DoctorCase):
    def test_clean_is_ok(self):
        r = self.check("lifeos")
        self.assertStatus(r, "ok")
        self.assertIn("no LifeOS hooks", r.summary)

    def test_a_hook_ts_command_fails_with_counts_and_the_cutover_fix(self):
        self.add_hook("PreToolUse", "$HOME/.claude/hooks/GateKeeper.hook.ts", "Bash")
        self.add_hook("PreToolUse", "$HOME/.claude/hooks/GateKeeper.hook.ts", "Write")
        self.add_hook("Stop", "$HOME/.claude/hooks/Chime.hook.ts")
        r = self.check("lifeos")
        self.assertStatus(r, "FAIL")
        f = self.finding(r, "2 LifeOS hooks registered: Chime, GateKeeper")
        self.assertEqual(f.fix, "bin/jetos migrate --role ROLE (ISA ISC-40)")
        self.assertIn("hooks 2", r.summary)

    def test_a_lifeos_tool_command_fails(self):
        self.add_hook("SessionStart", "bun $HOME/.claude/LIFEOS/TOOLS/WarmCache.ts --quiet")
        self.finding(self.check("lifeos"), "1 LifeOS hooks registered: WarmCache")

    def test_the_settings_generator_is_reported_separately(self):
        self.add_hook("SessionStart", "bun $HOME/.claude/LIFEOS/TOOLS/SettingsBackport.ts; bun "
                                      "$HOME/.claude/LIFEOS/TOOLS/MergeSettings.ts --system x")
        r = self.check("lifeos")
        self.assertStatus(r, "FAIL")
        self.finding(r, "settings.json generator runs every session (MergeSettings + SettingsBackport)")
        self.assertFalse([f for f in r.findings if "hooks registered" in f.text])
        self.assertIn("generator 1", r.summary)

    def test_an_http_hook_into_pulse_counts(self):
        self.add_hook("PreToolUse", "http://localhost:31337/hooks/skill-guard", "Skill", kind="http")
        self.finding(self.check("lifeos"), "hooks/skill-guard")

    def test_other_hooks_are_left_alone(self):
        self.add_hook("UserPromptSubmit", "codegraph prompt-hook")
        self.add_hook("PreToolUse", "http://localhost:8080/hook", kind="http")
        self.assertStatus(self.check("lifeos"), "ok")

    def test_malformed_hook_entries_are_skipped_not_crashed_on(self):
        s = self.settings()
        s["hooks"]["Odd"] = [None, {"hooks": "nope"}, {"hooks": [None, {"command": 5}]}]
        s["hooks"]["Odder"] = "nope"
        self.set_settings(s)
        self.assertStatus(self.check("lifeos"), "ok")

    def test_settings_local_json_is_checked_too(self):
        self.files[self.p(".claude", "settings.local.json")] = json.dumps(
            {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x/Chime.hook.ts"}]}]}})
        self.finding(self.check("lifeos"), "LifeOS hooks registered: Chime")

    def test_a_lifeos_statusline_fails(self):
        s = self.settings()
        s["statusLine"] = {"type": "command", "command": "$HOME/.claude/LIFEOS/StatusLine.sh"}
        self.set_settings(s)
        r = self.check("lifeos")
        self.finding(r, "statusLine runs LifeOS's")
        self.assertIn("statusline 1", r.summary)

    def test_settings_that_are_not_json_fail(self):
        self.files[self.p(".claude", "settings.json")] = "{not json"
        r = self.check("lifeos")
        self.assertStatus(r, "FAIL")
        self.finding(r, "isn't valid JSON")

    def test_lifeos_launchd_jobs_fail(self):
        self.commands[("launchctl", "list")] = jd.Ran(0, LAUNCHCTL_CLEAN + "3855\t0\tcom.lifeos.dashboard\n"
                                                      "-\t2\tcom.lifeos.nightly\n", "")
        r = self.check("lifeos")
        self.finding(r, "2 LifeOS launchd jobs loaded: com.lifeos.dashboard, com.lifeos.nightly")
        self.assertIn("launchd jobs 2", r.summary)

    def test_lifeos_jobs_under_the_older_pai_name_fail(self):
        self.commands[("launchctl", "list")] = jd.Ran(0, LAUNCHCTL_CLEAN + "-\t1\tcom.pai.pulse\n", "")
        self.finding(self.check("lifeos"), "1 LifeOS launchd jobs loaded: com.pai.pulse")
        self.dirs[self.p("Library", "LaunchAgents")] += ["com.pai.pulse.plist", "com.paintapp.helper.plist"]
        self.finding(self.check("lifeos"), "1 LifeOS plists in ~/Library/LaunchAgents: com.pai.pulse.plist")

    def test_the_hermes_gateway_fails_but_suffixed_gateways_do_not(self):
        self.commands[("launchctl", "list")] = jd.Ran(0, LAUNCHCTL_CLEAN + "3849\t0\tai.hermes.gateway\n", "")
        self.finding(self.check("lifeos"), "1 LifeOS launchd jobs loaded: ai.hermes.gateway")
        self.commands[("launchctl", "list")] = jd.Ran(0, LAUNCHCTL_CLEAN + "-\t0\tai.hermes.gateway-acme-po\n", "")
        self.assertStatus(self.check("lifeos"), "ok")

    def test_lifeos_plists_fail(self):
        self.dirs[self.p("Library", "LaunchAgents")] += ["com.lifeos.dashboard.plist", "ai.hermes.gateway.plist",
                                                         "ai.hermes.gateway-acme-po.plist"]
        r = self.check("lifeos")
        self.finding(r, "2 LifeOS plists in ~/Library/LaunchAgents: ai.hermes.gateway.plist, "
                        "com.lifeos.dashboard.plist")

    def test_no_launch_agents_folder_is_fine(self):
        del self.dirs[self.p("Library", "LaunchAgents")]
        self.assertStatus(self.check("lifeos"), "ok")

    def test_pulse_listening_fails(self):
        self.open_ports.add(("127.0.0.1", 31337))
        r = self.check("lifeos")
        self.finding(r, "127.0.0.1:31337 (Pulse)")
        self.assertIn("pulse 1", r.summary)

    def test_launchctl_missing_or_failing_warns(self):
        del self.commands[("launchctl", "list")]
        self.assertStatus(self.check("lifeos"), "warn")
        self.commands[("launchctl", "list")] = jd.Ran(1, "", "Unhandled error")
        r = self.check("lifeos")
        self.assertStatus(r, "warn")
        self.finding(r, "exited 1")

    def test_everything_at_once_counts_each_kind(self):
        self.add_hook("Stop", "$HOME/.claude/hooks/Chime.hook.ts")
        self.add_hook("SessionStart", "bun $HOME/.claude/LIFEOS/TOOLS/MergeSettings.ts")
        self.commands[("launchctl", "list")] = jd.Ran(0, LAUNCHCTL_CLEAN + "1\t0\tcom.lifeos.dashboard\n", "")
        self.dirs[self.p("Library", "LaunchAgents")].append("com.lifeos.dashboard.plist")
        self.open_ports.add(("127.0.0.1", 31337))
        r = self.check("lifeos")
        self.assertEqual(r.summary, "LifeOS present: hooks 1, generator 1, launchd jobs 1, plists 1, pulse 1")
        self.assertEqual(len(r.findings), 5)


class Pstack(DoctorCase):
    def test_pinned_installed_and_local_is_ok(self):
        r = self.check("pstack")
        self.assertStatus(r, "ok")
        self.assertIn("v9.4.0", r.summary)
        self.assertIn("installed at the pinned version", r.summary)

    def test_an_edited_vendored_tree_fails(self):
        write(os.path.join(self.root, "vendor", "open-pstack", "plugins", "pstack", "skills", "x", "SKILL.md"),
              "---\nname: x\n---\nlocal edit\n")
        r = self.check("pstack")
        self.assertStatus(r, "FAIL")
        self.finding(r, "no longer matches v9.4.0")

    def test_a_missing_lock_fails(self):
        os.remove(pstack.lock_path(self.root))
        self.assertStatus(self.check("pstack"), "FAIL")

    def test_an_installed_version_other_than_the_lock_fails(self):
        self.installed({"pstack@open-pstack": [{"scope": "user", "version": "9.5.0"}],
                        "jetos@jetos": [{"scope": "user", "version": "0.1.0"}]})
        r = self.check("pstack")
        self.assertStatus(r, "FAIL")
        self.assertIn("claude plugin install pstack@open-pstack", self.finding(r, "installed at 9.5.0").fix)

    def test_the_older_single_record_format_is_read(self):
        self.installed({"pstack@open-pstack": {"version": "9.4.0"}, "jetos@jetos": {"version": "0.1.0"}})
        self.assertStatus(self.check("pstack"), "ok")

    def test_a_github_marketplace_in_settings_fails(self):
        s = self.settings()
        s["extraKnownMarketplaces"]["open-pstack"] = {"source": {"source": "github", "repo": "example/open-pstack"}}
        self.set_settings(s)
        r = self.check("pstack")
        self.assertStatus(r, "FAIL")
        self.finding(r, "could update itself")

    def test_a_github_marketplace_in_known_marketplaces_fails(self):
        self.files[self.p(".claude", "plugins", "known_marketplaces.json")] = json.dumps(
            {"open-pstack": {"source": {"source": "github", "repo": "example/open-pstack"}}})
        r = self.check("pstack")
        self.assertStatus(r, "FAIL")
        self.finding(r, "known_marketplaces.json")

    def test_a_directory_somewhere_else_fails(self):
        s = self.settings()
        s["extraKnownMarketplaces"]["open-pstack"] = {"source": {"source": "directory", "path": "/opt/pstack"}}
        self.set_settings(s)
        self.assertStatus(self.check("pstack"), "FAIL")

    def test_not_installed_yet_warns_with_the_install_command(self):
        self.installed({"jetos@jetos": [{"version": "0.1.0"}]})
        r = self.check("pstack")
        self.assertStatus(r, "warn")
        fix = self.finding(r, "isn't installed yet").fix
        # Claude Code doesn't know the marketplace yet, and its plugin CLI ignores settings.json's declaration.
        self.assertTrue(fix.startswith("claude plugin marketplace add "), fix)
        self.assertTrue(fix.endswith("open-pstack && claude plugin install pstack@open-pstack"), fix)

    def test_a_known_marketplace_needs_only_the_install(self):
        self.installed({"jetos@jetos": [{"version": "0.1.0"}]})
        self.files[self.p(".claude", "plugins", "known_marketplaces.json")] = json.dumps(
            {"open-pstack": {"source": {"source": "directory", "path": ji.plugin_dir("pstack", self.root)}}})
        r = self.check("pstack")
        self.assertEqual(self.finding(r, "isn't installed yet").fix, "claude plugin install pstack@open-pstack")

    def test_no_marketplace_and_not_installed_warns_twice(self):
        self.installed({})
        self.set_settings({"model": "opus"})
        r = self.check("pstack")
        self.assertStatus(r, "warn")
        self.assertEqual(len(r.findings), 2)
        self.finding(r, "marketplace isn't registered")

    def test_installed_with_no_marketplace_entry_warns(self):
        self.set_settings({"model": "opus"})
        self.finding(self.check("pstack"), "no marketplace entry names open-pstack")

    def test_unreadable_installed_plugins_fails(self):
        self.files[self.p(".claude", "plugins", "installed_plugins.json")] = "[]"
        self.assertStatus(self.check("pstack"), "FAIL")


class Plugins(DoctorCase):
    def test_installed_from_this_repo_is_ok(self):
        self.assertStatus(self.check("plugins"), "ok")

    def test_not_installed_warns_with_its_install_command(self):
        self.installed({"pstack@open-pstack": [{"version": "9.4.0"}]})
        r = self.check("plugins")
        self.assertStatus(r, "warn")
        self.assertTrue(r.findings[0].fix.startswith("claude plugin marketplace add "), r.findings[0].fix)
        self.assertTrue(r.findings[0].fix.endswith(" && claude plugin install jetos@jetos"), r.findings[0].fix)
        self.files[self.p(".claude", "plugins", "known_marketplaces.json")] = json.dumps(
            {"jetos": {"source": {"source": "directory", "path": ji.plugin_dir("skills", self.root)}}})
        self.assertEqual(self.check("plugins").findings[0].fix, "claude plugin install jetos@jetos")

    def test_a_marketplace_that_is_not_this_repo_fails(self):
        s = self.settings()
        s["extraKnownMarketplaces"]["jetos"] = {"source": {"source": "github", "repo": "example/jetos"}}
        self.set_settings(s)
        self.assertStatus(self.check("plugins"), "FAIL")

    def test_no_marketplace_warns(self):
        self.set_settings({})
        self.finding(self.check("plugins"), "jetos marketplace isn't registered")


class Tailscale(DoctorCase):
    def test_servers_without_expiry_and_nothing_expiring_is_ok(self):
        r = self.check("tailscale")
        self.assertStatus(r, "ok")
        self.assertEqual(r.summary, "4 nodes; 2 servers checked, key expiry off on every server, nothing expires "
                                    "within 14 days")

    def test_a_server_with_key_expiry_fails_with_the_console_fix(self):
        self.set_tailnet(tailnet(node(MINI, "kestrels-mini", expiry="2027-06-01T00:00:00Z"),
                                 node(EDGE, "edge-relay")))
        r = self.check("tailscale")
        self.assertStatus(r, "FAIL")
        f = self.finding(r, f"server {MINI} has key expiry on (expires 2027-06-01)")
        self.assertEqual(f.fix, f"Tailscale admin console > Machines > {MINI} > ... > Disable key expiry")

    def test_a_server_missing_from_the_tailnet_fails(self):
        self.set_tailnet(tailnet(node(MINI, "kestrels-mini")))
        self.finding(self.check("tailscale"), f"server {EDGE!r} isn't in the tailnet")

    def test_hostnames_match_exactly_including_the_curly_apostrophe(self):
        self.set_config('role = "server"\nservers = ["Kestrel\'s Mini"]\n')  # straight apostrophe
        r = self.check("tailscale")
        self.assertStatus(r, "FAIL")
        self.finding(r, "isn't in the tailnet")
        self.set_config('role = "server"\nservers = ["kestrel’s mini"]\n')
        self.assertStatus(self.check("tailscale"), "FAIL")

    def test_a_key_expiring_within_14_days_warns(self):
        self.set_tailnet(tailnet(node(MINI, "kestrels-mini"), node(EDGE, "edge-relay"),
                                 node("finch-tablet", "finch-tablet", expiry="2027-01-10T15:00:00Z", expired=False)))
        r = self.check("tailscale")
        self.assertStatus(r, "warn")
        f = self.finding(r, "finch-tablet's key expires 2027-01-10 (in 6 days)")
        self.assertIn("Disable key expiry", f.fix)

    def test_the_14_day_boundary(self):
        at_14 = (FIXED_NOW + dt.timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
        past_14 = (FIXED_NOW + dt.timedelta(days=14, seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.set_tailnet(tailnet(node(MINI, "m"), node(EDGE, "e"), node("finch", "finch", expiry=at_14)))
        self.assertStatus(self.check("tailscale"), "warn")
        self.set_tailnet(tailnet(node(MINI, "m"), node(EDGE, "e"), node("finch", "finch", expiry=past_14)))
        self.assertStatus(self.check("tailscale"), "ok")

    def test_nanosecond_times_from_go_are_read(self):
        self.set_tailnet(tailnet(node(MINI, "m"), node(EDGE, "e"),
                                 node("finch", "finch", expiry="2027-01-06T01:02:03.123456789Z")))
        self.finding(self.check("tailscale"), "finch's key expires 2027-01-06 (in 1 day)")

    def test_expired_nodes_warn_once_with_a_count_and_names(self):
        self.set_tailnet(tailnet(node(MINI, "m"), node(EDGE, "e"),
                                 node("localhost", "old-tablet", expiry="2026-09-23T17:51:55Z", expired=True),
                                 node("localhost", "old-phone", expiry="2026-09-09T19:12:57Z", expired=True),
                                 node("Wren’s Phone", "wrens-phone", expiry="2026-12-30T00:00:00Z")))
        r = self.check("tailscale")
        self.assertStatus(r, "warn")
        self.assertEqual(len(r.findings), 1)
        f = r.findings[0]
        self.assertEqual(f.text, "3 nodes have expired keys: localhost (old-tablet), localhost (old-phone), "
                                 "Wren’s Phone")
        self.assertIn("Remove", f.fix)

    def test_the_expired_flag_counts_even_without_a_past_date(self):
        self.set_tailnet(tailnet(node(MINI, "m"), node(EDGE, "e"), node("finch", "finch", expired=True)))
        self.finding(self.check("tailscale"), "1 node has an expired key: finch")

    def test_a_fail_outranks_warnings_in_the_same_check(self):
        self.set_tailnet(tailnet(node(MINI, "m"),
                                 node("finch", "finch", expiry="2026-09-23T17:51:55Z", expired=True)))
        r = self.check("tailscale")
        self.assertEqual({f.level for f in r.findings}, {"FAIL", "warn"})
        self.assertStatus(r, "FAIL")

    def test_an_expired_server_fails_and_is_not_also_counted_as_expired(self):
        self.set_tailnet(tailnet(node(MINI, "m", expiry="2026-12-01T00:00:00Z", expired=True), node(EDGE, "e")))
        r = self.check("tailscale")
        self.assertStatus(r, "FAIL")
        self.assertEqual(len(r.findings), 1)

    def test_self_is_checked_too(self):
        self.set_tailnet(tailnet(node(MINI, "m"), node(EDGE, "e"),
                                 self_node=node("wren-laptop", "wren-laptop", expiry="2027-01-05T00:00:00Z")))
        self.finding(self.check("tailscale"), "wren-laptop's key expires")

    def test_an_unreadable_expiry_warns(self):
        self.set_tailnet(tailnet(node(MINI, "m"), node(EDGE, "e"), node("finch", "finch", expiry="soon")))
        self.finding(self.check("tailscale"), "couldn't read KeyExpiry for finch")

    def test_not_installed_warns(self):
        del self.commands[("tailscale", "status", "--json")]
        r = self.check("tailscale")
        self.assertStatus(r, "warn")
        self.assertIn("isn't installed", r.findings[0].text)
        self.assertIn(("/Applications/Tailscale.app/Contents/MacOS/Tailscale", "status", "--json"), self.machine.ran)

    def test_the_app_bundle_cli_is_used_when_tailscale_is_not_on_path(self):
        ran = self.commands.pop(("tailscale", "status", "--json"))
        self.commands[("/Applications/Tailscale.app/Contents/MacOS/Tailscale", "status", "--json")] = ran
        self.assertStatus(self.check("tailscale"), "ok")

    def test_a_failing_call_warns_not_fails(self):
        self.commands[("tailscale", "status", "--json")] = jd.Ran(1, "", "failed to connect to local tailscaled")
        r = self.check("tailscale")
        self.assertStatus(r, "warn")
        self.assertIn("failed to connect", r.findings[0].text)

    def test_output_that_is_not_json_warns(self):
        self.commands[("tailscale", "status", "--json")] = jd.Ran(0, "Logged out.", "")
        self.assertStatus(self.check("tailscale"), "warn")

    def test_a_stopped_backend_warns_instead_of_reporting_missing_servers(self):
        stopped = copy.deepcopy(HEALTHY_TAILNET)
        stopped["BackendState"], stopped["Peer"] = "Stopped", {}
        self.set_tailnet(stopped)
        r = self.check("tailscale")
        self.assertStatus(r, "warn")
        self.assertIn("Stopped", r.findings[0].text)

    def test_with_no_config_only_expiry_is_checked(self):
        self.set_config(None)
        self.set_tailnet(tailnet(node(MINI, "m", expiry="2027-06-01T00:00:00Z")))
        self.assertStatus(self.check("tailscale"), "ok")


class Power(DoctorCase):
    def test_a_server_with_sleep_0_and_autorestart_1_is_ok(self):
        self.assertStatus(self.check("power"), "ok")

    def test_a_laptop_is_skipped_and_pmset_is_not_run(self):
        self.set_config('role = "laptop"\n')
        r = self.check("power")
        self.assertStatus(r, "ok")
        self.assertEqual(r.summary, "skipped (laptop)")
        self.assertNotIn(("pmset", "-g", "custom"), self.machine.ran)

    def test_sleep_not_0_fails(self):
        self.commands[("pmset", "-g", "custom")] = jd.Ran(0, PMSET_SERVER.replace(
            " sleep                0", " sleep                1"), "")
        r = self.check("power")
        self.assertStatus(r, "FAIL")
        self.assertEqual(self.finding(r, "sleep is 1").fix, "sudo pmset -c sleep 0")

    def test_autorestart_0_fails(self):
        self.commands[("pmset", "-g", "custom")] = jd.Ran(0, PMSET_SERVER.replace(
            " autorestart          1", " autorestart          0"), "")
        self.assertEqual(self.finding(self.check("power"), "autorestart is 0").fix, "sudo pmset -c autorestart 1")

    def test_only_the_ac_section_counts(self):
        # The laptop format: Battery Power sleeps (1) but AC doesn't; AC has no autorestart line at all.
        self.commands[("pmset", "-g", "custom")] = jd.Ran(0, PMSET_LAPTOP, "")
        r = self.check("power")
        self.assertEqual(len(r.findings), 1)
        self.finding(r, "autorestart is unset")

    def test_a_trailing_note_after_a_value_is_ignored(self):
        self.commands[("pmset", "-g", "custom")] = jd.Ran(0, PMSET_SERVER.replace(
            " sleep                0", " sleep                0 (sleep prevented by powerd)"), "")
        self.assertStatus(self.check("power"), "ok")

    def test_no_ac_section_fails(self):
        self.commands[("pmset", "-g", "custom")] = jd.Ran(0, PMSET_LAPTOP.split("AC Power:")[0], "")
        self.finding(self.check("power"), "no AC Power section")

    def test_pmset_missing_or_failing_fails_on_a_server(self):
        del self.commands[("pmset", "-g", "custom")]
        self.assertStatus(self.check("power"), "FAIL")
        self.commands[("pmset", "-g", "custom")] = jd.Ran(1, "", "")
        self.assertStatus(self.check("power"), "FAIL")

    def test_the_section_parser(self):
        sections = jd.pmset_sections(PMSET_LAPTOP)
        self.assertEqual(sections["Battery Power"]["sleep"], "1")
        self.assertEqual(sections["AC Power"]["sleep"], "0")
        self.assertEqual(sections["AC Power"]["Sleep On Power Button"], "1")


class Install(DoctorCase):
    def test_converged_is_ok(self):
        r = self.check("install")
        self.assertStatus(r, "ok")
        self.assertEqual(r.summary, "bin/jetos install --role server would change nothing")

    def test_pending_changes_warn_with_what_would_change(self):
        self.set_settings({"model": "opus"})
        r = self.check("install")
        self.assertStatus(r, "warn")
        f = r.findings[0]
        hooks = sum(len(v) for v in ji.MANIFEST.values())
        self.assertEqual(f.text, f"~/.claude/settings.json would change: {hooks} hooks to add, statusline, pstack, "
                                 "skills")
        self.assertTrue(f.fix.startswith("bin/jetos install --role server"))

    def test_a_removed_jetos_hook_is_pending(self):
        s = self.settings()
        s["hooks"]["Stop"] = s["hooks"]["Stop"][:-1]
        self.set_settings(s)
        self.finding(self.check("install"), "1 hooks to add")

    def test_the_push_gate_off_is_pending(self):
        self.commands[("git", "-C", self.root, "config", "--get", "core.hooksPath")] = jd.Ran(1, "", "")
        r = self.check("install")
        self.assertStatus(r, "warn")
        self.finding(r, "doesn't run the checks before a push")

    def test_not_a_git_clone_skips_the_push_gate(self):
        self.commands[("git", "-C", self.root, "rev-parse", "--is-inside-work-tree")] = jd.Ran(128, "", "")
        self.commands[("git", "-C", self.root, "config", "--get", "core.hooksPath")] = jd.Ran(1, "", "")
        self.assertStatus(self.check("install"), "ok")

    def test_unreadable_settings_warn(self):
        self.files[self.p(".claude", "settings.json")] = "{"
        self.finding(self.check("install"), "install would refuse")

    def test_no_settings_file_is_pending(self):
        del self.files[self.p(".claude", "settings.json")]
        self.assertStatus(self.check("install"), "warn")


class Memory(DoctorCase):
    """LM Studio is installed (~/.lmstudio/bin/lms), its server lists the model, both notes have vectors, and the
    LaunchAgent is on disk and loaded: ok. Each test breaks one thing."""

    MODELS = "http://127.0.0.1:1234/v1/models"

    def setUp(self):
        super().setUp()
        notes_dir = self.p(".config", "jetos", "memory", "notes")
        self.notes = [jetos_memory.Note(os.path.join(notes_dir, "a.md"), "Tailscale keys", "Servers need expiry off.",
                                        Counter(), 0),
                      jetos_memory.Note(os.path.join(notes_dir, "b.md"), "Pricing", "By team size.", Counter(), 0)]
        self.note_sets[notes_dir] = self.notes
        self.cache = self.p(".local", "state", "jetos", "memory-vectors.json")
        self.files[self.cache] = self.cache_text(self.notes)
        self.dirs[self.p(".lmstudio")] = ["bin", "models"]
        self.dirs[self.p(".lmstudio", "bin")] = ["lms"]
        self.app = os.path.join(ji.SYSTEM_APPLICATIONS, ji.LMSTUDIO_APP)
        self.dirs[self.app] = ["Contents"]
        self.agent = self.p("Library", "LaunchAgents", "com.jetos.lmstudio-server.plist")
        self.files[self.agent] = ji.lmstudio_agent(self.home, self.p(".lmstudio", "bin", "lms")).decode()
        self.commands[("launchctl", "list")] = jd.Ran(0, LAUNCHCTL_CLEAN + "-\t0\tcom.jetos.lmstudio-server\n", "")
        self.http[self.MODELS] = (200, json.dumps({"data": [
            {"id": "text-embedding-nomic-embed-text-v1.5", "object": "model"},
            {"id": "qwen/qwen3.6-27b", "object": "model"}], "object": "list"}))

    def cache_text(self, notes, model="text-embedding-nomic-embed-text-v1.5"):
        """The cache as the hook writes it: keys hash the model and the exact text embedded."""
        vector = base64.b64encode(struct.pack("<768f", *([1.0] + [0.0] * 767))).decode()
        keys = [hashlib.sha256(f"{model}\nsearch_document: {n.title}\n{n.body}".encode()).hexdigest() for n in notes]
        return json.dumps({"model": model, "dims": 768, "vectors": {k: vector for k in keys}})

    def test_everything_in_place_is_ok_with_the_count(self):
        r = self.check("memory")
        self.assertStatus(r, "ok")
        self.assertEqual(r.summary, "memory recall uses keywords and meaning; 2 of 2 notes have vectors")

    def test_without_lm_studio_it_is_ok_on_keywords_and_asks_nothing(self):
        del self.dirs[self.p(".lmstudio")]
        del self.dirs[self.p(".lmstudio", "bin")]
        del self.dirs[self.app]
        self.files[self.agent] = None
        r = self.check("memory")
        self.assertStatus(r, "ok")
        self.assertEqual(r.summary, "memory recall uses keywords only (LM Studio isn't installed here)")
        self.assertEqual(self.machine.fetched, [])

    def test_the_cli_left_behind_without_the_app_is_keywords_only(self):
        # A Mac where LM Studio's app was removed keeps ~/.lmstudio/bin/lms, which can't start a server.
        del self.dirs[self.app]
        self.files[self.agent] = None
        r = self.check("memory")
        self.assertStatus(r, "ok")
        self.assertEqual(r.summary, "memory recall uses keywords only (LM Studio isn't installed here)")
        self.assertEqual(self.machine.fetched, [])

    def test_a_jetos_agent_left_without_the_app_warns_with_jetos_install(self):
        del self.dirs[self.app]
        r = self.check("memory")
        self.assertStatus(r, "warn")
        f = self.finding(r, "but LM Studio isn't installed here, so it fails each time")
        self.assertEqual(f.fix, "jetos install")
        self.assertEqual(self.machine.fetched, [])

    def test_the_app_in_the_users_own_applications_counts(self):
        del self.dirs[self.app]
        self.dirs[self.p("Applications", ji.LMSTUDIO_APP)] = ["Contents"]
        self.assertStatus(self.check("memory"), "ok")
        self.assertEqual(self.machine.fetched, [self.MODELS])

    def test_the_server_off_warns_with_its_start_command(self):
        for answer in (None, (500, "{}"), (200, "<html>"), (200, '{"data": 3}')):
            with self.subTest(answer=answer):
                self.http[self.MODELS] = answer
                r = self.check("memory")
                self.assertStatus(r, "warn")
                f = self.finding(r, "LM Studio's server is off, so memory recall uses keywords only")
                self.assertEqual(f.fix, "lms server start")

    def test_a_server_without_the_model_warns(self):
        self.http[self.MODELS] = (200, json.dumps({"data": [{"id": "qwen/qwen3.6-27b"}]}))
        f = self.finding(self.check("memory"), "doesn't list text-embedding-nomic-embed-text-v1.5")
        self.assertEqual(f.fix, "lms get nomic-embed-text-v1.5")

    def test_notes_without_vectors_warn_with_the_embed_command(self):
        self.files[self.cache] = self.cache_text(self.notes[:1])
        r = self.check("memory")
        self.assertStatus(r, "warn")
        f = self.finding(r, "1 of 2 memory notes have no vector yet")
        self.assertEqual(f.fix, "jetos memory embed")

    def test_an_edited_note_has_no_vector_until_it_is_embedded_again(self):
        self.notes[1].body = "By team size, per step."
        self.finding(self.check("memory"), "1 of 2 memory notes have no vector yet")

    def test_no_cache_or_another_models_cache_means_no_vectors(self):
        for text in (None, self.cache_text(self.notes, model="another-embedder"), "{not json"):
            with self.subTest(text=text):
                self.files[self.cache] = text
                self.finding(self.check("memory"), "2 of 2 memory notes have no vector yet")

    def test_no_launch_agent_warns_with_jetos_install(self):
        for text in (None, "<plist>not ours</plist>"):
            with self.subTest(text=text):
                self.files[self.agent] = text
                f = self.finding(self.check("memory"), "nothing starts LM Studio's server at login")
                self.assertEqual(f.fix, "jetos install")

    def test_an_agent_that_is_not_loaded_warns_with_jetos_install(self):
        self.commands[("launchctl", "list")] = jd.Ran(0, LAUNCHCTL_CLEAN, "")
        f = self.finding(self.check("memory"), "isn't loaded")
        self.assertEqual(f.fix, "jetos install")

    def test_doctor_only_reads_lm_studio(self):
        self.files[self.cache] = None
        self.check("memory")
        self.assertEqual(self.machine.fetched, [self.MODELS])
        self.assertLessEqual(set(self.machine.ran), {("launchctl", "list")})

    def test_the_jetos_agent_is_never_counted_as_lifeos(self):
        self.dirs[self.p("Library", "LaunchAgents")].append("com.jetos.lmstudio-server.plist")
        self.assertStatus(self.check("lifeos"), "ok")


class LocalHttp(unittest.TestCase):
    """The real Machine's GET and PATH lookup, against a server and a folder these tests make themselves."""

    def test_http_get(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"path": self.path}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        port = server.server_address[1]
        m = jd.Machine(home=tempfile.gettempdir(), environ={})
        try:
            self.assertEqual(m.http_get(f"http://127.0.0.1:{port}/v1/models"), (200, '{"path": "/v1/models"}'))
        finally:
            server.shutdown()
            server.server_close()
        self.assertIsNone(m.http_get(f"http://127.0.0.1:{port}/v1/models"))

    def test_which_reads_this_machines_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            tool = os.path.join(tmp, "lms")
            write(tool, "#!/bin/sh\n")
            os.chmod(tool, 0o700)
            self.assertEqual(jd.Machine(home=tmp, environ={"PATH": f"/nonexistent{os.pathsep}{tmp}"}).which("lms"),
                             tool)
            self.assertIsNone(jd.Machine(home=tmp, environ={}).which("lms"))


class Cli(DoctorCase):
    def test_a_warning_alone_exits_0(self):
        self.set_config(None)
        code, out, _ = self.run_doctor()
        self.assertEqual(code, 0, out)
        self.assertIn("warn  config", out)
        self.assertTrue(out.rstrip().endswith("jetos doctor: no failures; warnings in config"))

    def test_any_fail_exits_1_and_every_non_ok_line_names_its_fix(self):
        self.open_ports.add(("127.0.0.1", 31337))
        self.set_config(None)
        code, out, _ = self.run_doctor()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  lifeos", out)
        detail = [line for line in out.splitlines() if line.startswith("      ")]
        self.assertTrue(detail)
        for line in detail:
            self.assertRegex(line, r"^      (warn|FAIL): .+\. Fix: \S")
        self.assertIn("jetos doctor: lifeos failed; warnings in config", out)

    def test_json(self):
        self.open_ports.add(("127.0.0.1", 31337))
        code, out, _ = self.run_doctor("--json")
        self.assertEqual(code, 1)
        doc = json.loads(out)
        self.assertFalse(doc["ok"])
        self.assertEqual([c["name"] for c in doc["checks"]], list(jd.CHECKS))
        lifeos = doc["checks"][1]
        self.assertEqual(lifeos["status"], "FAIL")
        self.assertEqual(lifeos["findings"][0]["fix"], "bin/jetos migrate --role ROLE (ISA ISC-40)")
        self.assertEqual(set(lifeos["findings"][0]), {"level", "text", "fix"})

    def test_json_keeps_curly_apostrophes(self):
        self.set_tailnet(tailnet(node(EDGE, "e")))
        _, out, _ = self.run_doctor("--json", "--only", "tailscale")
        self.assertIn(MINI, out)

    def test_json_when_healthy(self):
        code, out, _ = self.run_doctor("--json")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

    def test_only_runs_the_named_checks_in_order(self):
        code, out, _ = self.run_doctor("--only", "power,tailscale")
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[1] for line in out.splitlines()[:-1]], ["tailscale", "power"])
        self.assertNotIn(("launchctl", "list"), self.machine.ran)
        self.assertEqual(self.machine.probed, [])

    def test_only_with_a_failing_check_exits_1(self):
        self.open_ports.add(("127.0.0.1", 31337))
        self.assertEqual(self.run_doctor("--only", "lifeos")[0], 1)
        self.assertEqual(self.run_doctor("--only", "power")[0], 0)

    def test_bad_arguments_exit_2_without_reading_anything(self):
        for argv in (["--only", "bogus"], ["--only"], ["--only", ","], ["--verbose"]):
            code, out, err = self.run_doctor(*argv)
            self.assertEqual(code, 2, argv)
            self.assertEqual(out, "")
            self.assertTrue(err)
            self.assertEqual(self.machine.ran, [])
        self.assertIn("Checks: config, lifeos", self.run_doctor("--only", "bogus")[2])

    def test_a_crashing_check_fails_instead_of_passing(self):
        with mock.patch.dict(jd.RUNNERS, {"power": lambda ctx: 1 / 0}):
            code, out, _ = self.run_doctor("--only", "power")
        self.assertEqual(code, 1)
        self.assertIn("FAIL  power     the check itself crashed", out)

    def test_bin_jetos_dispatches_to_doctor(self):
        import runner
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            self.assertEqual(runner.main(["doctor", "--only", "bogus"]), 2)
        self.assertIn("unknown check bogus", err.getvalue())


class LocalMachine(unittest.TestCase):
    """The real Machine, on things these tests make themselves."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = jd.Machine(home=self.tmp, environ={})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_read_and_listdir(self):
        self.assertIsNone(self.m.read(os.path.join(self.tmp, "absent")))
        self.assertIsNone(self.m.listdir(os.path.join(self.tmp, "absent")))
        write(os.path.join(self.tmp, "d", "f.txt"), "hello")
        self.assertEqual(self.m.read(os.path.join(self.tmp, "d", "f.txt")), "hello")
        self.assertEqual(self.m.listdir(os.path.join(self.tmp, "d")), ["f.txt"])
        with self.assertRaises(OSError):
            self.m.read(os.path.join(self.tmp, "d"))

    def test_run(self):
        self.assertIsNone(self.m.run(["jetos-doctor-no-such-command-anywhere"]))
        ok = self.m.run([sys.executable, "-c", "print('hi')"])
        self.assertEqual((ok.code, ok.stdout), (0, "hi\n"))
        slow = self.m.run([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2)
        self.assertEqual(slow.code, 124)

    def test_port_open(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        try:
            self.assertTrue(self.m.port_open("127.0.0.1", port))
        finally:
            server.close()
        self.assertFalse(self.m.port_open("127.0.0.1", port))

    def test_env_and_now(self):
        m = jd.Machine(home=self.tmp, environ={"JETOS_CONFIG_DIR": "/x", "EMPTY": ""})
        self.assertEqual(m.env("JETOS_CONFIG_DIR"), "/x")
        self.assertIsNone(m.env("EMPTY"))
        self.assertEqual(m.now().tzinfo, dt.timezone.utc)


if __name__ == "__main__":
    unittest.main()
