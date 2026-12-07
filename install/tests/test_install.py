"""Tests for `jetos install` (ISA ISC-7). Every test runs against a throwaway home folder and repo copy."""
import io
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import jetos_install as ji  # noqa: E402
import jetos_embed  # noqa: E402  (jetos_install put memory/ on the path)

THEIRS = {"model": "opus", "permissions": {"allow": ["Bash(ls:*)"]},
          "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "their-hook.sh"}]}]},
          "statusLine": {"type": "command", "command": "their-statusline.sh"}}


class FakeLaunchd:
    """launchctl for the tests: records every call, answers `print` from what's loaded, and tracks bootstrap and
    bootout. refuse makes bootstrap fail."""

    def __init__(self):
        self.calls, self.loaded, self.refuse = [], set(), False

    def __call__(self, argv):
        self.calls.append(list(argv))
        verb, target = argv[1], argv[-1]
        if verb == "print":
            return 0 if target in self.loaded else 113
        if verb == "bootstrap":
            if self.refuse:
                return 5
            self.loaded.add(f"{argv[2]}/{os.path.basename(target)[:-len('.plist')]}")
            return 0
        if verb == "bootout":
            self.loaded.discard(target)
            return 0
        raise AssertionError(f"unexpected launchctl call {argv}")

    def changes(self):
        return [c for c in self.calls if c[1] != "print"]


