"""Tests for `jetos migrate` (ISA ISC-40, 19, 21). Each runs against a throwaway home folder holding a small fake
LifeOS, and a stand-in for LifeOS's own uninstaller that keeps its contract: a JSON plan on a dry run, and with
--apply it moves the planned paths into the trash and takes its hook entries out of settings.json.

Every phone number here is a 555-01xx placeholder, the range reserved for fiction.
"""
import hashlib
import io
import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALL = os.path.join(HERE, "..")
sys.path.insert(0, INSTALL)
sys.path.insert(0, os.path.join(INSTALL, "..", "check"))
import migrate  # noqa: E402
import jetos_install as ji  # noqa: E402
import phone_guard  # noqa: E402
import prepush  # noqa: E402

PROTECTED = "5035550123"
NOW = 1765100000
TEMPLATE_ALLOW = "Bash(git status:*)"


def read(path):
    with open(path) as f:
        return f.read()


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def load_json(path):
    with open(path) as f:
        return json.load(f)


def dump_json(path, data):
    with open(path, "w") as f:
        json.dump(data, f)


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)


def snapshot(top, skip=()):
    """path -> content hash or link target, for every file and link under top."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(top):
        dirnames[:] = [d for d in dirnames if os.path.join(dirpath, d) not in skip]
        for name in dirnames + filenames:
            p = os.path.join(dirpath, name)
            if os.path.islink(p):
                out[p] = "-> " + os.readlink(p)
            elif os.path.isfile(p):
                out[p] = hashlib.sha256(read_bytes(p)).hexdigest()
    return out


def command(path):
    return {"type": "command", "command": path}


class FakeUninstaller:
    """LifeOS's Tools/Uninstall.ts, as far as its contract goes."""

    def __init__(self, home, refuse=None, fail_apply=None, recreate=False):
        self.home, self.refuse, self.fail_apply, self.calls = home, refuse, fail_apply, []
        self.recreate = recreate  # a leftover job that recreates ~/.claude/LIFEOS after the uninstall

    def plan(self, trash):
        c = os.path.join(self.home, ".claude")
        return {"ok": True, "configRoot": c, "configDir": os.path.join(self.home, ".config", "LIFEOS"),
                "trash": trash,
                "hooks": {"remove": [{"event": "PreToolUse", "matcher": "", "key": "cmd:§ROOT§/hooks/LifeOSHook.hook.ts",
                                      "by": "manifest"}], "keepForeign": 4, "manifestPresent": True},
                "trees": {"move": [os.path.join(c, "LIFEOS"), os.path.join(c, "hooks", "LifeOSHook.hook.ts"),
                                   os.path.join(c, "hooks", "lib"), os.path.join(c, "skills", "LifeOS")],
                          "unlink": [os.path.join(c, "LIFEOS", "USER"), os.path.join(c, "LIFEOS", "MEMORY")]},
                "services": {"labels": ["com.lifeos.pulse"]}}

    def __call__(self, argv, cwd):
        self.calls.append(list(argv))
        trash = argv[argv.index("--trash") + 1]
        plan = self.plan(trash)
        if self.refuse:
            return 2, json.dumps({**plan, "ok": False, "refused": self.refuse}), ""
        if "--apply" not in argv:
            return 0, json.dumps({**plan, "dryRun": True}), ""
        if self.fail_apply:
            return 1, json.dumps({"ok": False, "applied": True, "plan": plan,
                                  "report": {"ok": False, "step": "move", "trash": trash, "error": self.fail_apply}}), ""
        os.makedirs(trash, mode=0o700)
        for link in plan["trees"]["unlink"]:
            os.unlink(link)
        for src in plan["trees"]["move"]:
            shutil.move(src, os.path.join(trash, os.path.relpath(src, self.home).replace(os.sep, "__")))
        path = os.path.join(self.home, ".claude", "settings.json")
        settings = load_json(path)
        for event in list(settings["hooks"]):
            settings["hooks"][event] = [g for g in settings["hooks"][event]
                                        if not any("LifeOSHook" in h.get("command", "") for h in g["hooks"])]
            if not settings["hooks"][event]:
                del settings["hooks"][event]
        settings["permissions"]["allow"] = [r for r in settings["permissions"]["allow"] if r != TEMPLATE_ALLOW]
        if self.recreate:
            os.makedirs(os.path.join(self.home, ".claude", "LIFEOS", "MEMORY", "STATE", "workflows"))
        dump_json(path, settings)
        return 0, json.dumps({"ok": True, "applied": True, "plan": plan, "report": {"ok": True, "trash": trash}}), ""


