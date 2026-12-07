"""`jetos migrate`: replace an installed LifeOS with JetOS on this machine (ISA ISC-40, with ISC-19, 21 and 33).

    bin/jetos migrate [--role laptop|server|work]                  the plan; nothing changes
    bin/jetos migrate --role ROLE --apply [--unguarded]            do it
    --no-export                                                    leave this machine's memory in the backup only

Each machine moves only its own LifeOS. Nothing is copied between machines and nothing is written into this repo,
so it runs the same on a personal laptop, a server or an employer's machine. Run it from a regular terminal, not
from inside a Claude Code session, because it changes the hooks such a session runs.

The steps, each checked before the next starts. A failure stops the run there and says what to do:
  1. back up    LifeOS's data home (~/.config/LIFEOS by default, following its USER link), plus
                ~/.claude/settings.json, CLAUDE.md, hooks/, agents/ and commands/, into
                ~/.jetos-backups/<time>/lifeos-backup.tar.gz, with every file's SHA-256 in backup-manifest.json.
                LifeOS's software isn't in it: step 4 moves that into the same folder.
  2. rehearse   unpack the backup into a scratch folder and check every file against the manifest (ISC-21).
  3. export     LifeOS's memory notes (MEMORY/KNOWLEDGE), USER/CONTACTS.md, and each rule in
                USER/CONFIG/OPERATIONAL_RULES.md as its own note (rules/), into ~/.config/jetos/memory/notes.
                Every file goes through the phone guard first: a protected number is replaced and the file is
                named, never the number (ISC-19). A note already there with other content is kept, not replaced.
                --no-export skips this step, for a machine whose notes already come from another (the mini).
                A starter core.md is written when there is none.
  4. uninstall  LifeOS's own uninstaller (skills/LifeOS/Tools/Uninstall.ts --apply). It moves what LifeOS
                installed into ~/.jetos-backups/<time>/lifeos-trash and leaves the data home and deny rules alone.
                Then any com.lifeos.* or com.pai.* launch agent its plan didn't know about is stopped and its plist moved
                into the backup folder, with a ~/.claude/LIFEOS such a job recreated (park_leftovers).
                A LifeOS too old to ship that uninstaller (7.x) is moved aside by JetOS instead: ~/.claude/LIFEOS,
                the skills, hooks, agents and commands its install payload names, and the LifeOS skill (park_plan).
                Its memory, kept inside ~/.claude/LIFEOS in 7.x, is in step 1's backup too.
  5. hooks     LifeOS's uninstaller leaves some hook registrations behind. One is removed when its script is gone,
                imports something the uninstall took away, or is a LifeOS-era hook JetOS ported or retired
                (REPLACED, from the ISA's ISC-15 table, plus the user's own in ~/.config/jetos/migrate.json).
                Every other one is kept and listed.
  6. install    `bin/jetos install --role ROLE`, then `bin/jetos doctor`.
Nothing is ever deleted: the backup folder stays until its owner removes it (keep it at least 30 days). A second
run finds no LifeOS and only runs the install, which then changes nothing. Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "hooks"))
import jetos_install as ji  # noqa: E402
import phone_guard  # noqa: E402

BACKUPS = ".jetos-backups"
KEEP_DAYS = 30
CLAUDE_ITEMS = ("settings.json", "CLAUDE.md", "hooks", "agents", "commands")
STARTER_MARK = "<!-- jetos: starter core. Edit it, then delete this line. -->"
STARTER_CORE = f"""{STARTER_MARK}
# Who I am
- (Your name, what you do, and who you do it for.)

# Hard rules
- (What an assistant must never do here. Name its enforcer when there is one, e.g. "(enforced: hooks/phone_guard.py)",
  or mark it "(judgment)".)