class InstallerCase(unittest.TestCase):
    """A throwaway home folder with a git repo in it; no tests of its own."""
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.root = os.path.join(self.home, "projects", "jetos")
        os.makedirs(self.root)
        subprocess.run(["git", "init", "-q", self.root], check=True, capture_output=True,
                       env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
        os.makedirs(os.path.join(self.root, "claude"))
        with open(os.path.join(self.root, "claude", "CLAUDE.md"), "w") as f:
            f.write("# JetOS\n")
        # The carried permission rules (ISC-33): the real files, so the "permissions" component has its input.
        shutil.copytree(os.path.join(HERE, "..", "permissions"), os.path.join(self.root, "install", "permissions"))
        self.env = mock.patch.dict(os.environ, {"HOME": self.home, "JETOS_CONFIG_DIR": os.path.join(self.home, "cfg"),
                                                "JETOS_STATE_DIR": os.path.join(self.home, "state")})
        self.env.start()
        # This machine's own /Applications must not decide whether LM Studio counts as installed.
        self.apps = mock.patch.object(ji, "SYSTEM_APPLICATIONS", os.path.join(self.home, "system-applications"))
        self.apps.start()
        self.launchd = FakeLaunchd()

    def tearDown(self):
        self.apps.stop()
        self.env.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    @property
    def settings_path(self):
        return os.path.join(self.home, ".claude", "settings.json")

    def write_settings(self, data):
        os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
        with open(self.settings_path, "w") as f:
            json.dump(data, f)

    def settings(self, path=None):
        with open(path or self.settings_path) as f:
            return json.load(f)

    def run_it(self, *argv):
        out = io.StringIO()
        code = ji.plan_and_apply(list(argv), self.home, self.root, now=1765000000, out=out, launchctl=self.launchd)
        return code, out.getvalue()

    def jetos_commands(self, data):
        return [h["command"] for groups in data.get("hooks", {}).values() for g in groups for h in g["hooks"]
                if ji.is_jetos(h["command"])]


class Installer(InstallerCase):
    def test_installs_every_hook_and_the_statusline_and_keeps_everything_else(self):
        self.write_settings(THEIRS)
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        data = self.settings()
        self.assertEqual(len(self.jetos_commands(data)), sum(len(v) for v in ji.MANIFEST.values()))
        self.assertEqual(data["model"], "opus")
        # Their rule stays, and JetOS's carried rules (ISC-33) are added beside it.
        self.assertIn("Bash(ls:*)", data["permissions"]["allow"])
        self.assertIn("mcp__claude_ai_Gmail__send_message", data["permissions"]["ask"])
        self.assertIn({"matcher": "Bash", "hooks": [{"type": "command", "command": "their-hook.sh"}]},
                      data["hooks"]["PreToolUse"])
        self.assertTrue(ji.is_jetos(data["statusLine"]["command"]))

    def test_a_second_run_changes_nothing(self):
        self.write_settings(THEIRS)
        self.run_it("install")
        with open(self.settings_path, "rb") as f:
            first = f.read()
        backups = [n for n in os.listdir(os.path.dirname(self.settings_path)) if ".jetos-backup-" in n]
        code, out = self.run_it("install")
        self.assertEqual(code, 0)
        self.assertIn("unchanged", out)
        with open(self.settings_path, "rb") as f:
            self.assertEqual(f.read(), first)
        self.assertEqual(backups, [n for n in os.listdir(os.path.dirname(self.settings_path)) if ".jetos-backup-" in n])

    def test_commands_use_home_not_a_hardcoded_path(self):
        self.run_it("install")
        for command in self.jetos_commands(self.settings()) + [self.settings()["statusLine"]["command"]]:
            self.assertIn("$HOME/projects/jetos/", command)
            self.assertNotIn(self.home, command)

    def test_pstack_is_enabled_from_the_vendored_folder_and_uninstalls_cleanly(self):
        other_market = {"claude-plugins-official": {"source": {"source": "git", "url": "https://example.invalid/x.git"}}}
        self.write_settings({**THEIRS, "extraKnownMarketplaces": other_market,
                             "enabledPlugins": {"stripe@claude-plugins-official": True}})
        self.run_it("install")
        data = self.settings()
        self.assertEqual(data["extraKnownMarketplaces"]["open-pstack"],
                         {"source": {"source": "directory", "path": os.path.join(self.root, "vendor", "open-pstack")}})
        self.assertTrue(data["enabledPlugins"]["pstack@open-pstack"])
        self.assertIn("claude-plugins-official", data["extraKnownMarketplaces"])
        self.assertIn("unchanged", self.run_it("install")[1])
        self.run_it("uninstall")
        data = self.settings()
        self.assertEqual(data["extraKnownMarketplaces"], other_market)
        self.assertEqual(data["enabledPlugins"], {"stripe@claude-plugins-official": True})

    def test_someone_elses_open_pstack_entry_is_not_taken_by_uninstall(self):
        theirs = {"open-pstack": {"source": {"source": "github", "repo": "ericlitman/open-pstack"}}}
        self.write_settings({"extraKnownMarketplaces": theirs, "enabledPlugins": {"pstack@open-pstack": True}})
        self.run_it("uninstall")
        self.assertEqual(self.settings()["extraKnownMarketplaces"], theirs)
        self.assertEqual(self.settings()["enabledPlugins"], {"pstack@open-pstack": True})

    def test_a_local_open_pstack_folder_elsewhere_is_not_ours(self):
        theirs = {"open-pstack": {"source": {"source": "directory", "path": os.path.join(self.home, "my-pstack")}}}
        self.write_settings({"extraKnownMarketplaces": theirs})
        self.run_it("uninstall")
        self.assertEqual(self.settings()["extraKnownMarketplaces"], theirs)

    def test_pstack_notes_say_what_settings_cannot_do(self):
        code, out = self.run_it("install")
        self.assertIn("the pstack plugin folder has no .claude-plugin/marketplace.json", out)
        self.assertIn("claude plugin install pstack@open-pstack", out)
        os.makedirs(os.path.join(self.root, "vendor", "open-pstack", ".claude-plugin"))
        with open(os.path.join(self.root, "vendor", "open-pstack", ".claude-plugin", "marketplace.json"), "w") as f:
            f.write("{}")
        os.makedirs(os.path.join(self.home, ".claude", "plugins"))
        with open(os.path.join(self.home, ".claude", "plugins", "installed_plugins.json"), "w") as f:
            json.dump({"version": 2, "plugins": {"pstack@open-pstack": [{}]}}, f)
        code, out = self.run_it("install")
        self.assertNotIn("the pstack plugin folder has no", out)
        self.assertNotIn("claude plugin install pstack@open-pstack", out)
        self.assertIn("claude plugin install jetos@jetos", out)

    def test_the_install_note_adds_a_marketplace_claude_code_does_not_know(self):
        _, out = self.run_it("install")
        self.assertIn("claude plugin marketplace add ", out)
        os.makedirs(os.path.join(self.home, ".claude", "plugins"), exist_ok=True)
        with open(os.path.join(self.home, ".claude", "plugins", "known_marketplaces.json"), "w") as f:
            json.dump({"open-pstack": {}, "jetos": {}}, f)
        _, out = self.run_it("install")
        self.assertNotIn("claude plugin marketplace add", out)
        self.assertIn("Once per machine: claude plugin install jetos@jetos", out)

    def test_an_install_command_quotes_a_path_with_a_space(self):
        command = ji.plugin_install_command("skills", "/Volumes/My Drive/jetos", {})
        self.assertEqual(command, "claude plugin marketplace add '/Volumes/My Drive/jetos' && "
                                  "claude plugin install jetos@jetos")
        self.assertEqual(ji.plugin_install_command("skills", "/opt/jetos", {"jetos": {}}),
                         "claude plugin install jetos@jetos")
        self.assertEqual(ji.plugin_install_command("pstack", "/opt/jetos", None),
                         "claude plugin marketplace add /opt/jetos/vendor/open-pstack && "
                         "claude plugin install pstack@open-pstack")

    def test_jetos_skills_are_a_local_plugin_from_the_repo_root(self):
        self.write_settings(THEIRS)
        self.run_it("install")
        data = self.settings()
        self.assertEqual(data["extraKnownMarketplaces"]["jetos"],
                         {"source": {"source": "directory", "path": self.root}})
        self.assertTrue(data["enabledPlugins"]["jetos@jetos"])
        self.run_it("uninstall")
        data = self.settings()
        self.assertNotIn("extraKnownMarketplaces", data)
        self.assertNotIn("enabledPlugins", data)
        code, out = self.run_it("install", "--only", "skills")
        data = self.settings()
        self.assertEqual(sorted(data["enabledPlugins"]), ["jetos@jetos"])
        self.assertNotIn("hooks", {k: v for k, v in data.items() if k == "hooks" and any(
            ji.is_jetos(h["command"]) for g in sum(v.values(), []) for h in g["hooks"])})

    def test_the_real_repo_is_a_valid_jetos_marketplace(self):
        repo = os.path.abspath(os.path.join(HERE, "..", ".."))
        with open(os.path.join(repo, ".claude-plugin", "marketplace.json")) as f:
            market = json.load(f)
        self.assertEqual(market["name"], "jetos")
        self.assertEqual(market["plugins"][0]["name"], "jetos")
        plugin_root = os.path.join(repo, market["plugins"][0]["source"])
        with open(os.path.join(plugin_root, ".claude-plugin", "plugin.json")) as f:
            self.assertEqual(json.load(f)["name"], "jetos")
        self.assertTrue(os.path.isfile(os.path.join(plugin_root, "skills", "ram", "SKILL.md")))

    def test_a_repo_reached_through_a_home_link_still_uses_home(self):
        drive = tempfile.mkdtemp()  # like the mini: ~/projects is a link to an external drive
        self.addCleanup(shutil.rmtree, drive, True)
        real_root = os.path.join(drive, "projects", "jetos")
        os.makedirs(real_root)
        os.symlink(os.path.join(drive, "projects"), os.path.join(self.home, "linked"))
        self.assertEqual(ji.home_form(os.path.realpath(real_root)), "$HOME/linked/jetos")
        self.assertEqual(ji.home_form("/somewhere/else"), "/somewhere/else")

    def test_events_matchers_and_order_follow_the_manifest(self):
        self.run_it("install")
        hooks = self.settings()["hooks"]
        for event, entries in ji.MANIFEST.items():
            got = [(g.get("matcher"), g["hooks"][0]["command"].split("/hooks/")[1].split('"')[0], g["hooks"][0]["timeout"])
                   for g in hooks[event]]
            self.assertEqual(got, list(entries))

    def test_a_changed_file_is_backed_up_first(self):
        self.write_settings(THEIRS)
        code, out = self.run_it("install")
        backups = [n for n in os.listdir(os.path.dirname(self.settings_path)) if ".jetos-backup-" in n]
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.settings(os.path.join(os.path.dirname(self.settings_path), backups[0])), THEIRS)

    def test_uninstall_takes_out_only_jetos(self):
        self.write_settings(THEIRS)
        self.run_it("install")
        code, out = self.run_it("uninstall")
        self.assertEqual(code, 0, out)
        data = self.settings()
        self.assertEqual(self.jetos_commands(data), [])
        self.assertEqual(data["hooks"], THEIRS["hooks"])
        self.assertNotIn("statusLine", data)  # JetOS's statusline replaced theirs, so uninstall leaves none
        self.assertEqual(data["model"], "opus")

    def test_refuses_while_lifeos_is_installed_but_dry_run_shows_the_plan(self):
        os.makedirs(os.path.join(self.home, ".claude", "LIFEOS"))
        self.write_settings(THEIRS)
        code, out = self.run_it("install")
        self.assertEqual(code, 1)
        self.assertIn("bin/jetos migrate --role ROLE", out)
        self.assertEqual(self.settings(), THEIRS)
        code, out = self.run_it("install", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn(f"would change  $HOME/.claude/settings.json: {sum(len(v) for v in ji.MANIFEST.values())} hooks added",
                      out)
        self.assertEqual(self.settings(), THEIRS)

    def test_a_project_gets_only_the_statusline_by_default(self):
        project = os.path.join(self.home, "projects", "demo")
        os.makedirs(os.path.join(project, ".claude"))
        with open(os.path.join(project, ".claude", "settings.local.json"), "w") as f:
            json.dump({"permissions": {"allow": ["Bash(make:*)"]}}, f)
        os.makedirs(os.path.join(self.home, ".claude", "LIFEOS"))  # a project trial works alongside LifeOS
        code, out = self.run_it("install", "--project", project)
        self.assertEqual(code, 0, out)
        data = self.settings(os.path.join(project, ".claude", "settings.local.json"))
        self.assertEqual(data["permissions"], {"allow": ["Bash(make:*)"]})
        self.assertTrue(ji.is_jetos(data["statusLine"]["command"]))
        self.assertNotIn("hooks", data)
        code, out = self.run_it("install", "--project", project, "--only", "hooks,statusline")
        self.assertEqual(len(self.jetos_commands(self.settings(os.path.join(project, ".claude", "settings.local.json")))),
                         sum(len(v) for v in ji.MANIFEST.values()))

    def test_an_invalid_settings_file_is_never_overwritten(self):
        os.makedirs(os.path.dirname(self.settings_path))
        with open(self.settings_path, "w") as f:
            f.write("{ not json")
        code, out = self.run_it("install")
        self.assertEqual(code, 1)
        self.assertIn("isn't valid JSON", out)
        with open(self.settings_path) as f:
            self.assertEqual(f.read(), "{ not json")

    def test_sets_the_push_gate_once(self):
        code, out = self.run_it("install")
        self.assertIn("changed    git core.hooksPath githooks", out)
        code, out = self.run_it("install")
        self.assertIn("unchanged  git core.hooksPath githooks", out)

    def test_names_what_it_cannot_create(self):
        code, out = self.run_it("install")
        self.assertIn("phone guard has no protected number", out)
        self.assertIn("No memory core on this machine", out)
        os.makedirs(os.path.join(self.home, "cfg", "memory"))
        with open(os.path.join(self.home, "cfg", "protected-numbers"), "w") as f:
            f.write("# fixture\nabcd:ef01\n")
        with open(os.path.join(self.home, "cfg", "memory", "core.md"), "w") as f:
            f.write("# core\n")
        code, out = self.run_it("install")
        self.assertNotIn("phone guard", out)
        self.assertNotIn("memory core", out)

    def test_bad_arguments(self):
        self.assertEqual(self.run_it("install", "--only", "everything")[0], 2)
        self.assertEqual(self.run_it("install", "--frobnicate")[0], 2)


class Role(InstallerCase):
    """--role is saved for `jetos doctor` and the push gate (ISC-40); an existing role file is the user's."""

    @property
    def role_path(self):
        return os.path.join(self.home, "cfg", "doctor.toml")

    def test_a_new_machine_gets_its_role_saved(self):
        code, out = self.run_it("install", "--role", "work")
        self.assertEqual(code, 0, out)
        with open(self.role_path) as f:
            self.assertTrue(f.read().startswith('role = "work"'))
        self.assertEqual(os.stat(self.role_path).st_mode & 0o777, 0o600)
        code, out = self.run_it("install", "--role", "work")
        self.assertIn("unchanged", out.split("doctor.toml")[0].splitlines()[-1])

    def test_a_different_saved_role_is_reported_not_rewritten(self):
        os.makedirs(os.path.dirname(self.role_path))
        with open(self.role_path, "w") as f:
            f.write('role = "laptop"\n')
        code, out = self.run_it("install", "--role", "work")
        self.assertEqual(code, 1)
        self.assertIn("says role laptop, not work", out)
        with open(self.role_path) as f:
            self.assertEqual(f.read(), 'role = "laptop"\n')

    def test_no_role_flag_and_dry_runs_save_nothing(self):
        self.run_it("install")
        self.run_it("install", "--role", "server", "--dry-run")
        self.assertFalse(os.path.exists(self.role_path))

    def test_an_unknown_role_is_refused(self):
        code, _ = self.run_it("install", "--role", "desktop")
        self.assertEqual(code, 2)

    def test_install_says_when_auto_mode_trusts_no_one(self):
        _, out = self.run_it("install", "--dry-run")
        self.assertIn("automode.json", out)
        os.makedirs(os.path.join(self.home, "cfg"), exist_ok=True)
        with open(os.path.join(self.home, "cfg", "automode.json"), "w") as f:
            json.dump({"environment": ["Source control: github.com/example-owner"]}, f)
        _, out = self.run_it("install", "--dry-run")
        self.assertNotIn("trusts no outside destination", out)


class UserSettings(InstallerCase):
    """~/.config/jetos/settings.json, the user's own knobs, applied last as a JSON merge patch."""

    def write_mine(self, data):
        os.makedirs(os.path.join(self.home, "cfg"), exist_ok=True)
        with open(os.path.join(self.home, "cfg", "settings.json"), "w") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def test_merge_patch_follows_rfc_7386(self):
        target = {"a": 1, "env": {"X": "1", "Y": "2"}, "drop": True, "list": [1, 2]}
        patch = {"a": 2, "env": {"Y": None, "Z": "3"}, "drop": None, "list": [3], "new": {"n": 1}}
        self.assertEqual(ji.merge_patch(target, patch),
                         {"a": 2, "env": {"X": "1", "Z": "3"}, "list": [3], "new": {"n": 1}})
        self.assertEqual(target["env"], {"X": "1", "Y": "2"})  # the input is never changed

    def test_the_users_knobs_win_and_a_second_run_changes_nothing(self):
        self.write_settings({"theme": "light", "env": {"KEEP": "1"}, "spinnerTipsOverride": {"tips": ["ad"]}})
        self.write_mine({"theme": "dark", "model": "opus", "env": {"BASH_DEFAULT_TIMEOUT_MS": "600000"},
                         "spinnerTipsOverride": None})
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        s = self.settings()
        self.assertEqual((s["theme"], s["model"]), ("dark", "opus"))
        self.assertEqual(s["env"], {"KEEP": "1", "BASH_DEFAULT_TIMEOUT_MS": "600000"})
        self.assertNotIn("spinnerTipsOverride", s)
        _, out = self.run_it("install")
        self.assertIn(f"unchanged  {ji.home_form(self.settings_path)}", out)

    def test_a_broken_settings_file_is_refused_and_nothing_changes(self):
        self.write_settings({"theme": "light"})
        self.write_mine("[1, 2]")
        code, out = self.run_it("install")
        self.assertEqual(code, 1)
        self.assertIn("can't be read", out)
        self.assertEqual(self.settings(), {"theme": "light"})

    def test_a_project_install_ignores_the_users_settings(self):
        self.write_mine({"theme": "dark"})
        project = os.path.join(self.home, "proj")
        os.makedirs(project)
        self.run_it("install", "--project", project)
        with open(os.path.join(project, ".claude", "settings.local.json")) as f:
            self.assertNotIn("theme", json.load(f))


class Launcher(InstallerCase):
    """~/.local/bin/jetos, so skills and agents can run `jetos` from any repo."""

    @property
    def target(self):
        return os.path.join(self.home, ".local", "bin", "jetos")

    def test_install_links_it_and_a_second_run_leaves_it(self):
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.islink(self.target))
        self.assertEqual(os.path.realpath(self.target), os.path.realpath(os.path.join(self.root, "bin", "jetos")))
        _, out = self.run_it("install")
        self.assertIn("unchanged", [l for l in out.splitlines() if "launcher" in l][0])

    def test_something_else_there_is_left_alone(self):
        os.makedirs(os.path.dirname(self.target))
        with open(self.target, "w") as f:
            f.write("mine\n")
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertIn("JetOS leaves it", out)
        with open(self.target) as f:
            self.assertEqual(f.read(), "mine\n")

    def test_a_dry_run_and_a_project_install_make_nothing(self):
        self.run_it("install", "--dry-run")
        self.run_it("install", "--project", self.root)
        self.assertFalse(os.path.lexists(self.target))

    def test_uninstall_removes_only_its_own_link(self):
        self.run_it("install")
        self.run_it("uninstall")
        self.assertFalse(os.path.lexists(self.target))
        os.makedirs(os.path.dirname(self.target), exist_ok=True)
        os.symlink("/somewhere/else", self.target)
        self.run_it("uninstall")
        self.assertTrue(os.path.islink(self.target))