class MigrateCase(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp())
        self.cfg = os.path.join(self.home, "cfg")
        self.root = os.path.join(self.home, "projects", "jetos")
        os.makedirs(os.path.join(self.root, "claude"))
        write(os.path.join(self.root, "claude", "CLAUDE.md"), "# JetOS\n")
        shutil.copytree(os.path.join(INSTALL, "permissions"), os.path.join(self.root, "install", "permissions"))
        c = os.path.join(self.home, ".claude")
        # LifeOS's software, its data in a dotfiles-style folder, and the links between them.
        self.user = os.path.join(self.home, "dotfiles", "lifeos", "USER")
        write(os.path.join(c, "LIFEOS", "VERSION"), "8.761.0\n")
        os.symlink(self.user, os.path.join(c, "LIFEOS", "USER"))
        os.symlink(os.path.join(self.user, "MEMORY"), os.path.join(c, "LIFEOS", "MEMORY"))
        os.makedirs(os.path.join(self.home, ".config", "LIFEOS"))
        os.symlink(self.user, os.path.join(self.home, ".config", "LIFEOS", "USER"))
        write(os.path.join(self.home, ".config", "LIFEOS", "google", "token.json"), "{}\n", 0o600)
        k = os.path.join(self.user, "MEMORY", "KNOWLEDGE")
        write(os.path.join(k, "Ideas", "idea-one.md"), "---\ntitle: \"Idea one\"\n---\nA plain note.\n")
        write(os.path.join(k, "People", "pat-example.md"), "# Pat Example\nWorks on the roof.\n")
        write(os.path.join(k, "Companies", "acme.md"), "# Acme\nOld office line: (503) 555-0123. Fax 503-555-0188.\n")
        write(os.path.join(self.user, "CONTACTS.md"), "# Contacts\n- Pat Example\n")
        write(os.path.join(self.user, "TELOS", "TELOS.md"), "# Goals\n")
        write(os.path.join(c, "skills", "LifeOS", "Tools", "Uninstall.ts"), "// the real one runs on bun\n")
        write(os.path.join(c, "hooks", "LifeOSHook.hook.ts"), "import { x } from './lib/paths';\n")
        write(os.path.join(c, "hooks", "lib", "paths.ts"), "export const x = 1;\n")
        write(os.path.join(c, "hooks", "Broken.hook.ts"), "import { x } from './lib/paths';\nconsole.log(x);\n")
        write(os.path.join(c, "hooks", "AcmeGate.hook.ts"), "console.log('gate');\n")
        write(os.path.join(c, "hooks", "PromptGuard.hook.ts"), "console.log('guard');\n")
        write(os.path.join(c, "hooks", "WorkGuard.hook.ts"), "console.log('the employer guard');\n")
        h = "$HOME/.claude/hooks/"
        self.settings_path = os.path.join(c, "settings.json")
        write(self.settings_path, json.dumps({
            "hooks": {
                "PreToolUse": [{"matcher": "", "hooks": [command(h + "LifeOSHook.hook.ts")]},
                               {"matcher": "Bash", "hooks": [command(h + "AcmeGate.hook.ts"), command(h + "PromptGuard.hook.ts"),
                                                             command(h + "WorkGuard.hook.ts")]}],
                "PostToolUse": [{"matcher": "Write", "hooks": [command(h + "Broken.hook.ts")]}],
                "UserPromptSubmit": [{"hooks": [command("codegraph prompt-hook")]}]},
            "permissions": {"allow": ["Bash(ls:*)", TEMPLATE_ALLOW], "deny": ["Read(~/.ssh/**)"]},
            "autoMode": {"environment": ["Source control: github.com/template-author"]}}))
        salt = secrets.token_bytes(16)
        write(os.path.join(self.cfg, "protected-numbers"), f"{salt.hex()}:{phone_guard.digest(salt, PROTECTED)}\n")
        # The user's own LifeOS-era hook, which only their map knows (D13).
        write(os.path.join(self.cfg, "migrate.json"), json.dumps({"replaced": {"AcmeGate.hook.ts": "ported: hooks/release_gate.py"}}))
        self.env = mock.patch.dict(os.environ, {"HOME": self.home, "JETOS_CONFIG_DIR": self.cfg})
        self.env.start()
        self.fake = FakeUninstaller(self.home)
        self.launchctl_calls = []
        self.launchctl = lambda argv: self.launchctl_calls.append(list(argv)) or 0

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    def run_it(self, role="work", apply=False, unguarded=False, fake=None, export=True):
        out = io.StringIO()
        ctx = migrate.Context(home=self.home, root=self.root, apply=apply, unguarded=unguarded, now=NOW, out=out,
                              export=export,
                              uninstaller=fake or self.fake, launchctl=self.launchctl, run_doctor=False)
        try:
            code = migrate.migrate(ctx, role)
        except migrate.Stop as e:
            out.write(f"Stopped: {e}\n")
            code = 1
        return code, out.getvalue()

    def settings(self):
        return load_json(self.settings_path)

    def commands(self):
        s = self.settings()
        return [h.get("command") for groups in s.get("hooks", {}).values() for g in groups for h in g["hooks"]]

    def backup_folder(self):
        base = os.path.join(self.home, migrate.BACKUPS)
        folders = sorted(os.listdir(base)) if os.path.isdir(base) else []
        return os.path.join(base, folders[-1]) if folders else None


