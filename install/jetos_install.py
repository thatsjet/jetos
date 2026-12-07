"""`jetos install`: wire JetOS into Claude Code on this machine (ISA ISC-7). Python standard library only.

    bin/jetos install [--role laptop|server|work] [--dry-run]          user scope: ~/.claude/settings.json and CLAUDE.md
    bin/jetos install --project DIR [--only statusline,hooks] [--dry-run]   one project's settings.local.json
    bin/jetos uninstall [--project DIR] [--dry-run]                    take JetOS's entries out again

What it manages, and nothing else:
  * Claude Code settings: the JetOS hooks in MANIFEST, the statusline, and pstack (the vendored copy in
    vendor/open-pstack as a local plugin folder, pinned by vendor/open-pstack.lock.json). Other keys and
    other hooks in the file are kept exactly as they are. Every JetOS hook command ends with the marker
    `# jetos`, and the pstack entry is recognized by its path into this repo; that is how install,
    uninstall and a re-run find JetOS's own entries.
  * ~/.claude/CLAUDE.md, user scope only ("claude-md"): a symlink to this repo's claude/CLAUDE.md. Whatever was
    there before, a file or someone else's link, is moved aside to CLAUDE.md.jetos-backup-<time>, never deleted.
    Uninstall removes the link only when it is JetOS's own.
  * Permission rules, user scope only ("permissions", ISC-33): install/permissions/jetos.json's allow, deny and
    ask rules and its generic autoMode go into the settings, plus the user's own rules from
    ~/.config/jetos/permissions/rules.json and autoMode lines from ~/.config/jetos/automode.json (D13). The
    LifeOS-only rules in drops.json are taken out, any other rule already there is kept, and no rule that sends mail
    through a Gmail connector is left in allow (Ram is drafts-only). Uninstall leaves permission rules alone: taking deny rules out would only make the machine less
    safe.
  * This clone's git hooks path, so `jetos check` runs before every push (and a work machine never pushes).
  * --role, saved to ~/.config/jetos/doctor.toml when that file doesn't exist yet. An existing file is the user's.
  * The user's own settings, user scope only ("settings"): ~/.config/jetos/settings.json is a JSON merge patch
    (RFC 7386) applied last, so their model, effort, theme, timeouts, spinner verbs and the rest win. null removes
    a key. A file that isn't a JSON object is refused.
  * ~/.local/bin/jetos, user scope only ("launcher"): a link to bin/jetos, so skills and agents can run `jetos`
    from any repo. Something else already there is left alone.
  * LM Studio's server at login, user scope only ("lmstudio"): when LM Studio's CLI is at ~/.lmstudio/bin/lms and
    its app is installed (the CLI alone is often left behind), the LaunchAgent ~/Library/LaunchAgents/com.jetos.lmstudio-server.plist runs `lms server start` once at login on
    the loopback port memory/jetos_embed.py calls, so memory recall's meaning survives a reboot. It is loaded
    with launchctl bootstrap; a changed one is reloaded. A file there that isn't this agent is left alone.
    Uninstall boots it out and removes it, which leaves a running server running. No LM Studio: nothing, and a
    JetOS agent left from when it was installed is removed.
It checks, without changing, what it can't or shouldn't create: the phone guard's protected numbers, the
memory core, gitleaks, and the inbox pull job.

Running it twice changes nothing the second time. A settings file is backed up before it is changed, and a
file that isn't valid JSON is never overwritten. The user scope refuses while LifeOS is installed: replacing it
is `bin/jetos migrate` (install/migrate.py, ISC-40), not a side effect. --dry-run shows the plan in every case.
"""
from __future__ import annotations

import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "memory"))
import jetos_embed  # noqa: E402  (the loopback address memory recall calls, which the LM Studio agent serves)

MARKER = "# jetos"
LMSTUDIO_LABEL = "com.jetos.lmstudio-server"
SYSTEM_APPLICATIONS = "/Applications"
LMSTUDIO_APP = "LM Studio.app"

# event -> [(matcher or None, hook file, timeout seconds)], in the order Claude Code should run them.
MANIFEST = {
    "PreToolUse": [
        ("*", "phone_guard.py", 10),
        ("Bash|Write|Edit|MultiEdit|Read", "security_pipeline.py", 10),
        ("Bash|mcp__.*", "release_gate.py", 10),
        ("Bash", "stale_pr_push_guard.py", 30),
        ("Edit|Write|MultiEdit", "vuln_pattern.py", 10),
    ],
    "UserPromptSubmit": [
        (None, "prompt_guard.py", 10),
        (None, "format_reminder.py", 5),
        (None, "isa_reminder.py", 5),
        (None, "memory_recall.py", 5),
        (None, "compass_log.py", 5),
    ],
    "PostToolUse": [
        ("*", "content_scanner.py", 10),
        ("Edit|Write|MultiEdit", "post_tool_sast.py", 60),
    ],
    "SessionStart": [(None, "memory_core.py", 5), ("startup", "ram_greeting.py", 5)],
    # verification_gate.py and isa_sync.py read the turn from the transcript (all of it when the turn is long).
    "Stop": [(None, "reply_format.py", 5), (None, "voice_reply.py", 5), (None, "verification_gate.py", 15),
             (None, "isa_sync.py", 10)],
}
COMPONENTS = ("hooks", "statusline", "pstack", "skills", "claude-md", "permissions", "launcher", "settings",
              "lmstudio")