class ClaudeMd(InstallerCase):
    """The claude-md component: ~/.claude/CLAUDE.md becomes a link to the repo's claude/CLAUDE.md."""

    @property
    def target(self):
        return os.path.join(self.home, ".claude", "CLAUDE.md")

    @property
    def source(self):
        return os.path.join(self.root, "claude", "CLAUDE.md")

    def backups(self):
        folder = os.path.dirname(self.target)
        return sorted(n for n in os.listdir(folder) if n.startswith("CLAUDE.md.jetos-backup-")) \
            if os.path.isdir(folder) else []

    def existing(self, text="# their CLAUDE.md\n"):
        os.makedirs(os.path.dirname(self.target), exist_ok=True)
        with open(self.target, "w") as f:
            f.write(text)

    def test_links_the_repo_file_and_a_second_run_changes_nothing(self):
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertTrue(ji.is_our_link(self.target, self.root))
        self.assertEqual(os.readlink(self.target), self.source)  # reached through the home folder, as $HOME/projects
        self.assertIn("linked     $HOME/.claude/CLAUDE.md -> $HOME/projects/jetos/claude/CLAUDE.md", out)
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertIn("unchanged  $HOME/.claude/CLAUDE.md (JetOS's link)", out)
        self.assertEqual(self.backups(), [])
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.target))), ["CLAUDE.md", "settings.json"])

    def test_an_existing_file_is_moved_aside_never_deleted(self):
        self.existing()
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertTrue(ji.is_our_link(self.target, self.root))
        (backup,) = self.backups()
        self.assertRegex(backup, r"^CLAUDE\.md\.jetos-backup-\d{8}-\d{6}$")
        with open(os.path.join(os.path.dirname(self.target), backup)) as f:
            self.assertEqual(f.read(), "# their CLAUDE.md\n")
        self.assertIn(f"backup     $HOME/.claude/{backup}", out)

    def test_someone_elses_link_is_moved_aside_as_a_link_and_its_target_is_untouched(self):
        dotfiles = os.path.join(self.home, "dotfiles", "CLAUDE.md")  # today's setup: a link into dotfiles
        os.makedirs(os.path.dirname(dotfiles))
        with open(dotfiles, "w") as f:
            f.write("# dotfiles copy\n")
        os.makedirs(os.path.dirname(self.target))
        os.symlink(dotfiles, self.target)
        self.run_it("install")
        backup = os.path.join(os.path.dirname(self.target), self.backups()[0])
        self.assertTrue(os.path.islink(backup))
        self.assertEqual(os.readlink(backup), dotfiles)
        with open(dotfiles) as f:
            self.assertEqual(f.read(), "# dotfiles copy\n")

    def test_a_broken_link_is_moved_aside_too(self):
        os.makedirs(os.path.dirname(self.target))
        os.symlink(os.path.join(self.home, "gone.md"), self.target)
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertTrue(ji.is_our_link(self.target, self.root))
        self.assertEqual(len(self.backups()), 1)

    def test_backups_made_in_the_same_second_never_replace_each_other(self):
        self.existing("# first\n")
        self.run_it("install")
        self.run_it("uninstall")
        self.existing("# second\n")
        self.run_it("install")  # same `now` as the first run, so the same timestamp
        first, second = self.backups()
        self.assertEqual(second, first + "-1")
        contents = []
        for name in (first, second):
            with open(os.path.join(os.path.dirname(self.target), name)) as f:
                contents.append(f.read())
        self.assertEqual(contents, ["# first\n", "# second\n"])

    def test_dry_run_reports_and_changes_nothing(self):
        self.existing()
        code, out = self.run_it("install", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("would link $HOME/.claude/CLAUDE.md -> $HOME/projects/jetos/claude/CLAUDE.md, moving the "
                      "existing one aside to $HOME/.claude/CLAUDE.md.jetos-backup-", out)
        self.assertFalse(os.path.islink(self.target))
        self.assertEqual(self.backups(), [])

    def test_refused_while_lifeos_is_installed(self):
        os.makedirs(os.path.join(self.home, ".claude", "LIFEOS"))
        self.existing()
        code, out = self.run_it("install", "--only", "claude-md")
        self.assertEqual(code, 1)
        self.assertIn("bin/jetos migrate --role ROLE", out)
        self.assertFalse(os.path.islink(self.target))
        self.assertEqual(self.backups(), [])
        code, out = self.run_it("install", "--only", "claude-md", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("would link $HOME/.claude/CLAUDE.md", out)
        self.assertFalse(os.path.islink(self.target))

    def test_uninstall_removes_only_its_own_link(self):
        self.existing()
        self.run_it("install")
        code, out = self.run_it("uninstall", "--dry-run")
        self.assertIn("would remove $HOME/.claude/CLAUDE.md (JetOS's link)", out)
        self.assertTrue(ji.is_our_link(self.target, self.root))
        code, out = self.run_it("uninstall")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.target))
        self.assertEqual(len(self.backups()), 1)  # the file it replaced stays where install put it
        self.assertIn(f"the file it replaced is $HOME/.claude/{self.backups()[0]}", out)

    def test_uninstall_leaves_a_file_or_link_that_is_not_jetos(self):
        self.existing()
        code, out = self.run_it("uninstall")
        self.assertIn("isn't JetOS's link, so it stays", out)
        with open(self.target) as f:
            self.assertEqual(f.read(), "# their CLAUDE.md\n")
        os.unlink(self.target)
        elsewhere = os.path.join(self.home, "other.md")
        with open(elsewhere, "w") as f:
            f.write("x")
        os.symlink(elsewhere, self.target)
        self.run_it("uninstall")
        self.assertEqual(os.readlink(self.target), elsewhere)

    def test_a_project_never_gets_it(self):
        project = os.path.join(self.home, "projects", "demo")
        os.makedirs(project)
        code, out = self.run_it("install", "--project", project, "--only", "claude-md")
        self.assertEqual(code, 2)
        self.assertIn("user scope only", out)
        self.run_it("install", "--project", project, "--only", "hooks,statusline")
        self.run_it("uninstall", "--project", project)
        self.assertFalse(os.path.lexists(self.target))
        self.assertFalse(os.path.lexists(os.path.join(project, "CLAUDE.md")))

    def test_other_components_leave_it_alone(self):
        self.existing()
        self.run_it("install", "--only", "hooks,statusline")
        self.assertFalse(os.path.islink(self.target))
        self.assertEqual(self.backups(), [])

    def test_a_missing_repo_file_is_refused_and_nothing_moves(self):
        os.unlink(self.source)
        self.existing()
        code, out = self.run_it("install")
        self.assertEqual(code, 1)
        self.assertIn("claude/CLAUDE.md is missing", out)
        self.assertFalse(os.path.islink(self.target))
        self.assertEqual(self.backups(), [])

    def test_a_folder_in_the_way_is_refused(self):
        os.makedirs(self.target)
        code, out = self.run_it("install")
        self.assertEqual(code, 1)
        self.assertIn("is a folder", out)
        self.assertTrue(os.path.isdir(self.target))

    def test_a_failed_swap_puts_the_original_back(self):
        self.existing()
        with mock.patch.object(ji.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.run_it("install", "--only", "claude-md")
        with open(self.target) as f:
            self.assertEqual(f.read(), "# their CLAUDE.md\n")
        self.assertFalse(os.path.islink(self.target))
        self.assertEqual(self.backups(), [])
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.target)) if ".jetos-new-" in n], [])

    def test_the_link_goes_through_a_home_link(self):
        drive = tempfile.mkdtemp()  # like the mini: ~/linked is a link to an external drive holding the repo
        self.addCleanup(shutil.rmtree, drive, True)
        os.makedirs(os.path.join(drive, "jetos", "claude"))
        with open(os.path.join(drive, "jetos", "claude", "CLAUDE.md"), "w") as f:
            f.write("# JetOS\n")
        os.symlink(drive, os.path.join(self.home, "linked"))
        real_root = os.path.realpath(os.path.join(drive, "jetos"))
        self.assertEqual(ji.link_text(real_root, self.home), os.path.join(self.home, "linked", "jetos", "claude",
                                                                          "CLAUDE.md"))
        self.assertEqual(ji.link_text("/elsewhere/jetos", self.home), "/elsewhere/jetos/claude/CLAUDE.md")