class Plan(MigrateCase):
    def test_the_plan_changes_nothing(self):
        before = snapshot(self.home)
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertEqual(snapshot(self.home), before)
        self.assertTrue(all("--apply" not in call for call in self.fake.calls))
        self.assertIn("Nothing changed", out)

    def test_the_plan_says_what_each_step_will_do(self):
        code, out = self.run_it()
        self.assertIn("4 memory notes and contacts", out)  # 3 notes in KNOWLEDGE, plus CONTACTS.md
        self.assertIn("1 file(s) carry a protected number", out)
        self.assertIn("number replaced in", out)
        self.assertIn("acme.md", out)
        self.assertIn("4 paths and 1 hook entries", out)
        # LifeOS's own hook entry is the uninstaller's to remove, so it isn't counted as a leftover.
        self.assertIn("5 registrations outlive LifeOS's uninstall: 3 go, 2 stay", out)
        self.assertIn("goes: AcmeGate.hook.ts: ported: hooks/release_gate.py", out)  # the user's own map
        self.assertIn("goes: PromptGuard.hook.ts: replaced: hooks/prompt_guard.py", out)  # the generic one
        self.assertIn("goes: Broken.hook.ts: it imports ./lib/paths", out)
        self.assertIn("stays: WorkGuard.hook.ts: still runs", out)
        self.assertIn("stays: runs no script file", out)
        self.assertIn("writes a starter", out)

    def test_the_number_never_appears_in_what_it_prints(self):
        for apply in (False, True):
            _, out = self.run_it(apply=apply)
            for form in ("555-0123", "5550123", "555.0123"):
                self.assertNotIn(form, out)