# laptop: a personal machine. server: always on (doctor checks it never sleeps). work: an employer's machine, where
# this clone refuses every push so nothing from that machine can reach the repo (ISC-40).
ROLES = ("laptop", "server", "work")
# A project keeps its own CLAUDE.md, and permission rules, the launcher and LM Studio are machine-wide: user scope only.
USER_ONLY = ("claude-md", "permissions", "launcher", "settings", "lmstudio")
CLAUDE_MD = ("claude", "CLAUDE.md")
PSTACK_MARKET, PSTACK_PLUGIN = "open-pstack", "pstack@open-pstack"
# component -> (marketplace name, plugin id, folder under the repo root). Both are local plugin folders, so
# Claude Code loads exactly what is on disk and never updates them on its own.
LOCAL_PLUGINS = {
    "pstack": (PSTACK_MARKET, PSTACK_PLUGIN, ("vendor", "open-pstack")),   # pinned upstream (ISC-26)
    "skills": ("jetos", "jetos@jetos", ()),                                # JetOS's own skills, plugin/ (ISC-5)
}


def pstack_dir(root: str) -> str:
    return os.path.join(root, "vendor", "open-pstack")


def plugin_dir(component: str, root: str) -> str:
    return os.path.join(root, *LOCAL_PLUGINS[component][2])


def is_our_market(entry, root: str, component: str = "pstack") -> bool:
    """A marketplace entry that points at this repo's own local plugin folder for component."""
    source = entry.get("source") if isinstance(entry, dict) else None
    return isinstance(source, dict) and source.get("source") == "directory" and \
        os.path.realpath(str(source.get("path", ""))) == os.path.realpath(plugin_dir(component, root))


def home_form(path: str) -> str:
    """$HOME/... when the path is under the home folder, so settings never hardcode a home path. A path reached
    through a link in the home folder counts too: on the mini, ~/projects links to an external drive, and the
    settings must say $HOME/projects, not the drive's path."""
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        return "$HOME" + path[len(home):]
    try:
        entries = sorted(os.listdir(home))
    except OSError:
        return path
    for name in entries:
        link = os.path.join(home, name)
        if os.path.islink(link):
            target = os.path.realpath(link)
            if path == target or path.startswith(target + os.sep):
                return f"$HOME/{name}" + path[len(target):]
    return path


def hook_command(root: str, name: str) -> str:
    return f'python3 "{home_form(os.path.join(root, "hooks", name))}" {MARKER}'


def statusline_entry(root: str) -> dict:
    return {"type": "command", "command": f'"{home_form(os.path.join(root, "bin", "jetos"))}" statusline {MARKER}',
            "refreshInterval": 2}


def is_jetos(command) -> bool:
    return isinstance(command, str) and command.rstrip().endswith(MARKER)


def strip_jetos(settings: dict, root: str = ROOT) -> dict:
    """A copy without JetOS's hooks, statusline and local plugins (pstack, JetOS's skills). Everything else stays."""
    out = json.loads(json.dumps(settings))
    for component, (market, plugin, _) in LOCAL_PLUGINS.items():
        markets = out.get("extraKnownMarketplaces")
        if isinstance(markets, dict) and is_our_market(markets.get(market), root, component):
            del markets[market]
            if not markets:
                del out["extraKnownMarketplaces"]
            plugins = out.get("enabledPlugins")
            if isinstance(plugins, dict) and plugin in plugins:
                del plugins[plugin]
                if not plugins:
                    del out["enabledPlugins"]
    hooks = out.get("hooks")
    if isinstance(hooks, dict):
        for event in list(hooks):
            groups = []
            for group in hooks[event] if isinstance(hooks[event], list) else []:
                kept = [h for h in group.get("hooks", []) if not is_jetos(h.get("command"))]
                if kept:
                    groups.append({**group, "hooks": kept})
            if groups:
                hooks[event] = groups
            else:
                del hooks[event]
        if not hooks:
            del out["hooks"]
    if isinstance(out.get("statusLine"), dict) and is_jetos(out["statusLine"].get("command")):
        del out["statusLine"]
    return out