class LMStudioAgent(InstallerCase):
    """The LaunchAgent that starts LM Studio's server at login, so memory recall keeps its meaning after a reboot.
    LM Studio is a fake lms in the throwaway home; launchd is FakeLaunchd."""

    def setUp(self):
        super().setUp()
        self.lms = os.path.join(self.home, ".lmstudio", "bin", "lms")
        os.makedirs(os.path.dirname(self.lms))
        with open(self.lms, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(self.lms, 0o700)
        self.app = os.path.join(self.home, "Applications", "LM Studio.app")
        os.makedirs(self.app)
        self.service = f"gui/{os.getuid()}/com.jetos.lmstudio-server"

    @property
    def target(self):
        return os.path.join(self.home, "Library", "LaunchAgents", "com.jetos.lmstudio-server.plist")

    def agent(self):
        with open(self.target, "rb") as f:
            return plistlib.load(f)

    def test_install_writes_the_agent_and_loads_it(self):
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertIn("wrote      ~/Library/LaunchAgents/com.jetos.lmstudio-server.plist", out.replace("$HOME", "~"))
        agent = self.agent()
        where = urllib.parse.urlsplit(jetos_embed.URL)  # the address memory recall calls
        self.assertEqual(agent["ProgramArguments"],
                         [self.lms, "server", "start", "--port", str(where.port), "--bind", where.hostname])
        self.assertEqual(agent["ProgramArguments"][3:], ["--port", "1234", "--bind", "127.0.0.1"])
        self.assertIs(agent["RunAtLoad"], True)
        self.assertNotIn("KeepAlive", agent)
        log = os.path.join(self.home, "state", "lmstudio-server.log")
        self.assertEqual((agent["StandardOutPath"], agent["StandardErrorPath"]), (log, log))
        self.assertTrue(os.path.isdir(os.path.dirname(log)))
        self.assertEqual(self.launchd.changes(), [["launchctl", "bootstrap", f"gui/{os.getuid()}", self.target]])

    def test_a_second_run_changes_nothing(self):
        self.run_it("install")
        with open(self.target, "rb") as f:
            first = f.read()
        self.launchd.calls.clear()
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertIn("unchanged  $HOME/Library/LaunchAgents/com.jetos.lmstudio-server.plist", out)
        self.assertEqual(self.launchd.changes(), [])
        with open(self.target, "rb") as f:
            self.assertEqual(f.read(), first)

    def test_an_agent_on_disk_but_not_loaded_is_loaded(self):
        self.run_it("install")
        self.launchd.loaded.clear()  # e.g. booted out by hand
        self.launchd.calls.clear()
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertIn("loaded     $HOME/Library/LaunchAgents/com.jetos.lmstudio-server.plist", out)
        self.assertEqual(self.launchd.changes(), [["launchctl", "bootstrap", f"gui/{os.getuid()}", self.target]])

    def test_its_own_agent_with_other_content_is_rewritten_and_reloaded(self):
        os.makedirs(os.path.dirname(self.target))
        with open(self.target, "wb") as f:
            plistlib.dump({"Label": "com.jetos.lmstudio-server", "ProgramArguments": ["/old/lms", "server", "start"],
                           "RunAtLoad": True}, f)
        self.launchd.loaded.add(self.service)
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.agent()["ProgramArguments"][0], self.lms)
        self.assertEqual(self.launchd.changes(), [["launchctl", "bootout", self.service],
                                                  ["launchctl", "bootstrap", f"gui/{os.getuid()}", self.target]])

    def test_a_file_that_is_not_jetos_is_left_alone(self):
        os.makedirs(os.path.dirname(self.target))
        for mine in (b"not a plist\n", plistlib.dumps({"Label": "com.example.mine"})):
            with open(self.target, "wb") as f:
                f.write(mine)
            code, out = self.run_it("install")
            self.assertEqual(code, 0, out)
            self.assertIn("is something else, so JetOS leaves it", out)
            with open(self.target, "rb") as f:
                self.assertEqual(f.read(), mine)
            self.run_it("uninstall")
            with open(self.target, "rb") as f:
                self.assertEqual(f.read(), mine)
        self.assertEqual(self.launchd.changes(), [])

    def test_dry_run_shows_it_and_changes_nothing(self):
        code, out = self.run_it("install", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("would write $HOME/Library/LaunchAgents/com.jetos.lmstudio-server.plist "
                      "(lms server start --port 1234 --bind 127.0.0.1 at login)", out)
        self.assertFalse(os.path.exists(self.target))
        self.assertEqual(self.launchd.changes(), [])

    def test_a_refused_load_fails_the_install(self):
        self.launchd.refuse = True
        code, out = self.run_it("install")
        self.assertEqual(code, 1, out)
        self.assertIn("launchctl bootstrap", out)

    def test_uninstall_boots_it_out_and_removes_it(self):
        self.run_it("install")
        self.launchd.calls.clear()
        code, out = self.run_it("uninstall", "--dry-run")
        self.assertIn("would remove $HOME/Library/LaunchAgents/com.jetos.lmstudio-server.plist", out)
        self.assertTrue(os.path.exists(self.target))
        self.assertEqual(self.launchd.changes(), [])
        self.run_it("uninstall")
        self.assertFalse(os.path.exists(self.target))
        self.assertEqual(self.launchd.changes(), [["launchctl", "bootout", self.service]])
        self.assertEqual(self.launchd.loaded, set())

    def test_without_lm_studio_nothing_is_written_and_install_says_so(self):
        os.remove(self.lms)
        for argv in (["install"], ["install", "--dry-run"]):
            code, out = self.run_it(*argv)
            self.assertEqual(code, 0, out)
            self.assertIn("LM Studio isn't installed (its app and ~/.lmstudio/bin/lms), so memory recall uses "
                          "keywords only", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, "Library")))
        self.assertEqual(self.launchd.calls, [])

    def test_the_cli_left_behind_without_the_app_is_not_lm_studio(self):
        # Removing LM Studio's app leaves ~/.lmstudio/bin/lms, and `lms server start` then crashes at every login.
        os.rmdir(self.app)
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertIn("LM Studio isn't installed", out)
        self.assertFalse(os.path.exists(self.target))
        self.assertEqual(self.launchd.changes(), [])

    def test_the_app_in_the_system_applications_folder_counts(self):
        os.rmdir(self.app)
        os.makedirs(os.path.join(ji.SYSTEM_APPLICATIONS, "LM Studio.app"))
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(self.target))

    def test_its_agent_goes_once_lm_studio_is_gone(self):
        self.run_it("install")
        self.launchd.calls.clear()
        os.rmdir(self.app)
        code, out = self.run_it("install", "--dry-run")
        self.assertIn("would remove $HOME/Library/LaunchAgents/com.jetos.lmstudio-server.plist", out)
        self.assertTrue(os.path.exists(self.target))
        code, out = self.run_it("install")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(self.target))
        self.assertEqual(self.launchd.changes(), [["launchctl", "bootout", self.service]])
        code, out = self.run_it("install")  # and then stays gone
        self.assertEqual(self.launchd.changes(), [["launchctl", "bootout", self.service]])

    def test_a_project_never_gets_it(self):
        self.run_it("install", "--project", self.root)
        self.assertFalse(os.path.exists(self.target))
        code, out = self.run_it("install", "--project", self.root, "--only", "lmstudio")
        self.assertEqual(code, 2, out)

    def test_never_mistaken_for_lifeos(self):
        self.assertFalse(f"{ji.LMSTUDIO_LABEL}.plist".startswith(ji.LIFEOS_AGENT_PREFIXES))


class WriteSettings(unittest.TestCase):
    def test_writing_identical_content_is_a_no_op_with_no_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            self.assertEqual(ji.write_settings(path, {"a": 1}, 0), "")   # new file: written, nothing to back up
            self.assertIsNone(ji.write_settings(path, {"a": 1}, 1))      # same content: untouched
            self.assertEqual(os.listdir(tmp), ["settings.json"])


class Matching(unittest.TestCase):
    def test_only_commands_ending_in_the_marker_are_jetos(self):
        self.assertTrue(ji.is_jetos('python3 "$HOME/projects/jetos/hooks/x.py" # jetos'))
        self.assertFalse(ji.is_jetos('python3 "$HOME/projects/jetos/hooks/x.py"'))
        self.assertFalse(ji.is_jetos("echo '# jetos' && rm -rf build"))
        self.assertFalse(ji.is_jetos(None))


if __name__ == "__main__":
    unittest.main()