class Apply(MigrateCase):
    def setUp(self):
        super().setUp()
        self.data_before = snapshot(self.user)
        self.repo_before = snapshot(self.root)
        self.code, self.out = self.run_it(apply=True)
        self.folder = self.backup_folder()

    def test_it_finishes(self):
        self.assertEqual(self.code, 0, self.out)
        self.assertIn("Done. Keep", self.out)

    def test_the_backup_is_private_and_holds_the_data_home_and_settings(self):
        self.assertEqual(stat.S_IMODE(os.stat(self.folder).st_mode), 0o700)
        archive = os.path.join(self.folder, "lifeos-backup.tar.gz")
        self.assertEqual(stat.S_IMODE(os.stat(archive).st_mode), 0o600)
        with tarfile.open(archive) as tar:
            names = set(tar.getnames())
        for name in ("data-home/USER/CONTACTS.md", "data-home/USER/MEMORY/KNOWLEDGE/Companies/acme.md",
                     "data-home/google/token.json", "claude/settings.json", "claude/hooks/WorkGuard.hook.ts"):
            self.assertIn(name, names)
        manifest = load_json(os.path.join(self.folder, "backup-manifest.json"))
        self.assertEqual(set(manifest), names)
        self.assertIn("rehearsed", self.out)

    def test_notes_come_across_and_the_number_does_not(self):
        notes = os.path.join(self.cfg, "memory", "notes")
        src = os.path.join(self.user, "MEMORY", "KNOWLEDGE", "Ideas", "idea-one.md")
        self.assertEqual(read(os.path.join(notes, "Ideas", "idea-one.md")), read(src))
        self.assertTrue(os.path.isfile(os.path.join(notes, "CONTACTS.md")))
        acme = read(os.path.join(notes, "Companies", "acme.md"))
        self.assertIn(phone_guard.REDACTED, acme)
        self.assertIn("503-555-0188", acme)
        self.assertFalse(phone_guard.contains_protected(acme, phone_guard.load_protected()))
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(notes, "Companies", "acme.md")).st_mode), 0o600)
        rows = load_json(os.path.join(self.folder, "export-manifest.json"))
        self.assertEqual(len(rows), 4)

    def test_lifeos_is_gone_and_its_data_home_is_untouched(self):
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "LIFEOS")))
        self.assertTrue(os.path.isdir(os.path.join(self.folder, "lifeos-trash")))
        self.assertEqual(snapshot(self.user), self.data_before)
        self.assertTrue(os.path.islink(os.path.join(self.home, ".config", "LIFEOS", "USER")))

    def test_leftover_hooks_go_only_when_broken_or_replaced(self):
        cmds = self.commands()
        self.assertFalse(any("Broken.hook.ts" in c for c in cmds))
        self.assertFalse(any("AcmeGate.hook.ts" in c or "PromptGuard.hook.ts" in c for c in cmds))
        self.assertTrue(any("WorkGuard.hook.ts" in c for c in cmds))
        self.assertIn("codegraph prompt-hook", cmds)
        self.assertTrue(any(ji.is_jetos(c) for c in cmds))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "settings.before-hook-cleanup.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".claude", "hooks", "AcmeGate.hook.ts")))

    def test_jetos_is_installed_with_the_machines_role(self):
        s = self.settings()
        self.assertIn("Read(~/.ssh/**)", s["permissions"]["deny"])
        self.assertNotIn("template-author", json.dumps(s["autoMode"]))
        self.assertTrue(os.path.islink(os.path.join(self.home, ".claude", "CLAUDE.md")))
        role, problem = prepush.role_from_file(os.path.join(self.cfg, "doctor.toml"))
        self.assertEqual((role, problem), ("work", ""))
        self.assertFalse(prepush.role_plan(role, problem).ok)

    def test_a_starter_core_is_written(self):
        core = read(os.path.join(self.cfg, "memory", "core.md"))
        self.assertTrue(core.startswith(migrate.STARTER_MARK))

    def test_nothing_is_written_into_the_repo(self):
        self.assertEqual(snapshot(self.root), self.repo_before)

    def test_a_second_run_changes_nothing(self):
        before = snapshot(self.home)
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 0, out)
        self.assertIn("isn't installed here", out)
        self.assertEqual(snapshot(self.home), before)