def with_jetos(settings: dict, root: str, components, config: str | None = None) -> dict:
    out = strip_jetos(settings, root)
    for component, (market, plugin, _) in LOCAL_PLUGINS.items():
        if component in components:
            # Claude Code needs an absolute path for a local plugin folder; it never updates one on its own.
            out.setdefault("extraKnownMarketplaces", {})[market] = {
                "source": {"source": "directory", "path": plugin_dir(component, root)}}
            out.setdefault("enabledPlugins", {})[plugin] = True
    if "hooks" in components:
        hooks = out.setdefault("hooks", {})
        for event, entries in MANIFEST.items():
            for matcher, name, timeout in entries:
                group = {"hooks": [{"type": "command", "command": hook_command(root, name), "timeout": timeout}]}
                if matcher is not None:
                    group = {"matcher": matcher, **group}
                hooks.setdefault(event, []).append(group)
    if "statusline" in components:
        out["statusLine"] = statusline_entry(root)
    if "permissions" in components:
        out = with_permissions(out, root, config)
    if "settings" in components and config:
        out = merge_patch(out, user_settings(config))  # the user's own knobs win (D10)
    return out


def config_dir(home: str) -> str:
    return os.environ.get("JETOS_CONFIG_DIR") or os.path.join(home, ".config", "jetos")


def tilde_form(path: str) -> str:
    """~/... for a path under the home folder (autoMode prose is read by a model, so it uses the short form)."""
    form = home_form(path)
    return "~" + form[len("$HOME"):] if form.startswith("$HOME") else path


def auto_mode(generic: dict, root: str, personal_path: str | None) -> dict:
    """jetos.json's generic autoMode with {jetos_repo} filled in, then this user's own lines from
    ~/.config/jetos/automode.json added to each section (D13): their project folders, repo owners and trusted
    destinations never live in the repo. A missing or unreadable personal file adds nothing, which leaves no outside
    destination trusted for writes."""
    out = {}
    personal = {}
    if personal_path and os.path.isfile(personal_path):
        try:
            with open(personal_path, encoding="utf-8") as f:
                data = json.load(f)
            personal = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            personal = {}
    repo = tilde_form(root)
    for section in dict.fromkeys(list(generic) + list(personal)):
        lines = [str(l).replace("{jetos_repo}", repo) for l in generic.get(section, []) if isinstance(l, str)]
        extra = personal.get(section, [])
        for line in extra if isinstance(extra, list) else []:
            if isinstance(line, str) and line not in lines:
                lines.append(line)
        out[section] = lines
    return out


def with_permissions(settings: dict, root: str, config: str | None = None) -> dict:
    """settings with JetOS's carried permission rules (ISC-33). In each bucket: the rules already there, less the
    LifeOS-only rules drops.json takes out and less JetOS's own, then JetOS's rules in their file order and the
    user's own from config/permissions/rules.json, so a second run changes nothing. defaultMode comes from
    jetos.json, and autoMode from jetos.json plus the user's config/automode.json (auto_mode). No rule that sends
    mail through a Gmail connector is ever left in allow. Raises ValueError for a broken rules.json."""
    import permissions as perms  # install/permissions.py, beside this file
    jetos = perms.load(root, "jetos.json")
    drops = perms.load(root, "drops.json")
    mine = perms.user_rules(os.path.join(perms.user_folder(config), "rules.json") if config else None)
    out = json.loads(json.dumps(settings))
    block = out.get("permissions") if isinstance(out.get("permissions"), dict) else {}
    for bucket in perms.BUCKETS:
        ours = list(jetos.get(bucket, []))
        ours += [r for r in mine.get(bucket, []) if r not in ours]
        if bucket == "allow":
            ours = [r for r in ours if not perms.is_mail_send(r)]
        dropped = {d["rule"] for d in drops if d.get("bucket") == bucket}
        theirs = [r for r in block.get(bucket, []) if isinstance(r, str) and r not in dropped and r not in ours
                  and not (bucket == "allow" and perms.is_mail_send(r))]
        block[bucket] = theirs + ours
    if jetos.get("defaultMode"):
        block["defaultMode"] = jetos["defaultMode"]
    out["permissions"] = block
    if jetos.get("autoMode"):
        out["autoMode"] = auto_mode(jetos["autoMode"], root, os.path.join(config, "automode.json") if config else None)
    return out


def merge_patch(target, patch):
    """RFC 7386 JSON merge patch: an object merges key by key, null removes a key, anything else replaces."""
    if not isinstance(patch, dict):
        return json.loads(json.dumps(patch))
    out = json.loads(json.dumps(target)) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = merge_patch(out.get(key), value)
    return out