# How I work
- (How you like answers: short or long, what to ask first, what to just do.)
"""
# LifeOS-era hooks that JetOS ported, replaced or retired, by script name (ISA ISC-15 parity table). After LifeOS's
# uninstall, a leftover registration of one of these goes, since JetOS's port, or nothing, takes its place.
# A user's own LifeOS-era hooks, which nobody else has, are named in ~/.config/jetos/migrate.json as
# {"replaced": {"Name.hook.ts": "ported: hooks/x.py" or "retired (why)"}} and added to these (ISA D13). A key may also
# be a whole hook command, for a hook that runs no script file of its own (e.g. "some-tool prompt-hook").
REPLACED = {
    "SecurityPipeline.hook.ts": "replaced: hooks/security_pipeline.py",
    "StalePrPushGuard.hook.ts": "ported: hooks/stale_pr_push_guard.py",
    "PromptGuard.hook.ts": "replaced: hooks/prompt_guard.py",
    "ContentScanner.hook.ts": "replaced: hooks/content_scanner.py",
    "VulnPatternHook.hook.ts": "ported: hooks/vuln_pattern.py",
    "PostToolUseSAST.hook.ts": "ported: hooks/post_tool_sast.py",
    "SecureCodingContext.hook.ts": "retired (ISC-15: 2,000 words a session)",
    "KVSync.hook.ts": "retired (ISC-15: fed Pulse, which isn't carried)",
    "PreCompact.hook.ts": "retired (ISC-15: Claude Code's compaction summary covers it)",
    "RepeatDetection.hook.ts": "retired (ISC-15)",
}


def replaced_hooks(config: str) -> dict:
    """REPLACED plus the user's own entries from config/migrate.json. A file that isn't an object of
    {"replaced": {name: reason}} strings raises Stop: guessing could drop a hook the user still relies on."""
    path = os.path.join(config, "migrate.json")
    if not os.path.isfile(path):
        return dict(REPLACED)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise Stop(f"{short(path)} can't be read ({e}). Fix it, or move it aside, then run this again.")
    own = data.get("replaced") if isinstance(data, dict) else None
    if not isinstance(own, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.strip()
                                            for k, v in own.items()):
        raise Stop(f'{short(path)} must look like {{"replaced": {{"Name.hook.ts": "why it goes"}}}}.')
    return {**REPLACED, **own}
SCRIPT_RE = re.compile(r"""(?:^|[\s"'=])((?:\$\{HOME\}|\$HOME|~|/)[^\s"']*\.(?:ts|js|mjs|py|sh))""")
# LifeOS's Pulse listened here. Its web hooks go with LifeOS: 8.x's uninstaller removes them itself, 7.x has
# no uninstaller (the mini kept 3 at its 2026-12-07 switch-over), and JetOS runs nothing on this port.
PULSE_RE = re.compile(r"^https?://(?:localhost|127\.0\.0\.1|\[::1\]):31337(?:[/?#]|$)")
IMPORT_RE = re.compile(r"""(?:\bfrom\s+|\bimport\s*\(\s*|\bimport\s+|\brequire\s*\(\s*)["'](\.{1,2}/[^"']+)["']""")


class Stop(Exception):
    """A step failed. The message says what happened and what to do; nothing after it runs."""


@dataclass
class Context:
    home: str
    root: str = ROOT
    role: str = ""
    apply: bool = False
    unguarded: bool = False
    export: bool = True
    now: float = field(default_factory=time.time)
    out: object = sys.stdout
    # (argv, cwd) -> (exit code, stdout, stderr). Tests pass a stand-in for LifeOS's uninstaller.
    uninstaller: object = None
    # argv -> exit code, for `launchctl`. Tests pass a stand-in.
    launchctl: object = None
    run_doctor: bool = True

    @property
    def claude(self) -> str:
        return os.path.join(self.home, ".claude")

    @property
    def config(self) -> str:
        return ji.config_dir(self.home)

    def say(self, label: str, text: str) -> None:
        print(f"  {label:<10} {text}", file=self.out)


def short(path: str) -> str:
    return ji.tilde_form(path)


def read_text(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def lifeos_tool(ctx: Context) -> str:
    return os.path.join(ctx.claude, "skills", "LifeOS", "Tools", "Uninstall.ts")


def default_uninstaller(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=900)
    return p.returncode, p.stdout, p.stderr


def run_lifeos_uninstall(ctx: Context, trash: str, apply: bool) -> dict:
    """LifeOS's uninstaller, as JSON: its plan, or with apply its report. Raises Stop when it refuses or fails.
    Only called when lifeos_tool(ctx) exists; an older LifeOS goes through park_plan instead."""
    tool = lifeos_tool(ctx)
    runner = ctx.uninstaller or default_uninstaller
    if runner is default_uninstaller and not shutil.which("bun"):
        raise Stop("bun is missing, and LifeOS's uninstaller runs on it: brew install oven-sh/bun/bun")
    argv = ["bun", tool, "--home", ctx.home, "--trash", trash] + (["--apply"] if apply else [])
    code, stdout, stderr = runner(argv, os.path.dirname(os.path.dirname(tool)))
    try:
        data = json.loads(stdout)
    except ValueError:
        raise Stop(f"LifeOS's uninstaller exited {code} without a JSON answer: {(stderr or stdout).strip()[:300]}")
    if not isinstance(data, dict):
        raise Stop("LifeOS's uninstaller answered with something other than a JSON object.")
    if not data.get("ok"):
        report = data.get("report") or {}
        why = data.get("refused") or report.get("error") or "no reason given"
        step = f" at its {report.get('step')} step" if report.get("step") else ""
        trash_note = f" What it moved so far is in {short(report.get('trash') or trash)}." if apply else ""
        raise Stop(f"LifeOS's uninstaller {'failed' + step if apply else 'refused'}: {why}.{trash_note}")
    return data


# ---------------------------------------------------------------- 4, for a LifeOS too old to ship its uninstaller

PAYLOAD_DIRS = ("skills", "hooks", "agents", "commands")


def lifeos_version(ctx: Context) -> str:
    try:
        return read_text(os.path.join(ctx.claude, "LIFEOS", "VERSION")).strip()[:20] or "(no version)"
    except OSError:
        return "(no version)"


def park_plan(ctx: Context, trash: str) -> dict:
    """A plan in the uninstaller's shape for a LifeOS with no Tools/Uninstall.ts (7.x; the mini ran 7.40.4 at
    the 2026-12-07 switch-over). It moves ~/.claude/LIFEOS, each skill, hook, agent and command that LifeOS's own
    install payload (skills/LifeOS/install/) names, and the LifeOS skill itself. The user's other skills and the
    data home stay. Raises Stop when there is no payload to tell what LifeOS installed."""
    skill = os.path.join(ctx.claude, "skills", "LifeOS")
    payload = os.path.join(skill, "install")
    if not os.path.isdir(payload):
        raise Stop(f"LifeOS here has neither its uninstaller ({short(lifeos_tool(ctx))}) nor its install payload "
                   f"({short(payload)}), so JetOS can't tell what LifeOS installed. Update LifeOS (its Update "
                   "intent), then run this again.")
    move = [os.path.join(ctx.claude, "LIFEOS")]
    for d in PAYLOAD_DIRS:
        shipped = os.path.join(payload, d)
        for name in sorted(os.listdir(shipped)) if os.path.isdir(shipped) else []:
            path = os.path.join(ctx.claude, d, name)
            if path != skill and os.path.lexists(path):
                move.append(path)
    move.append(skill)  # last: it holds the payload this list was read from
    return {"ok": True, "legacy": True, "configRoot": ctx.claude, "trash": trash,
            "configDir": os.path.join(ctx.home, ".config", "LIFEOS"),
            "trees": {"move": move}, "hooks": {"remove": []}, "services": None}


def park_summary(ctx: Context, move: list[str]) -> str:
    counts = {}
    for path in move:
        top = os.path.relpath(path, ctx.claude).split(os.sep)[0]
        counts[top] = counts.get(top, 0) + 1
    return ", ".join(f"{n} from {top}/" if top in PAYLOAD_DIRS else top for top, n in counts.items())


def apply_park(ctx: Context, plan: dict, folder: str) -> dict:
    """Move each planned path into the trash under config-root/, the layout LifeOS's own uninstaller uses. Every
    path is checked first to be on the backup folder's disk, since a move across disks would be a copy that can
    fail halfway. Raises Stop on a failure, naming where what was moved so far is."""
    trash, moved = plan["trash"], []
    disk = os.stat(folder).st_dev
    elsewhere = [p for p in plan["trees"]["move"] if os.lstat(p).st_dev != disk]
    if elsewhere:
        raise Stop(f"{short(elsewhere[0])} is on another disk than {short(folder)}, so it can't be moved aside in "
                   "one step. Nothing was moved; the backup is done.")
    for path in plan["trees"]["move"]:
        dest = os.path.join(trash, "config-root", os.path.relpath(path, ctx.claude))
        try:
            os.makedirs(os.path.dirname(dest), mode=0o700, exist_ok=True)
            os.rename(path, dest)
        except OSError as e:
            raise Stop(f"moving {short(path)} aside failed ({e}). What moved so far is in {short(trash)}; moving it "
                       "back restores LifeOS.")
        moved.append(path)
    return {"ok": True, "applied": True, "legacy": True, "report": {"ok": True, "trash": trash, "moved": moved}}


# ---------------------------------------------------------------- 1 and 2: backup and rehearsal


def backup_sources(ctx: Context, data_home: str) -> list[tuple[str, str]]:
    """(path on disk, name in the archive). The data home's own links to folders are followed, since on many
    machines USER is a link into a dotfiles repo; links further down are kept as links."""
    pairs = []
    if os.path.isdir(data_home):
        for name in sorted(os.listdir(data_home)):
            pairs.append((os.path.realpath(os.path.join(data_home, name)), f"data-home/{name}"))
    # LifeOS 7.x keeps memory inside its software folder rather than linking it from the data home.
    memory = os.path.join(ctx.claude, "LIFEOS", "MEMORY")
    if os.path.isdir(memory) and not os.path.islink(memory):
        pairs.append((memory, "lifeos/MEMORY"))
    for name in CLAUDE_ITEMS:
        path = os.path.join(ctx.claude, name)
        if os.path.lexists(path):
            target = os.path.realpath(path) if name == "CLAUDE.md" else path
            if os.path.exists(target):
                pairs.append((target, f"claude/{name}"))
    return pairs


def walk_entries(path: str, arc: str):
    """(path, archive name, kind) for path and everything under it, links not followed."""
    if os.path.islink(path):
        yield path, arc, "link"
        return
    if os.path.isfile(path):
        yield path, arc, "file"
        return
    if not os.path.isdir(path):
        return
    yield path, arc, "dir"
    for dirpath, dirnames, filenames in os.walk(path):
        rel = os.path.relpath(dirpath, path)
        base = arc if rel == "." else f"{arc}/{rel}"
        for d in sorted(dirnames):
            full = os.path.join(dirpath, d)
            yield full, f"{base}/{d}", "link" if os.path.islink(full) else "dir"
        dirnames[:] = sorted(d for d in dirnames if not os.path.islink(os.path.join(dirpath, d)))
        for f in sorted(filenames):
            full = os.path.join(dirpath, f)
            if os.path.islink(full):
                yield full, f"{base}/{f}", "link"
            elif os.path.isfile(full):
                yield full, f"{base}/{f}", "file"
            # sockets and fifos are skipped: they aren't data


def make_backup(ctx: Context, folder: str, data_home: str) -> dict:
    """Write lifeos-backup.tar.gz and backup-manifest.json into folder. Returns the manifest."""
    archive = os.path.join(folder, "lifeos-backup.tar.gz")
    manifest = {}
    fd = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz", compresslevel=3) as tar:
        for source, arc in backup_sources(ctx, data_home):
            for path, name, kind in walk_entries(source, arc):
                try:
                    if kind == "file":
                        manifest[name] = {"type": "file", "size": os.path.getsize(path), "sha256": sha256_file(path)}
                    elif kind == "link":
                        manifest[name] = {"type": "link", "target": os.readlink(path)}
                    else:
                        manifest[name] = {"type": "dir"}
                    tar.add(path, arcname=name, recursive=False)
                except OSError as e:
                    raise Stop(f"couldn't back up {short(path)} ({e.strerror or e}). Nothing has changed; fix "
                               "its permissions and run this again.")
    write_json(os.path.join(folder, "backup-manifest.json"), manifest)
    return manifest


def rehearse_restore(folder: str, manifest: dict) -> int:
    """Unpack the backup into a scratch folder and check it against the manifest. Returns the files checked."""
    archive = os.path.join(folder, "lifeos-backup.tar.gz")
    scratch = tempfile.mkdtemp(prefix="jetos-restore-")
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            names = {m.name for m in members}
            missing = sorted(set(manifest) - names)
            extra = sorted(names - set(manifest))
            if missing or extra:
                raise Stop(f"the backup doesn't match its manifest ({len(missing)} missing, {len(extra)} extra, e.g. "
                           f"{(missing or extra)[0]}). Nothing was changed; run this again.")
            for m in members:
                want = manifest[m.name]
                if m.issym() and want["type"] == "link" and m.linkname != want["target"]:
                    raise Stop(f"the backup's link {m.name} points somewhere else than the original.")
            tar.extractall(scratch, members=[m for m in members if m.isfile() or m.isdir()], filter="data")
        checked = 0
        for name, want in manifest.items():
            if want["type"] != "file":
                continue
            path = os.path.join(scratch, name)
            if not os.path.isfile(path) or sha256_file(path) != want["sha256"]:
                raise Stop(f"the restore rehearsal got a different {name} than was backed up. Nothing was changed; "
                           "run this again.")
            checked += 1
        return checked
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


# ---------------------------------------------------------------- 3: export


def lifeos_memory_dir(ctx: Context, data_home: str) -> str:
    linked = os.path.join(ctx.claude, "LIFEOS", "MEMORY")
    if os.path.isdir(linked):
        return os.path.realpath(linked)
    return os.path.join(os.path.realpath(os.path.join(data_home, "USER")), "MEMORY")


RULE_BULLET = re.compile(r"^- \*\*(.+?)\*\*")


def slug(text: str, limit: int = 60) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-") or "rule"


def rule_notes(text: str) -> list[tuple[str, str]]:
    """LifeOS's OPERATIONAL_RULES.md as one memory note per rule: (path under memory/notes, note text). A rule is
    a top-level `- **Title** ...` bullet with its indented lines; other content in a section (a table, a
    paragraph) becomes one note for that section. Template placeholders (`- _(e.g. ...)_`) are skipped. One note
    per rule lets memory recall bring back the rule a prompt is about, not the whole file."""
    notes, used = [], set()
    section, current, extra = "", None, {}

    def emit(title, body):
        name = slug(title)
        base, n = name, 2
        while name in used:
            name, n = f"{base}-{n}", n + 1
        used.add(name)
        where = f" § {section}" if section else ""
        quoted = title.replace('"', "'")
        notes.append((f"rules/{name}.md", f'---\ntitle: "{quoted}"\n---\n{body.rstrip()}\n\n'
                                          f"(From LifeOS's OPERATIONAL_RULES.md{where}.)\n"))

    def flush():
        nonlocal current
        if current:
            emit(current[0], "\n".join(current[1]))
        current = None

    for line in text.splitlines():
        if line.startswith("## "):
            flush()
            section = line[3:].strip()
            continue
        if line.startswith("# ") or line.startswith("<!--"):
            continue
        m = RULE_BULLET.match(line)
        if m:
            flush()
            title = re.sub(r"\s+", " ", m.group(1)).strip().rstrip(".:")
            current = (title, [line])
            continue
        if current and (line.startswith(("  ", "\t")) or not line.strip()):
            current[1].append(line)
            continue
        flush()
        if line.strip() and not re.match(r"^- _\(e\.g\.", line.strip()) and section:
            extra.setdefault(section, []).append(line)
    flush()
    for name, lines in extra.items():
        section = name
        emit(f"Operational rules: {name}", "\n".join(lines))
    return notes


def file_loader(path: str):
    def load() -> bytes:
        with open(path, "rb") as f:
            return f.read()
    return load


def export_sources(ctx: Context, data_home: str) -> list[tuple[str, str, object]]:
    """(source label, path under memory/notes, a loader returning the bytes): every KNOWLEDGE note, CONTACTS.md
    (people are notes, D12), and each rule in USER/CONFIG/OPERATIONAL_RULES.md as its own note."""
    items = []
    knowledge = os.path.join(lifeos_memory_dir(ctx, data_home), "KNOWLEDGE")
    if os.path.isdir(knowledge):
        for dirpath, dirnames, filenames in os.walk(knowledge):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in sorted(filenames):
                if name.endswith(".md") and not name.startswith("."):
                    full = os.path.join(dirpath, name)
                    items.append((full, os.path.relpath(full, knowledge), file_loader(full)))
    user = os.path.realpath(os.path.join(data_home, "USER"))
    contacts = os.path.join(user, "CONTACTS.md")
    if os.path.isfile(contacts):
        items.append((contacts, "CONTACTS.md", file_loader(contacts)))
    rules = os.path.join(user, "CONFIG", "OPERATIONAL_RULES.md")
    if os.path.isfile(rules):
        with open(rules, encoding="utf-8", errors="surrogateescape") as f:
            for rel, note in rule_notes(f.read()):
                data = note.encode("utf-8", errors="surrogateescape")
                items.append((f"{rules}#{rel}", rel, lambda data=data: data))
    return items


def guarded(raw: bytes, protected) -> tuple[bytes, int]:
    text = raw.decode("utf-8", errors="surrogateescape")
    clean, count = phone_guard.redact_protected(text, protected)
    return (clean.encode("utf-8", errors="surrogateescape") if count else raw), count


def export_plan(ctx: Context, data_home: str, protected) -> list[dict]:
    """One row per exported note. `_load` re-reads the source at export time; it's dropped from the manifest."""
    notes = os.path.join(ctx.config, "memory", "notes")
    rows = []
    for source, rel, load in export_sources(ctx, data_home):
        data, redacted = guarded(load(), protected)
        dest = os.path.join(notes, rel)
        digest = hashlib.sha256(data).hexdigest()
        if os.path.isfile(dest):
            state = "there" if sha256_file(dest) == digest else "differs"
        else:
            state = "new"
        rows.append({"source": source, "dest": dest, "sha256": digest, "redacted": redacted, "state": state,
                     "_load": load})
    return rows


def manifest_rows(rows: list[dict]) -> list[dict]:
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]


def run_export(ctx: Context, rows: list[dict], protected) -> None:
    for row in rows:
        if row["state"] != "new":
            continue
        data, redacted = guarded(row["_load"](), protected)
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise Stop(f"{short(row['source'])} changed while it was being exported. Run this again.")
        os.makedirs(os.path.dirname(row["dest"]), mode=0o700, exist_ok=True)
        fd = os.open(row["dest"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    for row in rows:
        if row["state"] == "differs":
            continue
        if not os.path.isfile(row["dest"]) or sha256_file(row["dest"]) != row["sha256"]:
            raise Stop(f"the exported {short(row['dest'])} doesn't match its source. LifeOS is still installed; "
                       "run this again.")
        if phone_guard.contains_protected(read_text(row["dest"]), protected):
            raise Stop(f"{short(row['dest'])} still holds a protected number after export. Remove it by hand, "
                       "then run this again.")


def write_starter_core(ctx: Context) -> bool:
    core = os.path.join(ctx.config, "memory", "core.md")
    if os.path.exists(core):
        return False
    os.makedirs(os.path.dirname(core), mode=0o700, exist_ok=True)
    fd = os.open(core, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(STARTER_CORE)
    return True


# ---------------------------------------------------------------- 4b: what LifeOS's uninstall leaves running

def default_launchctl(argv) -> int:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=30).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def park_leftovers(ctx: Context, folder: str) -> list[str]:
    """After LifeOS's uninstall: stop every LifeOS launch agent its plan didn't know about and move its plist into
    the backup folder, and move aside a ~/.claude/LIFEOS that such a job recreated. Found on the first real run
    (2026-12-07): a workflows dispatcher outside the plan kept restarting, failing, and recreating LIFEOS/, which
    makes JetOS think LifeOS is still installed. Nothing is deleted. Returns one line per thing parked."""
    lines = []
    parked = os.path.join(folder, "leftovers")
    agents = os.path.join(ctx.home, "Library", "LaunchAgents")
    run = ctx.launchctl or default_launchctl
    names = sorted(n for n in os.listdir(agents) if n.startswith(ji.LIFEOS_AGENT_PREFIXES) and n.endswith(".plist")) \
        if os.path.isdir(agents) else []
    for name in names:
        label = name[:-len(".plist")]
        run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"])  # not loaded is fine: the plist still goes
        os.makedirs(parked, mode=0o700, exist_ok=True)
        os.rename(os.path.join(agents, name), os.path.join(parked, name))
        lines.append(f"stopped {label} and moved its plist to {short(parked)}")
    stray = os.path.join(ctx.claude, "LIFEOS")
    if os.path.isdir(stray):
        os.makedirs(parked, mode=0o700, exist_ok=True)
        os.rename(stray, os.path.join(parked, "LIFEOS-recreated"))
        lines.append(f"moved a recreated ~/.claude/LIFEOS to {short(parked)}")
    return lines


# ---------------------------------------------------------------- 5: leftover hooks


def script_paths(command: str, home: str) -> list[str]:
    out = []
    for raw in SCRIPT_RE.findall(command or ""):
        for prefix in ("${HOME}", "$HOME", "~"):
            if raw.startswith(prefix):
                raw = home + raw[len(prefix):]
                break
        out.append(raw)
    return out


def hook_verdict(command: str, home: str, gone, replaced=None) -> tuple[str, str]:
    """('remove' or 'keep', why) for one hook command left after LifeOS's uninstall. gone(path) says whether a
    file is or will be gone: after the uninstall it is simply whether the file exists. The replaced map is keyed by
    script name, or by a whole command for a hook that runs no script file of its own."""
    table = REPLACED if replaced is None else replaced
    if command.strip() in table:
        return "remove", f"{command.strip()}: {table[command.strip()]}"
    if PULSE_RE.match(command.strip()):
        return "remove", "posts to LifeOS's Pulse on port 31337, which goes with LifeOS"
    scripts = script_paths(command, home)
    if not scripts:
        return "keep", "runs no script file JetOS can check"
    for script in scripts:
        name = os.path.basename(script)
        if name in table:
            return "remove", f"{name}: {table[name]}"
        if gone(script):
            return "remove", f"{name}: its script is gone"
        if script.endswith((".ts", ".js", ".mjs")):
            try:
                text = read_text(script)
            except OSError:
                return "remove", f"{name}: its script can't be read"
            for rel in IMPORT_RE.findall(text):
                target = os.path.normpath(os.path.join(os.path.dirname(script), rel))
                candidates = [target + ext for ext in ("", ".ts", ".js", ".mjs", "/index.ts", "/index.js")]
                if all(gone(c) for c in candidates):
                    return "remove", f"{name}: it imports {rel}, which the uninstall takes away"
            if "LIFEOS" in text:
                return "keep", f"{name}: mentions LIFEOS paths; remove it if it errors"
    return "keep", f"{os.path.basename(scripts[0])}: still runs"


def hook_entries(settings: dict):
    """(event, group index, hook index, hook) for every command or http hook in settings."""
    for event, groups in (settings.get("hooks") or {}).items():
        for gi, group in enumerate(groups if isinstance(groups, list) else []):
            for hi, hook in enumerate(group.get("hooks", []) if isinstance(group, dict) else []):
                if isinstance(hook, dict):
                    yield event, gi, hi, hook


def without_hooks(settings: dict, drop: set) -> dict:
    out = json.loads(json.dumps(settings))
    hooks = out.get("hooks") or {}
    for event in list(hooks):
        groups = []
        for gi, group in enumerate(hooks[event]):
            kept = [h for hi, h in enumerate(group.get("hooks", [])) if (event, gi, hi) not in drop]
            if kept:
                groups.append({**group, "hooks": kept})
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if "hooks" in out and not out["hooks"]:
        del out["hooks"]
    return out


def leftover_hooks(settings: dict, home: str, plan_keys=None, gone=None, replaced=None) -> list[dict]:
    """The hook registrations that will be or are left after LifeOS's uninstall, each with its verdict.
    plan_keys, before the uninstall: the (event, key) pairs its plan removes, with ~/.claude written §ROOT§."""
    claude = os.path.join(home, ".claude")
    gone = gone or (lambda p: not os.path.exists(p))
    rows = []
    for event, gi, hi, hook in hook_entries(settings):
        command = hook.get("command") or hook.get("url") or ""
        if ji.is_jetos(command):
            continue
        if plan_keys is not None:
            normal = command
            for form in (claude, "$HOME/.claude", "${HOME}/.claude", "~/.claude"):
                normal = normal.replace(form, "§ROOT§")
            if any(e == event and key and key in normal for e, key in plan_keys):
                continue
        verdict, why = hook_verdict(command, home, gone, replaced)
        rows.append({"event": event, "at": (event, gi, hi), "command": command, "verdict": verdict, "why": why})
    return rows


# ---------------------------------------------------------------- the run


def write_json(path: str, data) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False, default=list)
        f.write("\n")


def resolve_role(ctx: Context, asked: str | None) -> str:
    saved, problem = ji.saved_role(ctx.home)
    if problem:
        raise Stop(f"{problem}. Fix that file first (role = \"laptop\", \"server\" or \"work\").")
    if asked and saved and asked != saved:
        raise Stop(f"this machine's doctor.toml says role {saved}, not {asked}. Edit it yourself if the machine "
                   f"really is {asked}.")
    role = asked or saved
    if not role:
        raise Stop("say which kind of machine this is: --role laptop, --role server or --role work. A work machine "
                   "never pushes to the jetos repo.")
    return role


def protected_numbers(ctx: Context):
    path = os.path.join(ctx.config, "protected-numbers")
    try:
        protected = phone_guard.load_protected(path)
    except ValueError as e:
        raise Stop(f"{short(path)}: {e}. Fix or remove that line, then run this again.")
    if not protected and not ctx.unguarded:
        raise Stop("the phone guard has no protected number on this machine, so the export couldn't keep one out. "
                   f"In a regular terminal: python3 {short(os.path.join(ctx.root, 'hooks', 'phone_guard.py'))} "
                   "--add. With no number to protect, pass --unguarded.")
    return protected


def migrate(ctx: Context, asked_role: str | None) -> int:
    mode = "apply" if ctx.apply else "plan; nothing changes without --apply"
    if not ji.lifeos_installed(ctx.home):
        role = resolve_role(ctx, asked_role)
        print(f"jetos migrate · role {role} · LifeOS isn't installed here, so there's nothing to move.", file=ctx.out)
        return install_and_check(ctx, role)

    role = resolve_role(ctx, asked_role)
    protected = protected_numbers(ctx)
    replaced = replaced_hooks(ctx.config)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(ctx.now))
    folder, n = os.path.join(ctx.home, BACKUPS, stamp), 1
    while os.path.lexists(folder):
        folder, n = os.path.join(ctx.home, BACKUPS, f"{stamp}-{n}"), n + 1
    trash = os.path.join(folder, "lifeos-trash")
    print(f"jetos migrate · role {role} · {mode}", file=ctx.out)

    legacy = not os.path.isfile(lifeos_tool(ctx))
    plan = park_plan(ctx, trash) if legacy else run_lifeos_uninstall(ctx, trash, apply=False)
    data_home = plan.get("configDir") or os.path.join(ctx.home, ".config", "LIFEOS")
    ctx.say("LifeOS", f"found at {short(os.path.join(ctx.claude, 'LIFEOS'))}, data home {short(data_home)}")

    sources = backup_sources(ctx, data_home)
    files = sum(1 for s, a in sources for _, _, k in walk_entries(s, a) if k == "file")
    ctx.say("back up", f"{files} files from the data home and ~/.claude ({', '.join(CLAUDE_ITEMS)}) to "
                       f"{short(folder)}, then a restore rehearsal checks every one")

    notes = short(os.path.join(ctx.config, "memory", "notes"))
    if ctx.export:
        rows = export_plan(ctx, data_home, protected)
        new = sum(r["state"] == "new" for r in rows)
        there = sum(r["state"] == "there" for r in rows)
        differs = [r for r in rows if r["state"] == "differs"]
        redacted = [r for r in rows if r["redacted"]]
        ctx.say("export", f"{len(rows)} memory notes and contacts to {notes}: "
                          f"{new} new, {there} already there, {len(differs)} kept as they are because they differ")
        guard = f"on, {len(redacted)} file(s) carry a protected number that will be replaced" if protected \
            else "off (--unguarded)"
        ctx.say("phone", guard)
        for r in redacted:
            ctx.say("", f"number replaced in {short(r['dest'])}")
    else:
        ctx.say("export", f"skipped (--no-export): this machine's memory stays in the backup; {notes} is left as is")
    core = os.path.join(ctx.config, "memory", "core.md")
    ctx.say("core", f"keeps {short(core)}" if os.path.exists(core) else f"writes a starter {short(core)} to edit")

    hooks = plan.get("hooks") or {}
    trees = plan.get("trees") or {}
    services = (plan.get("services") or {}).get("labels") or []
    if legacy:
        ctx.say("uninstall", f"LifeOS {lifeos_version(ctx)} has no uninstaller of its own, so JetOS moves what its "
                             f"install payload put in ~/.claude into {short(trash)}: "
                             f"{park_summary(ctx, trees['move'])}. The data home and your other skills stay")
    else:
        ctx.say("uninstall", f"LifeOS's own uninstaller moves {len(trees.get('move') or [])} paths and "
                             f"{len(hooks.get('remove') or [])} hook entries into {short(trash)}, stops "
                             f"{len(services)} services, and keeps the data home")
    agents = os.path.join(ctx.home, "Library", "LaunchAgents")
    unknown = sorted(n[:-len(".plist")] for n in (os.listdir(agents) if os.path.isdir(agents) else [])
                     if n.startswith(ji.LIFEOS_AGENT_PREFIXES) and n.endswith(".plist")
                     and n[:-len(".plist")] not in services)
    if unknown:
        ctx.say("leftover", f"{len(unknown)} LifeOS launch agent(s) its uninstaller doesn't know will be stopped "
                            f"and parked after it: {', '.join(unknown)}")

    plan_keys = {(h.get("event"), str(h.get("key", "")).split(":", 1)[-1]) for h in hooks.get("remove") or []}
    moving = [os.path.realpath(p) for p in trees.get("move") or []]

    def will_be_gone(path):
        real = os.path.realpath(path)
        return not os.path.exists(path) or any(real == m or real.startswith(m + os.sep) for m in moving)

    settings_path = os.path.join(ctx.claude, "settings.json")
    try:
        settings = ji.read_settings(settings_path)
    except (OSError, ValueError) as e:
        raise Stop(f"{short(settings_path)} isn't valid JSON ({e}). Fix it by hand first.")
    left = leftover_hooks(settings, ctx.home, plan_keys, will_be_gone, replaced)
    report_hooks(ctx, left)
    ctx.say("install", f"bin/jetos install --role {role}" + (", then bin/jetos doctor" if ctx.run_doctor else ""))

    if not ctx.apply:
        print("Nothing changed. Run it again with --apply to do this, from a regular terminal.", file=ctx.out)
        return 0

    os.makedirs(os.path.dirname(folder), mode=0o700, exist_ok=True)
    os.mkdir(folder, 0o700)
    write_json(os.path.join(folder, "lifeos-uninstall-plan.json"), plan)
    manifest = make_backup(ctx, folder, data_home)
    ctx.say("backed up", f"{sum(v['type'] == 'file' for v in manifest.values())} files to "
                         f"{short(os.path.join(folder, 'lifeos-backup.tar.gz'))}")
    checked = rehearse_restore(folder, manifest)
    ctx.say("rehearsed", f"restored {checked} files into a scratch folder; every hash matched")

    if ctx.export:
        rows = export_plan(ctx, data_home, protected)
        write_json(os.path.join(folder, "export-manifest.json"), manifest_rows(rows))
        run_export(ctx, rows, protected)
        ctx.say("exported", f"{sum(r['state'] == 'new' for r in rows)} new notes; all {len(rows)} match their sources")
    if write_starter_core(ctx):
        ctx.say("core", f"wrote a starter {short(core)}. Edit it: it's what every session starts with.")

    result = apply_park(ctx, plan, folder) if legacy else run_lifeos_uninstall(ctx, trash, apply=True)
    write_json(os.path.join(folder, "lifeos-uninstall-report.json"), result)
    ctx.say("removed", f"LifeOS, into {short(trash)}")
    for line in park_leftovers(ctx, folder):
        ctx.say("leftover", line)

    settings = ji.read_settings(settings_path)
    left = leftover_hooks(settings, ctx.home, replaced=replaced)
    drop = {r["at"] for r in left if r["verdict"] == "remove"}
    if drop:
        shutil.copy2(settings_path, os.path.join(folder, "settings.before-hook-cleanup.json"))
        ji.write_settings(settings_path, without_hooks(settings, drop), ctx.now)
        ctx.say("hooks", f"removed {len(drop)} leftover registrations; the settings before are in {short(folder)}")
    code = install_and_check(ctx, role)
    until = time.strftime("%Y-%m-%d", time.localtime(ctx.now + KEEP_DAYS * 86400))
    print(f"Done. Keep {short(folder)} until at least {until}: it holds the backup and everything moved out of "
          "~/.claude. Restoring is moving those back. Deleting it is your call.", file=ctx.out)
    return code


def report_hooks(ctx: Context, left: list[dict]) -> None:
    removing = [r for r in left if r["verdict"] == "remove"]
    keeping = [r for r in left if r["verdict"] == "keep"]
    ctx.say("hooks", f"{len(left)} registrations outlive LifeOS's uninstall: {len(removing)} go, "
                     f"{len(keeping)} stay")
    for label, group in (("goes", removing), ("stays", keeping)):
        seen = set()
        for r in group:
            if r["why"] not in seen:
                seen.add(r["why"])
                ctx.say("", f"{label}: {r['why']}")


def install_and_check(ctx: Context, role: str) -> int:
    argv = ["install", "--role", role] + ([] if ctx.apply else ["--dry-run"])
    code = ji.plan_and_apply(argv, ctx.home, ctx.root, ctx.now, ctx.out)
    if ctx.apply and ctx.run_doctor and code == 0:
        sys.path.insert(0, os.path.join(ctx.root, "doctor"))
        import jetos_doctor
        code = jetos_doctor.main([])
    return code


def main(argv, home: str, root: str = ROOT) -> int:
    args = list(argv)
    role = None
    ctx = Context(home=home, root=root)
    while args:
        a = args.pop(0)
        if a == "--apply":
            ctx.apply = True
        elif a == "--unguarded":
            ctx.unguarded = True
        elif a == "--no-export":
            ctx.export = False
        elif a == "--role" and args and args[0] in ji.ROLES:
            role = args.pop(0)
        else:
            print(__doc__.split("\n\n")[1], file=sys.stderr)
            return 2
    try:
        return migrate(ctx, role)
    except Stop as e:
        print(f"Stopped: {e}", file=ctx.out)
        return 1