class Refusals(MigrateCase):
    def assert_untouched(self):
        self.assertTrue(os.path.isdir(os.path.join(self.home, ".claude", "LIFEOS")))
        self.assertIsNone(self.backup_folder())
        self.assertFalse(any(ji.is_jetos(c) for c in self.commands()))

    def test_a_role_is_required_on_a_new_machine(self):
        code, out = self.run_it(role=None, apply=True)
        self.assertEqual(code, 1)
        self.assertIn("--role work", out)
        self.assert_untouched()

    def test_a_saved_role_wins_over_a_different_one_asked_for(self):
        write(os.path.join(self.cfg, "doctor.toml"), 'role = "laptop"\n')
        code, out = self.run_it(role="work", apply=True)
        self.assertEqual(code, 1)
        self.assertIn("says role laptop, not work", out)
        self.assert_untouched()

    def test_no_protected_number_refuses_unless_unguarded(self):
        os.remove(os.path.join(self.cfg, "protected-numbers"))
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 1)
        self.assertIn("--unguarded", out)
        self.assert_untouched()
        code, out = self.run_it(unguarded=True)
        self.assertEqual(code, 0, out)
        self.assertIn("phone      off", out)

    def test_the_users_map_can_name_a_whole_command(self):
        write(os.path.join(self.cfg, "migrate.json"), json.dumps({"replaced": {
            "AcmeGate.hook.ts": "ported: hooks/release_gate.py",
            "codegraph prompt-hook": "on demand only: the search tool, not a prompt hook"}}))
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 0, out)
        self.assertIn("goes: codegraph prompt-hook: on demand only", out)
        self.assertNotIn("codegraph prompt-hook", self.commands())

    def test_without_the_users_map_their_own_hook_stays(self):
        os.remove(os.path.join(self.cfg, "migrate.json"))
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertIn("stays: AcmeGate.hook.ts: still runs", out)

    def test_a_broken_map_stops_before_any_change(self):
        write(os.path.join(self.cfg, "migrate.json"), json.dumps({"replaced": ["AcmeGate.hook.ts"]}))
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 1)
        self.assertIn("migrate.json must look like", out)
        self.assert_untouched()

    def test_a_malformed_protected_list_refuses(self):
        write(os.path.join(self.cfg, "protected-numbers"), "not-a-hash\n")
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 1)
        self.assertIn("malformed", out)
        self.assert_untouched()

    def test_lifeos_refusing_its_uninstall_stops_before_any_change(self):
        code, out = self.run_it(apply=True, fake=FakeUninstaller(self.home, refuse="LIFEOS/USER is a real directory"))
        self.assertEqual(code, 1)
        self.assertIn("refused: LIFEOS/USER is a real directory", out)
        self.assert_untouched()

    def test_no_uninstaller_and_no_payload_stops(self):
        os.remove(os.path.join(self.home, ".claude", "skills", "LifeOS", "Tools", "Uninstall.ts"))
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 1)
        self.assertIn("neither its uninstaller", out)
        self.assert_untouched()

    def test_a_failed_uninstall_stops_before_the_install(self):
        code, out = self.run_it(apply=True, fake=FakeUninstaller(self.home, fail_apply="EXDEV copy failed"))
        self.assertEqual(code, 1)
        self.assertIn("failed at its move step: EXDEV copy failed", out)
        self.assertFalse(any(ji.is_jetos(c) for c in self.commands()))
        self.assertTrue(os.path.isfile(os.path.join(self.backup_folder(), "lifeos-backup.tar.gz")))

    def test_a_failed_rehearsal_stops_before_the_export_and_uninstall(self):
        with mock.patch.object(migrate, "rehearse_restore", side_effect=migrate.Stop("hash mismatch")):
            code, out = self.run_it(apply=True)
        self.assertEqual(code, 1)
        self.assertIn("hash mismatch", out)
        self.assertTrue(os.path.isdir(os.path.join(self.home, ".claude", "LIFEOS")))
        self.assertFalse(os.path.exists(os.path.join(self.cfg, "memory", "notes")))
        self.assertTrue(all("--apply" not in call for call in self.fake.calls))

    def test_a_note_already_there_with_other_content_is_kept(self):
        mine = os.path.join(self.cfg, "memory", "notes", "Ideas", "idea-one.md")
        write(mine, "# Idea one\nMy own edit.\n")
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 0, out)
        self.assertIn("1 kept as they are", out)
        self.assertEqual(read(mine), "# Idea one\nMy own edit.\n")

    def test_an_existing_core_is_kept(self):
        write(os.path.join(self.cfg, "memory", "core.md"), "# Mine\n")
        self.run_it(apply=True)
        self.assertEqual(read(os.path.join(self.cfg, "memory", "core.md")), "# Mine\n")


RULES = """# OPERATIONAL_RULES.md — principal rules

## Privacy

- **Never publish the office line.** It was on a page once: (503) 555-0123.
  - **Who it binds:** every agent.

- **Second rule: keep briefs short.** One line.

## Tool & environment preferences

- _(e.g. "always use `bun`, never `npm`")_
- **A shell helper never takes an alias's name** (decided 2026-11-10).
  - **How:** check with `type NAME` first.

## Development process

| Gate | What |
|---|---|
| G0 | Idea |
"""