def user_settings(config: str | None) -> dict:
    """The user's own settings from config/settings.json, a JSON merge patch; {} when there's none. Raises
    ValueError for a file that isn't a JSON object, so a typo can't silently drop a setting."""
    path = os.path.join(config, "settings.json") if config else None
    if not path or not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must be a JSON object")
    return data


def permission_changes(current: dict, desired: dict) -> str:
    """'+N rules, -M rules, autoMode replaced' between two settings, or '' when the rules are the same."""
    def rules(s):
        block = s.get("permissions") if isinstance(s.get("permissions"), dict) else {}
        return {(b, r) for b in ("allow", "deny", "ask") for r in block.get(b, []) if isinstance(r, str)}
    added, removed = rules(desired) - rules(current), rules(current) - rules(desired)
    parts = [f"+{len(added)} rules"] if added else []
    parts += [f"-{len(removed)} rules"] if removed else []
    if desired.get("autoMode") != current.get("autoMode"):
        parts.append("autoMode replaced")
    return ", ".join(parts)


def read_settings(path: str) -> dict:
    """The settings in path, {} when there's no file. Raises ValueError for a file that isn't a JSON object."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def write_settings(path: str, data: dict, now: float) -> str | None:
    """Write data when it differs. Returns the backup path, or None when nothing changed."""
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    old = None
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = f.read()
        if old == text:
            return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    backup = ""
    if old is not None:
        backup = f"{path}.jetos-backup-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}"
        shutil.copy2(path, backup)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".tmp", path)
    return backup


def claude_md_source(root: str) -> str:
    return os.path.join(root, *CLAUDE_MD)


def claude_md_target(home: str) -> str:
    return os.path.join(home, ".claude", "CLAUDE.md")


def is_our_link(target: str, root: str) -> bool:
    """target is a symlink that resolves to this repo's claude/CLAUDE.md, whatever path form the link uses."""
    return os.path.islink(target) and os.path.realpath(target) == os.path.realpath(claude_md_source(root))


def link_text(root: str, home: str) -> str:
    """What the link points at: the repo path through the home folder when there is one (on the mini, ~/projects
    is a link to an external drive), so the link names ~/projects/jetos rather than the drive's mount point."""
    source = claude_md_source(root)
    form = home_form(source)
    return home + form[len("$HOME"):] if form.startswith("$HOME") else source


def free_backup_path(path: str, now: float) -> str:
    """path.jetos-backup-<time>, with -1, -2... added if that name is taken, so a backup never replaces another."""
    base = f"{path}.jetos-backup-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}"
    candidate, n = base, 1
    while os.path.lexists(candidate):
        candidate, n = f"{base}-{n}", n + 1
    return candidate


def install_claude_md(home: str, root: str, now: float, dry: bool, out) -> int:
    """Make ~/.claude/CLAUDE.md JetOS's link. 0 when done or already so, 1 when refused."""
    target, source = claude_md_target(home), claude_md_source(root)
    shown = home_form(target)
    if not os.path.isfile(source):
        print(f"  refused    {shown}: {home_form(source)} is missing. Restore it: git checkout -- claude/CLAUDE.md",
              file=out)
        return 1
    if is_our_link(target, root):
        print(f"  unchanged  {shown} (JetOS's link)", file=out)
        return 0
    if os.path.isdir(target) and not os.path.islink(target):
        print(f"  refused    {shown} is a folder. Move it away yourself; JetOS won't.", file=out)
        return 1
    backup = free_backup_path(target, now) if os.path.lexists(target) else None
    aside = f", moving the existing one aside to {home_form(backup)}" if backup else ""
    if dry:
        print(f"  would link {shown} -> {home_form(source)}{aside}", file=out)
        return 0
    os.makedirs(os.path.dirname(target), exist_ok=True)
    staged = f"{target}.jetos-new-{os.getpid()}"
    if os.path.lexists(staged):
        os.unlink(staged)  # our own leftover from a run that died between these two steps
    os.symlink(link_text(root, home), staged)  # fails here, before anything of the user's has moved
    try:
        if backup:
            os.rename(target, backup)
        os.replace(staged, target)
    except OSError:
        if backup and os.path.lexists(backup) and not os.path.lexists(target):
            os.rename(backup, target)
        if os.path.lexists(staged):
            os.unlink(staged)
        raise
    print(f"  linked     {shown} -> {home_form(source)}", file=out)
    if backup:
        print(f"  backup     {home_form(backup)}", file=out)
    return 0