class OldLifeOS(MigrateCase):
    """A LifeOS too old to ship Tools/Uninstall.ts, like the mini's 7.40.4 (2026-12-07): JetOS moves aside what its
    install payload names, and the uninstaller is never run."""

    def setUp(self):
        super().setUp()
        c = self.c = os.path.join(self.home, ".claude")
        os.remove(os.path.join(c, "skills", "LifeOS", "Tools", "Uninstall.ts"))
        write(os.path.join(c, "LIFEOS", "VERSION"), "7.40.4\n")
        os.remove(os.path.join(c, "LIFEOS", "MEMORY"))
        write(os.path.join(c, "LIFEOS", "MEMORY", "LEARNING", "old.md"), "# Kept inside the software folder\n")
        payload = os.path.join(c, "skills", "LifeOS", "install")
        for rel in ("skills/Research/SKILL.md", "hooks/LifeOSHook.hook.ts", "hooks/lib/paths.ts",
                    "agents/Engineer.md", "commands/c.md", "skills/NotInstalledHere/SKILL.md"):
            write(os.path.join(payload, rel), "shipped\n")
        for rel in ("skills/Research/SKILL.md", "skills/Mine/SKILL.md", "agents/Engineer.md", "agents/Mine.md",
                    "commands/c.md"):
            write(os.path.join(c, rel), "installed\n")

    def test_the_plan_names_the_move_and_changes_nothing(self):
        before = snapshot(self.home)
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertIn("LifeOS 7.40.4 has no uninstaller of its own", out)
        self.assertIn("LIFEOS, 2 from skills/, 2 from hooks/, 1 from agents/, 1 from commands/.", out)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.fake.calls, [])

    def test_apply_moves_only_what_the_payload_names(self):
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.calls, [])
        trash = os.path.join(self.backup_folder(), "lifeos-trash", "config-root")
        for rel in ("LIFEOS", "skills/LifeOS", "skills/Research", "hooks/LifeOSHook.hook.ts", "hooks/lib",
                    "agents/Engineer.md", "commands/c.md"):
            self.assertFalse(os.path.lexists(os.path.join(self.c, rel)), rel)
            self.assertTrue(os.path.lexists(os.path.join(trash, rel)), rel)
        for rel in ("skills/Mine/SKILL.md", "agents/Mine.md", "hooks/WorkGuard.hook.ts", "hooks/Broken.hook.ts"):
            self.assertTrue(os.path.isfile(os.path.join(self.c, rel)), rel)
        commands = self.commands()
        self.assertFalse(any("LifeOSHook" in c or "Broken" in c for c in commands if c))
        self.assertIn("$HOME/.claude/hooks/WorkGuard.hook.ts", commands)
        self.assertTrue(any(ji.is_jetos(c) for c in commands))
        self.assertFalse(ji.lifeos_installed(self.home))

    def test_memory_inside_the_software_folder_is_backed_up_and_rehearsed(self):
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 0, out)
        manifest = load_json(os.path.join(self.backup_folder(), "backup-manifest.json"))
        self.assertIn("lifeos/MEMORY/LEARNING/old.md", manifest)

    def test_a_pulse_web_hook_is_removed_at_apply(self):
        s = self.settings()
        s["hooks"]["Stop"] = [{"hooks": [{"type": "http", "url": "http://localhost:31337/hooks/stop"}]}]
        dump_json(self.settings_path, s)
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 0, out)
        urls = [h.get("url") for gs in self.settings().get("hooks", {}).values() for g in gs for h in g["hooks"]]
        self.assertNotIn("http://localhost:31337/hooks/stop", urls)

    def test_a_path_on_another_disk_stops_before_anything_moves(self):
        real, lifeos = os.lstat, os.path.join(self.c, "LIFEOS")

        def lstat(path, *a, **k):
            r = real(path, *a, **k)
            if os.fspath(path) == lifeos:
                return os.stat_result(tuple(r)[:2] + (r.st_dev + 1,) + tuple(r)[3:10])
            return r
        with mock.patch("migrate.os.lstat", side_effect=lstat):
            code, out = self.run_it(apply=True)
        self.assertEqual(code, 1)
        self.assertIn("on another disk", out)
        self.assertTrue(os.path.isfile(os.path.join(self.c, "skills", "Research", "SKILL.md")))
        self.assertTrue(os.path.isdir(lifeos))
        self.assertTrue(os.path.isfile(os.path.join(self.backup_folder(), "lifeos-backup.tar.gz")))


class NoExport(MigrateCase):
    def test_no_export_leaves_the_notes_folder_alone(self):
        code, out = self.run_it(export=False)
        self.assertEqual(code, 0, out)
        self.assertIn("skipped (--no-export)", out)
        code, out = self.run_it(apply=True, export=False)
        self.assertEqual(code, 0, out)
        notes = os.path.join(self.cfg, "memory", "notes")
        self.assertEqual([f for _, _, fs in os.walk(notes) for f in fs], [])
        self.assertFalse(os.path.exists(os.path.join(self.backup_folder(), "export-manifest.json")))

    def test_the_command_line_flag_reaches_the_run(self):
        seen = []
        with mock.patch.object(migrate, "migrate", side_effect=lambda ctx, role: seen.append((ctx.export, role)) or 0):
            migrate.main(["--no-export", "--role", "server"], self.home, self.root)
            migrate.main(["--role", "server"], self.home, self.root)
        self.assertEqual(seen, [(False, "server"), (True, "server")])


class Leftovers(MigrateCase):
    """What LifeOS's uninstall leaves running (found on the first real run, 2026-12-07)."""

    def agent(self, name):
        write(os.path.join(self.home, "Library", "LaunchAgents", name), "<plist/>\n")

    def test_an_agent_the_plan_doesnt_know_is_named_in_the_plan_then_stopped_and_parked(self):
        self.agent("com.lifeos.workflows-extra.plist")
        self.agent("com.lifeos.pulse.plist")  # the uninstaller's own plan stops this one
        self.agent("com.pai.pulse.plist")  # LifeOS's earlier name
        self.agent("com.example.mine.plist")
        _, out = self.run_it()
        self.assertIn("2 LifeOS launch agent(s) its uninstaller doesn't know", out)
        self.assertIn("com.pai.pulse", out)
        self.assertIn("com.lifeos.workflows-extra", out)
        self.assertEqual(self.launchctl_calls, [])  # the plan touches nothing
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 0, out)
        labels = [c[-1].rsplit("/", 1)[-1] for c in self.launchctl_calls]
        self.assertIn("com.lifeos.workflows-extra", labels)
        self.assertIn("com.pai.pulse", labels)
        self.assertNotIn("com.example.mine", labels)
        parked = os.path.join(self.backup_folder(), "leftovers")
        self.assertTrue(os.path.isfile(os.path.join(parked, "com.lifeos.workflows-extra.plist")))
        self.assertTrue(os.path.isfile(os.path.join(self.home, "Library", "LaunchAgents", "com.example.mine.plist")))

    def test_jetos_own_agents_are_never_taken_for_lifeos(self):
        self.agent("com.jetos.lmstudio-server.plist")
        self.agent("com.jetos.capture-pull.plist")
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("LifeOS launch agent", out)
        self.assertFalse([line for line in out.splitlines() if "stopped com.jetos." in line])
        self.assertFalse([c for c in self.launchctl_calls if "com.jetos." in c[-1]])
        for name in ("com.jetos.lmstudio-server.plist", "com.jetos.capture-pull.plist"):
            self.assertTrue(os.path.isfile(os.path.join(self.home, "Library", "LaunchAgents", name)))

    def test_a_recreated_lifeos_folder_is_parked_and_the_install_still_runs(self):
        code, out = self.run_it(apply=True, fake=FakeUninstaller(self.home, recreate=True))
        self.assertEqual(code, 0, out)
        self.assertIn("moved a recreated ~/.claude/LIFEOS", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "LIFEOS")))
        self.assertTrue(os.path.isdir(os.path.join(self.backup_folder(), "leftovers", "LIFEOS-recreated")))
        self.assertTrue(any(ji.is_jetos(c) for c in self.commands()))