def uninstall_claude_md(home: str, root: str, dry: bool, out) -> None:
    """Remove ~/.claude/CLAUDE.md only when it is JetOS's link; anything else there is left alone."""
    target = claude_md_target(home)
    shown = home_form(target)
    if not is_our_link(target, root):
        if os.path.lexists(target):
            print(f"  unchanged  {shown} isn't JetOS's link, so it stays", file=out)
        return
    if not dry:
        os.unlink(target)
    print(f"  {'would remove' if dry else 'removed   '} {shown} (JetOS's link)", file=out)
    folder = os.path.dirname(target)
    backups = sorted(n for n in os.listdir(folder) if n.startswith("CLAUDE.md.jetos-backup-"))
    if backups:
        print(f"  note       the file it replaced is {home_form(os.path.join(folder, backups[-1]))}; "
              "move it back if you want it", file=out)


def launcher_target(home: str) -> str:
    return os.path.join(home, ".local", "bin", "jetos")


def is_our_launcher(target: str, root: str) -> bool:
    return os.path.islink(target) and os.path.realpath(target) == os.path.realpath(os.path.join(root, "bin", "jetos"))


def install_launcher(home: str, root: str, dry: bool, out) -> int:
    """~/.local/bin/jetos, a link to this repo's bin/jetos, so skills and agents can run `jetos` from any repo.
    Something else already there is the user's: reported, never replaced."""
    target = launcher_target(home)
    shown = home_form(target)
    if is_our_launcher(target, root):
        print(f"  unchanged  {shown} (JetOS's launcher)", file=out)
        return 0
    if os.path.lexists(target):
        print(f"  skipped    {shown} is something else, so JetOS leaves it. Move it away to get the launcher.",
              file=out)
        return 0
    if dry:
        print(f"  would link {shown} -> {home_form(os.path.join(root, 'bin', 'jetos'))}", file=out)
        return 0
    os.makedirs(os.path.dirname(target), exist_ok=True)
    source = os.path.join(root, "bin", "jetos")
    form = home_form(source)
    os.symlink(home + form[len("$HOME"):] if form.startswith("$HOME") else source, target)
    print(f"  linked     {shown} -> {home_form(source)}", file=out)
    return 0


def uninstall_launcher(home: str, root: str, dry: bool, out) -> None:
    target = launcher_target(home)
    if is_our_launcher(target, root):
        if not dry:
            os.unlink(target)
        print(f"  {'would remove' if dry else 'removed   '} {home_form(target)} (JetOS's launcher)", file=out)


def default_launchctl(argv) -> int:
    """`launchctl ...`'s exit code; 1 when it can't run. Tests pass a stand-in instead."""
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=30).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def lmstudio_app_paths(home: str) -> list[str]:
    """Where LM Studio's app can be: the system Applications folder, or the user's own."""
    return [os.path.join(SYSTEM_APPLICATIONS, LMSTUDIO_APP), os.path.join(home, "Applications", LMSTUDIO_APP)]


def lms_path(home: str) -> str | None:
    """LM Studio's CLI, where LM Studio installs it for this user, or None when LM Studio isn't installed. The CLI
    alone doesn't count: removing the app leaves it behind, and without the app `lms server start` only crashes."""
    path = os.path.join(home, ".lmstudio", "bin", "lms")
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        return None
    return path if any(os.path.isdir(app) for app in lmstudio_app_paths(home)) else None


def lmstudio_agent_path(home: str) -> str:
    return os.path.join(home, "Library", "LaunchAgents", f"{LMSTUDIO_LABEL}.plist")


def state_dir(home: str) -> str:
    """JetOS's state folder, by hooks/jetos_hook.py's rule, for this home."""
    return os.environ.get("JETOS_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.join(home, ".local", "state"), "jetos")


def lmstudio_agent(home: str, lms: str) -> bytes:
    """The LaunchAgent: `lms server start` once at login, on the address memory recall calls. No KeepAlive: the
    command starts LM Studio's server and exits."""
    log = os.path.join(state_dir(home), "lmstudio-server.log")
    return plistlib.dumps({
        "Label": LMSTUDIO_LABEL,
        "ProgramArguments": [lms, "server", "start", "--port", str(jetos_embed.PORT), "--bind", jetos_embed.HOST],
        "RunAtLoad": True, "StandardOutPath": log, "StandardErrorPath": log})


def is_our_agent(data: bytes) -> bool:
    try:
        return plistlib.loads(data).get("Label") == LMSTUDIO_LABEL
    except Exception:  # plistlib raises several types for a file that isn't a plist dict
        return False


def read_bytes(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def install_lmstudio(home: str, dry: bool, out, launchctl) -> int:
    """Write and load the LM Studio LaunchAgent when LM Studio is installed. 0 when done, unchanged or not
    applicable; 1 when launchd refused it."""
    target = lmstudio_agent_path(home)
    shown = home_form(target)
    lms = lms_path(home)
    if lms is None:
        uninstall_lmstudio(home, dry, out, launchctl)  # a JetOS agent left from when it was installed goes
        print(f"  skipped    {shown}: LM Studio isn't installed (its app and ~/.lmstudio/bin/lms), so memory "
              "recall uses keywords only", file=out)
        return 0
    have, want = read_bytes(target), lmstudio_agent(home, lms)
    if have is not None and not is_our_agent(have):
        print(f"  skipped    {shown} is something else, so JetOS leaves it. Move it away to start LM Studio's "
              "server at login.", file=out)
        return 0
    service = f"gui/{os.getuid()}/{LMSTUDIO_LABEL}"
    loaded = launchctl(["launchctl", "print", service]) == 0
    what = f"lms server start --port {jetos_embed.PORT} --bind {jetos_embed.HOST} at login"
    if have == want and loaded:
        print(f"  unchanged  {shown} ({what})", file=out)
        return 0
    if dry:
        verb = "would write" if have is None else "would update" if have != want else "would load "
        print(f"  {verb} {shown} ({what})", file=out)
        return 0
    if have != want:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        os.makedirs(state_dir(home), mode=0o700, exist_ok=True)  # launchd opens the log there, it can't make it
        with open(target + ".tmp", "wb") as f:
            f.write(want)
        os.replace(target + ".tmp", target)
        if loaded:
            launchctl(["launchctl", "bootout", service])
    if launchctl(["launchctl", "bootstrap", f"gui/{os.getuid()}", target]) != 0:
        print(f"  failed     launchctl bootstrap gui/{os.getuid()} {shown} was refused. Try it by hand to see why.",
              file=out)
        return 1
    print(f"  {'loaded    ' if have == want else 'wrote     '} {shown} ({what})", file=out)
    return 0


def uninstall_lmstudio(home: str, dry: bool, out, launchctl) -> None:
    """Boot out and remove the LM Studio LaunchAgent when it is JetOS's. LM Studio's server keeps running."""
    target = lmstudio_agent_path(home)
    have = read_bytes(target)
    if have is None:
        return
    if not is_our_agent(have):
        print(f"  unchanged  {home_form(target)} isn't JetOS's, so it stays", file=out)
        return
    if not dry:
        launchctl(["launchctl", "bootout", f"gui/{os.getuid()}/{LMSTUDIO_LABEL}"])  # not loaded is fine
        os.unlink(target)
    print(f"  {'would remove' if dry else 'removed   '} {home_form(target)} (LM Studio's server at login)", file=out)


# LifeOS's launch agents, under its current name and its earlier one (PAI): the mini still ran com.pai.pulse,
# failing and restarting about 40,000 times, at its 2026-12-07 switch-over.
LIFEOS_AGENT_PREFIXES = ("com.lifeos.", "com.pai.")


def lifeos_installed(home: str) -> bool:
    return os.path.isdir(os.path.join(home, ".claude", "LIFEOS"))


def saved_role(home: str):
    """(role in this machine's doctor.toml or None when there's no file, problem text or '')."""
    path = os.path.join(config_dir(home), "doctor.toml")
    if not os.path.isfile(path):
        return None, ""
    try:
        import tomllib
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (ImportError, OSError, ValueError) as e:
        return None, f"{home_form(path)} can't be read ({e})"
    role = data.get("role", "laptop")
    return (role, "") if role in ROLES else (None, f"{home_form(path)} has role {role!r}")


def record_role(home: str, role: str, dry: bool, out) -> int:
    """Save --role in this machine's doctor.toml, which `jetos doctor` and the push gate read. A new file is
    created; an existing one is the user's (D10), so a different role there is reported, never rewritten."""
    path = os.path.join(config_dir(home), "doctor.toml")
    current, problem = saved_role(home)
    if problem:
        print(f"  refused    {problem}. Fix it by hand, with role = \"{role}\".", file=out)
        return 1
    if current == role:
        print(f"  unchanged  {home_form(path)} role {role}", file=out)
        return 0
    if current is not None:
        print(f"  refused    {home_form(path)} says role {current}, not {role}. Edit it yourself if this machine "
              f"really is {role}.", file=out)
        return 1
    if dry:
        print(f"  would save {home_form(path)} role {role}", file=out)
        return 0
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f'role = "{role}"  # laptop, server or work; see bin/jetos doctor\n')
    print(f"  saved      {home_form(path)} role {role}", file=out)
    return 0


def git_hooks_path(root: str):
    """(current value, whether this is a git clone)."""
    p = subprocess.run(["git", "-C", root, "config", "--get", "core.hooksPath"], capture_output=True, text=True)
    inside = subprocess.run(["git", "-C", root, "rev-parse", "--is-inside-work-tree"], capture_output=True,
                            text=True).stdout.strip() == "true"
    return p.stdout.strip(), inside


def health(home: str, root: str) -> list[str]:
    """What install can't create but JetOS needs. Each line names the fix."""
    notes = []
    config = config_dir(home)
    numbers = os.path.join(config, "protected-numbers")
    registered = False
    if os.path.isfile(numbers):
        with open(numbers, encoding="utf-8") as f:
            registered = any(line.strip() and not line.startswith("#") for line in f)
    if not registered:
        notes.append("The phone guard has no protected number on this machine. In a regular terminal: "
                     f"python3 {home_form(os.path.join(root, 'hooks', 'phone_guard.py'))} --add")
    if not os.path.isfile(os.path.join(os.environ.get("JETOS_MEMORY_DIR") or os.path.join(config, "memory"),
                                       "core.md")):
        notes.append("No memory core on this machine (~/.config/jetos/memory/core.md). Your dotfiles' data "
                     "folder carries it (D1), or `bin/jetos migrate` writes a starter to edit.")
    if not os.path.isfile(os.path.join(config, "automode.json")):
        notes.append("Auto mode trusts no outside destination for writes on this machine. To trust your own repos "
                     "and project folders, list them in ~/.config/jetos/automode.json (environment and allow).")
    if not shutil.which("gitleaks"):
        notes.append("gitleaks is missing, so `jetos check` can't scan for secrets: brew install gitleaks")
    if sys.version_info < (3, 11):
        notes.append("python3 is older than 3.11, so statusline settings can't be read (tomllib).")
    return notes


def installed_plugins(home: str) -> dict:
    try:
        with open(os.path.join(home, ".claude", "plugins", "installed_plugins.json"), encoding="utf-8") as f:
            return json.load(f).get("plugins") or {}
    except (OSError, ValueError, AttributeError):
        return {}


def known_markets(home: str) -> dict:
    """Claude Code's own marketplace list, ~/.claude/plugins/known_marketplaces.json ({} when absent or unreadable)."""
    try:
        with open(os.path.join(home, ".claude", "plugins", "known_marketplaces.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def plugin_install_command(component: str, root: str, known) -> str:
    """The once-per-machine command that installs a local plugin. `claude plugin install` doesn't read the
    marketplaces settings.json declares, only its own known_marketplaces.json (found at the 2026-12-07 switch-over:
    "Marketplace 'open-pstack' not found"), so a marketplace it doesn't know yet is added first."""
    market, plugin, _ = LOCAL_PLUGINS[component]
    step = f"claude plugin install {plugin}"
    if isinstance(known, dict) and market in known:
        return step
    path = plugin_dir(component, root)
    form = tilde_form(path)
    arg = form if re.fullmatch(r"~?[\w@%+=:,./-]+", form) else shlex.quote(path)
    return f"claude plugin marketplace add {arg} && {step}"


def plugin_notes(home: str, root: str, components) -> list[str]:
    """What the local plugins need that settings alone can't do."""
    notes, done = [], installed_plugins(home)
    for component, (_, plugin, _) in LOCAL_PLUGINS.items():
        if component not in components:
            continue
        if not os.path.isfile(os.path.join(plugin_dir(component, root), ".claude-plugin", "marketplace.json")):
            fix = "bin/jetos pstack vendor <tag>" if component == "pstack" else "restore .claude-plugin/ from git"
            notes.append(f"the {component} plugin folder has no .claude-plugin/marketplace.json: {fix}")
        if plugin not in done:
            notes.append(f"Enabling a plugin doesn't download it. Once per machine: "
                         f"{plugin_install_command(component, root, known_markets(home))}")
    if "pstack" in components and not shutil.which("bun"):
        notes.append("bun is missing, and pstack's poteto-mode skill needs it: brew install oven-sh/bun/bun")
    return notes


def plan_and_apply(argv, home: str, root: str = ROOT, now: float | None = None, out=sys.stdout,
                   launchctl=default_launchctl) -> int:
    now = time.time() if now is None else now
    args = list(argv)
    uninstall = args[:1] == ["uninstall"]
    args = args[1:]
    dry = "--dry-run" in args
    role, project, only, role_given = "laptop", None, None, False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--dry-run":
            pass
        elif a == "--role" and i + 1 < len(args) and args[i + 1] in ROLES:
            role, role_given = args[i + 1], True
            i += 1
        elif a == "--project" and i + 1 < len(args):
            project = os.path.abspath(os.path.expanduser(args[i + 1]))
            i += 1
        elif a == "--only" and i + 1 < len(args):
            only = [c.strip() for c in args[i + 1].split(",") if c.strip()]
            if not only or any(c not in COMPONENTS for c in only):
                print(f"--only takes {', '.join(COMPONENTS)}", file=out)
                return 2
            i += 1
        else:
            print(__doc__.split("\n\n")[1], file=out)
            return 2
        i += 1

    if project:
        if only and any(c in USER_ONLY for c in only):
            print(f"{', '.join(c for c in only if c in USER_ONLY)} is user scope only: a project keeps its own "
                  "CLAUDE.md, and permission rules are machine-wide. Leave out --project.", file=out)
            return 2
        path, scope = os.path.join(project, ".claude", "settings.local.json"), f"project {home_form(project)}"
        components = only or ["statusline"]
    else:
        path, scope = os.path.join(home, ".claude", "settings.json"), f"user ({role})"
        components = only or list(COMPONENTS)
        if lifeos_installed(home) and not dry and not uninstall:
            print("Refused: LifeOS is installed here (~/.claude/LIFEOS). `bin/jetos migrate --role ROLE` replaces "
                  "it: it backs LifeOS up, moves its memory notes into JetOS, removes it with LifeOS's own "
                  "uninstaller, then runs this install. It shows its plan first and changes nothing without "
                  "--apply. To try JetOS on one project instead: --project DIR.", file=out)
            return 1

    try:
        current = read_settings(path)
    except (OSError, ValueError) as e:
        print(f"Refused: {path} isn't valid JSON ({e}). Fix it by hand; JetOS won't overwrite it.", file=out)
        return 1
    try:
        desired = strip_jetos(current, root) if uninstall else \
            with_jetos(current, root, components, None if project else config_dir(home))
    except (OSError, ValueError) as e:
        print(f"Refused: your settings or permission rules in ~/.config/jetos can't be read ({e}). Fix the file; "
              "JetOS won't guess what you meant.", file=out)
        return 1
    verb = "uninstall" if uninstall else "install"
    print(f"jetos {verb} · {scope}{' · dry run' if dry else ''}", file=out)

    changed = desired != current
    if not changed:
        print(f"  unchanged  {home_form(path)}", file=out)
    else:
        before = {h.get("command") for g in sum((v for v in (current.get("hooks") or {}).values()
                                                 if isinstance(v, list)), []) for h in g.get("hooks", [])}
        after = {h.get("command") for g in sum((v for v in (desired.get("hooks") or {}).values()
                                                if isinstance(v, list)), []) for h in g.get("hooks", [])}
        added = sorted(c for c in after - before if is_jetos(c))
        removed = sorted(c for c in before - after if is_jetos(c))
        markets = desired.get("extraKnownMarketplaces") or {}
        plugins_on = {c: is_our_market(markets.get(m), root, c) for c, (m, _, _) in LOCAL_PLUGINS.items()}
        print(f"  {'would change' if dry else 'changed'}  {home_form(path)}: {len(added)} hooks added, "
              f"{len(removed)} removed, statusline "
              f"{'on' if 'statusLine' in desired and is_jetos(desired['statusLine'].get('command')) else 'off'}, "
              + ", ".join(f"{c} {'on' if on else 'off'}" for c, on in plugins_on.items()), file=out)
        perm_note = permission_changes(current, desired)
        if perm_note:
            print(f"  {'would change' if dry else 'changed'}  permissions: {perm_note}", file=out)
        if not dry:
            backup = write_settings(path, desired, now)
            if backup:
                print(f"  backup     {home_form(backup)}", file=out)

    code = 0
    if not project:
        if uninstall:
            uninstall_claude_md(home, root, dry, out)
            uninstall_launcher(home, root, dry, out)
            uninstall_lmstudio(home, dry, out, launchctl)
        elif "claude-md" in components:
            code = install_claude_md(home, root, now, dry, out)
        if not uninstall and "launcher" in components:
            code = max(code, install_launcher(home, root, dry, out))
        if not uninstall and "lmstudio" in components:
            code = max(code, install_lmstudio(home, dry, out, launchctl))
        if not uninstall and role_given:
            code = max(code, record_role(home, role, dry, out))

    if not uninstall:
        value, inside = git_hooks_path(root)
        if inside and value != "githooks":
            if dry:
                print("  would set  git core.hooksPath githooks (checks before every push)", file=out)
            else:
                subprocess.run(["git", "-C", root, "config", "core.hooksPath", "githooks"], check=True)
                print("  changed    git core.hooksPath githooks (checks before every push)", file=out)
        elif inside:
            print("  unchanged  git core.hooksPath githooks", file=out)
        notes = health(home, root) + plugin_notes(home, root, components)
        for note in notes:
            print(f"  note       {note}", file=out)
    return code


def main(argv) -> int:
    return plan_and_apply(argv, os.path.expanduser("~"))