class OperationalRules(MigrateCase):
    """Each rule in USER/CONFIG/OPERATIONAL_RULES.md becomes its own memory note (ISC-34, D9)."""

    def test_one_note_per_rule_with_its_lines_and_a_section_note_for_the_rest(self):
        notes = dict(migrate.rule_notes(RULES))
        self.assertEqual(sorted(notes), ["rules/a-shell-helper-never-takes-an-alias-s-name.md",
                                         "rules/never-publish-the-office-line.md",
                                         "rules/operational-rules-development-process.md",
                                         "rules/second-rule-keep-briefs-short.md"])
        first = notes["rules/never-publish-the-office-line.md"]
        self.assertIn('title: "Never publish the office line"', first)
        self.assertIn("Who it binds", first)
        self.assertIn("§ Privacy", first)
        self.assertNotIn("Second rule", first)
        self.assertIn("| G0 | Idea |", notes["rules/operational-rules-development-process.md"])
        self.assertFalse(any("e.g." in n for n in notes.values()))

    def test_titles_that_collide_get_their_own_files(self):
        twice = "## A\n\n- **Same** one\n- **Same** two\n"
        self.assertEqual(sorted(dict(migrate.rule_notes(twice))), ["rules/same-2.md", "rules/same.md"])

    def test_the_rules_are_exported_through_the_phone_guard(self):
        write(os.path.join(self.user, "CONFIG", "OPERATIONAL_RULES.md"), RULES)
        code, out = self.run_it(apply=True)
        self.assertEqual(code, 0, out)
        self.assertIn("8 memory notes and contacts", out)  # 4 from before, plus 4 rule notes
        note = read(os.path.join(self.cfg, "memory", "notes", "rules", "never-publish-the-office-line.md"))
        self.assertIn(phone_guard.REDACTED, note)
        self.assertNotIn("555-0123", note)
        self.assertNotIn("555-0123", out)
        rows = load_json(os.path.join(self.backup_folder(), "export-manifest.json"))
        self.assertTrue(all("_load" not in r for r in rows))
        self.assertEqual(len(rows), 8)


class Rehearsal(MigrateCase):
    def test_a_backup_that_does_not_match_its_manifest_fails_the_rehearsal(self):
        folder = os.path.join(self.home, "b")
        os.mkdir(folder, 0o700)
        ctx = migrate.Context(home=self.home, root=self.root, out=io.StringIO())
        manifest = migrate.make_backup(ctx, folder, os.path.join(self.home, ".config", "LIFEOS"))
        self.assertGreater(migrate.rehearse_restore(folder, manifest), 5)
        name = "data-home/USER/CONTACTS.md"
        bad = {**manifest, name: {**manifest[name], "sha256": "0" * 64}}
        with self.assertRaises(migrate.Stop):
            migrate.rehearse_restore(folder, bad)
        missing = {k: v for k, v in manifest.items() if k != name}
        with self.assertRaises(migrate.Stop):
            migrate.rehearse_restore(folder, missing)


class HookVerdicts(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        write(os.path.join(self.home, ".claude", "hooks", "Fine.hook.ts"), "console.log(1);\n")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def test_script_paths_in_every_form(self):
        h = self.home
        self.assertEqual(migrate.script_paths("$HOME/.claude/hooks/A.hook.ts", h), [h + "/.claude/hooks/A.hook.ts"])
        self.assertEqual(migrate.script_paths('bun "${HOME}/x/B.ts" --flag', h), [h + "/x/B.ts"])
        self.assertEqual(migrate.script_paths("~/.claude/hooks/csc/C.hook.ts", h), [h + "/.claude/hooks/csc/C.hook.ts"])
        self.assertEqual(migrate.script_paths("codegraph prompt-hook", h), [])

    def test_verdicts(self):
        gone = lambda p: not os.path.exists(p)  # noqa: E731
        self.assertEqual(migrate.hook_verdict("$HOME/.claude/hooks/Fine.hook.ts", self.home, gone)[0], "keep")
        self.assertEqual(migrate.hook_verdict("$HOME/.claude/hooks/Gone.hook.ts", self.home, gone)[0], "remove")
        self.assertEqual(migrate.hook_verdict("$HOME/.claude/hooks/KVSync.hook.ts", self.home, gone)[0], "remove")
        for url in ("http://localhost:31337/hooks/x", "http://127.0.0.1:31337", "http://[::1]:31337/notify?x=1"):
            self.assertEqual(migrate.hook_verdict(url, self.home, gone), (
                "remove", "posts to LifeOS's Pulse on port 31337, which goes with LifeOS"), url)
        for url in ("http://localhost:3133/hooks/x", "http://localhost:313370/x", "https://pulse.example.com:31337/x"):
            self.assertEqual(migrate.hook_verdict(url, self.home, gone)[0], "keep", url)


if __name__ == "__main__":
    unittest.main()
