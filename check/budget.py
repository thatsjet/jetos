"""The context budget (ISA ISC-1, D8): how many words JetOS puts in front of Claude before the user types anything, and
on every prompt after that. Python standard library only.

    bin/jetos check budget        one ok/FAIL line (check/runner.py)
    bin/jetos budget              the same numbers, broken down by file, skill and hook
    bin/jetos budget rebaseline   record pstack's current words as its new baseline (a deliberate act)

JetOS's own words before the first prompt, at most JETOS_LIMIT:
  * claude/CLAUDE.md (installed as ~/.claude/CLAUDE.md);
  * the description of every JetOS skill and agent Claude can invoke (plugin/skills/*/SKILL.md and plugin/agents/*.md);
  * the worst-case output of every SessionStart hook in install's MANIFEST. Each hook is run as Claude Code runs it,
    JSON on stdin, against a throwaway fixture: a memory core over its 300-word cap, so it loads at the cap with
    its over-budget header (the user's real core is personal and may be absent), and Ram's greeting at each time of day.

Words added to each prompt, at most PROMPT_LIMIT: every UserPromptSubmit hook in MANIFEST is run on PROMPTS (long
prompts, name-heavy prompts, shorthand, a security warning) against a synthetic memory of long notes, after the Stop
hooks have recorded a reply that breaks every format rule and a turn that changed code under more ISAs than the ISA
reminder names, none of them edited. Each hook's worst prompt is summed, an upper bound.

A hook that never adds context on any fixture fails the check, because then its words aren't being measured: add a
fixture that makes it speak. A hook that crashes on a fixture fails it too.

pstack is reported apart from JetOS. Its skill, command and agent descriptions and the output of its own
SessionStart and UserPromptSubmit hooks are measured from vendor/open-pstack and compared with
vendor/open-pstack.budget.json, recorded next to the lock. Each part may shrink, never grow, until someone runs
`bin/jetos budget rebaseline` after reviewing the change. A skill with `disable-model-invocation: true` isn't
counted, for JetOS or pstack: Claude Code keeps its description out of context.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

JETOS_LIMIT = 2000
PROMPT_LIMIT = 300
CORE_CAP = 300  # memory/jetos_memory.py CORE_BUDGET; the fixture core is written over it so it loads at the cap
HOOK_TIMEOUT = 30
SESSION_ID = "jetos-budget-fixture"
CLAUDE_MD = os.path.join("claude", "CLAUDE.md")
PSTACK_PLUGIN = os.path.join("vendor", "open-pstack", "plugins", "pstack")
LOCK = os.path.join("vendor", "open-pstack.lock.json")
BASELINE = os.path.join("vendor", "open-pstack.budget.json")
PSTACK_PARTS = ("skills", "commands", "agents", "session_start", "per_prompt")
MEASURED_EVENTS = ("SessionStart", "UserPromptSubmit")
FORMAT_RECORDER = "reply_format.py"  # the Stop hook whose record format_reminder.py reads on the next prompt
ISA_RECORDER = "isa_sync.py"  # the Stop hook whose record isa_reminder.py reads on the next prompt
# More ISAs and files than the reminder shows, with long names, so the next prompt's ISA line is as long as it gets.
ISA_FIXTURE_PROJECTS, ISA_FIXTURE_FILES = 4, 6
FAILED_HOOK = re.compile(r"^JetOS hook \S+ failed \(")
# Variables that change what a hook prints (subagent, headless, notification channel, the user's own folders). The
# fixture sets its own folders, so a measurement never depends on who runs `jetos check`.
UNSET = ("CLAUDE_AGENT_TYPE", "CLAUDE_CODE_SUBAGENT_NAME", "CLAUDE_CODE_SUBAGENT_TYPE", "CLAUDE_CODE_ENTRYPOINT",
         "CLAUDE_PROJECT_DIR", "JETOS_HEADLESS", "JETOS_NOTIFICATION_CHANNEL", "JETOS_RAM_GREETING_OFF",
         "JETOS_RAM_DIR", "JETOS_COMPASS_DIR", "JETOS_INBOX_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME")
# Local hour for each of Ram's dayparts (ram/common.py daypart_of), mid-part so a clock tick can't cross a boundary.
DAYPART_HOURS = {"morning": 8, "afternoon": 14, "evening": 19, "night": 2}

PEOPLE = ("Avery Quinn Holloway", "Morgan Ellis Park", "Riley Chen Navarro", "Jordan Blake Whitfield",
          "Casey Morgan Lindqvist")
TOPICS = ("Volunteer scheduling for the spring security training rollout across every campus site",
          "Quarterly budget review for the safety program grants and the vendor renewals due",
          "Migration plan for the old reporting database into the new incident tracking service")
FILLER = ("The details below were gathered over several meetings and phone calls, with notes on who owns each "
          "follow up, which dates moved, what the budget allows, and which questions are still open for the "
          "next review with the team and the board. ")
LONG_PROMPT = " ".join(
    [f"Help me plan the week around {topic.lower()}, and check what we decided with {person}." for topic, person in
     zip(TOPICS * 2, PEOPLE + PEOPLE[:1])] + [FILLER * 6])
PROMPTS = (
    LONG_PROMPT,
    "Draft a note to " + ", ".join(PEOPLE) + " about the " + TOPICS[0].lower() + ".",
    " ".join(f"Who is {person}?" for person in PEOPLE),
    "E4 M3 S2 W",
    "Explain what atob(payload) does, and when to run base64 --decode on it: \\x41\\x42\\x43",
    "push",
    "What's on the calendar tomorrow?",
)
# A reply that breaks every rule hooks/reply_format.py measures, so the next prompt's reminder is as long as it gets.
BAD_REPLY = "\n".join(
    ["An opening line — with five em-dashes — that runs on — and on — and on — here."]
    + [f"- packed bullet {n} with a few words" for n in range(1, 6)]
    + [f"Prose line {n} runs past the fifteen-line cap, and we delve into it." for n in range(1, 17)]
    + ["\U0001F5E3️ Assistant: " + "this spoken closer runs well past one hundred and ten characters " * 3]
    + ["A last line after the closer."])


class BudgetError(Exception):
    """Something the user must fix before a measurement or a re-baseline can be trusted."""


@dataclass
class Budget:
    claude_md: int = 0
    skills: int = 0
    session_hooks: dict = field(default_factory=dict)  # hook file -> its worst SessionStart words
    prompt_hooks: dict = field(default_factory=dict)   # hook file -> its worst UserPromptSubmit words
    pstack: dict = field(default_factory=dict)         # part -> words, keys PSTACK_PARTS
    baseline: dict | None = None
    problems: list = field(default_factory=list)

    @property
    def session_start(self) -> int:
        return sum(self.session_hooks.values())

    @property
    def jetos(self) -> int:
        return self.claude_md + self.skills + self.session_start

    @property
    def per_prompt(self) -> int:
        return sum(self.prompt_hooks.values())

    @property
    def pstack_total(self) -> int:
        return sum(self.pstack.values())


def words(text: str) -> int:
    return len(text.split())


# ---- descriptions -------------------------------------------------------------------------------------

def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def frontmatter(text: str) -> dict:
    """The top-level keys of a markdown file's `---` block, as strings. Handles quoted values, values that continue
    on indented lines, and `>` / `|` block scalars. {} when there's no block."""
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    lines, out, i = text[4:end].split("\n"), {}, 0
    while i < len(lines):
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*?)\s*$", lines[i])
        i += 1
        if not m:
            continue
        key, value = m.groups()
        more = []
        while i < len(lines) and (lines[i][:1] in (" ", "\t") or not lines[i].strip()):
            more.append(lines[i].strip())
            i += 1
        if re.fullmatch(r"[>|][+-]?", value):
            out[key] = ("\n" if value[0] == "|" else " ").join(more).strip()
        else:
            out[key] = _unquote(" ".join([value, *filter(None, more)]).strip())
    return out


def description_words(path: str) -> int:
    """Words a skill, command or agent puts in Claude's context: its name and description, as Claude Code lists
    them. 0 for a skill or command Claude can't invoke (disable-model-invocation: true), which Claude Code leaves
    out of the list."""
    with open(path, encoding="utf-8") as f:
        meta = frontmatter(f.read())
    if meta.get("disable-model-invocation", "").strip().lower() == "true":
        return 0
    return words(meta.get("name", "")) + words(meta.get("description", ""))


def plugin_descriptions(plugin: str) -> dict:
    """{"skills", "commands", "agents"} -> description words, from a Claude Code plugin folder."""
    found = {"skills": 0, "commands": 0, "agents": 0}
    skills = os.path.join(plugin, "skills")
    if os.path.isdir(skills):
        for name in sorted(os.listdir(skills)):
            path = os.path.join(skills, name, "SKILL.md")
            if os.path.isfile(path):
                found["skills"] += description_words(path)
    for part in ("commands", "agents"):
        folder = os.path.join(plugin, part)
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames.sort()
            for name in sorted(filenames):
                if name.endswith(".md"):
                    found[part] += description_words(os.path.join(dirpath, name))
    return found


# ---- running hooks ------------------------------------------------------------------------------------

def injected(stdout: str) -> str:
    """What Claude Code adds to Claude's context from a SessionStart or UserPromptSubmit hook's stdout: the
    additionalContext of a JSON answer, or plain text as is. A block or a message to the user adds nothing."""
    text = stdout.strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(data, dict):
        return text
    specific = data.get("hookSpecificOutput")
    context = specific.get("additionalContext") if isinstance(specific, dict) else None
    return context if isinstance(context, str) else ""


def run_command(argv, event: dict, env: dict, cwd: str):
    """(stdout, a problem or None) for one hook run with event as JSON on stdin."""
    try:
        p = subprocess.run(argv, input=json.dumps(event), capture_output=True, text=True, timeout=HOOK_TIMEOUT,
                           env=env, cwd=cwd)
    except subprocess.TimeoutExpired:
        return "", f"timed out after {HOOK_TIMEOUT}s"
    except OSError as e:
        return "", f"couldn't start: {e}"
    if p.returncode != 0:
        tail = (p.stderr.strip().splitlines() or [""])[-1]
        return "", f"exited {p.returncode}: {tail}"
    return p.stdout, None


def jetos_hook_words(path: str, event: dict, env: dict, cwd: str):
    """(words a JetOS hook adds for event, a problem or None). A hook whose own code failed is a problem, never a
    measurement: jetos_hook.run() turns the failure into a short notice or a block, which would undercount."""
    stdout, problem = run_command([sys.executable, path], event, env, cwd)
    if problem:
        return 0, problem
    try:
        data = json.loads(stdout) if stdout.strip() else {}
    except json.JSONDecodeError:
        data = {}
    reason = data.get("reason") if isinstance(data, dict) else None
    text = injected(stdout)
    for said in (text, reason):
        if isinstance(said, str) and FAILED_HOOK.match(said):
            return 0, f"failed on a budget fixture: {said[:160]}"
    return words(text), None


def zone_for(hour: int, now_utc: dt.datetime) -> str:
    """An IANA zone where the local hour is `hour` right now. Etc/GMT-N is UTC+N (the sign is POSIX's)."""
    offset = (hour - now_utc.hour) % 24
    if offset > 11:
        offset -= 24
    if offset == 0:
        return "Etc/GMT"
    return f"Etc/GMT-{offset}" if offset > 0 else f"Etc/GMT+{-offset}"


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def fixture_env(base_env: dict, folder: str, timezone: str = "Etc/GMT") -> dict:
    """A throwaway home under folder, with a memory core over its cap, a synthetic memory of long notes, Ram's
    config at timezone with no quiet hours, and voice off. Returns the environment the hooks run in."""
    home, config, state = (os.path.join(folder, d) for d in ("home", "config", "state"))
    memory = os.path.join(config, "memory")
    # Ten words a line, 100 more than the cap: the hook keeps whole lines, so exactly CORE_CAP words load.
    write(os.path.join(memory, "core.md"), "\n".join(
        f"Fixture core line {n:02d} has ten words in it here." for n in range(1, CORE_CAP // 10 + 11)) + "\n")
    long_body = FILLER * 12
    for person in PEOPLE:
        slug = person.lower().replace(" ", "-")
        write(os.path.join(memory, "notes", "people", f"{slug}.md"),
              f"# {person}\n\n{person} leads the volunteer team and owns the spring security training schedule, "
              f"the campus site rollout, the budget review and the vendor renewals for the program. {long_body}\n")
    for topic in TOPICS:
        slug = "-".join(topic.lower().split()[:6])
        write(os.path.join(memory, "notes", f"{slug}.md"),
              f"# {topic}\n\nThis note collects every decision, owner, date and open question about "
              f"{topic.lower()}, so the next planning session can start from what was settled. {long_body}\n")
    write(os.path.join(config, "ram", "config.toml"), f'timezone = "{timezone}"\nquiet = "00:00-00:00"\n')
    write(os.path.join(config, "voice.toml"), "enabled = false\n")
    env = {k: v for k, v in base_env.items() if k not in UNSET}
    env.update({"HOME": home, "JETOS_CONFIG_DIR": config, "JETOS_STATE_DIR": state, "JETOS_MEMORY_DIR": memory,
                "JETOS_COMPASS_DIR": os.path.join(config, "compass"), "JETOS_VOICE_DISABLED": "1",
                "TERM": "xterm-256color", "PYTHONDONTWRITEBYTECODE": "1"})
    os.makedirs(home, exist_ok=True)
    return env


def isa_fixture(folder: str) -> dict:
    """A Stop event for a turn that edited code under several ISAs and edited none of the ISAs: a throwaway git repo
    (a `.git` folder is all the walk up looks for) and a transcript of successful Edit calls."""
    repo = os.path.join(folder, "repo")
    os.makedirs(os.path.join(repo, ".git"), exist_ok=True)
    entries = [{"type": "user", "message": {"role": "user", "content": "Change the code."}}]
    for p in range(ISA_FIXTURE_PROJECTS):
        project = os.path.join(repo, f"project-{p}-with-a-long-folder-name")
        write(os.path.join(project, "ISA.md"), "# Fixture ISA\n")
        for n in range(ISA_FIXTURE_FILES):
            call = f"call-{p}-{n}"
            path = os.path.join(project, "src", f"module_{n}_with_a_long_file_name.py")
            entries.append({"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": call, "name": "Write", "input": {"file_path": path, "content": ""}}]}})
            entries.append({"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": call, "content": "File created successfully"}]}})
    transcript = os.path.join(folder, "transcript.jsonl")
    write(transcript, "".join(json.dumps(e) + "\n" for e in entries))
    return {"hook_event_name": "Stop", "session_id": SESSION_ID, "transcript_path": transcript, "cwd": repo}


def hook_names(manifest: dict, event: str) -> list[str]:
    return [name for _, name, _ in manifest.get(event, [])]


def measure_jetos_hooks(root: str, manifest: dict, base_env: dict, now_utc: dt.datetime | None = None):
    """({hook: worst SessionStart words}, {hook: worst UserPromptSubmit words}, problems)."""
    now_utc = now_utc or dt.datetime.now(dt.timezone.utc)
    hooks_dir = os.path.join(root, "hooks")
    worst = {event: {name: 0 for name in hook_names(manifest, event)} for event in MEASURED_EVENTS}
    problems = []

    def measure_one(event_name, name, event, env):
        n, problem = jetos_hook_words(os.path.join(hooks_dir, name), event, env, root)
        if problem:
            problems.append(f"hooks/{name} ({event_name}) {problem}")
        worst[event_name][name] = max(worst[event_name][name], n)

    with tempfile.TemporaryDirectory(prefix="jetos-budget-") as tmp:
        start = {"hook_event_name": "SessionStart", "session_id": SESSION_ID, "source": "startup", "cwd": root}
        for daypart, hour in DAYPART_HOURS.items():
            env = fixture_env(base_env, os.path.join(tmp, daypart), zone_for(hour, now_utc))
            for name in worst["SessionStart"]:
                measure_one("SessionStart", name, start, env)
        env = fixture_env(base_env, os.path.join(tmp, "prompts"))
        recorders = {FORMAT_RECORDER: lambda: {"hook_event_name": "Stop", "session_id": SESSION_ID,
                                               "transcript_path": "", "last_assistant_message": BAD_REPLY},
                     ISA_RECORDER: lambda: isa_fixture(os.path.join(tmp, "isa"))}
        for name, fixture in recorders.items():
            if name in hook_names(manifest, "Stop"):
                event = fixture()
                _, problem = run_command([sys.executable, os.path.join(hooks_dir, name)], event, env,
                                         event.get("cwd", root))
                if problem:
                    problems.append(f"hooks/{name} (Stop) {problem}")
        for prompt in PROMPTS:
            event = {"hook_event_name": "UserPromptSubmit", "session_id": SESSION_ID, "prompt": prompt, "cwd": root,
                     "transcript_path": ""}
            for name in worst["UserPromptSubmit"]:
                measure_one("UserPromptSubmit", name, event, env)
    for event_name, hooks in worst.items():
        for name, n in hooks.items():
            if n == 0 and not any(p.startswith(f"hooks/{name} ") for p in problems):
                problems.append(f"hooks/{name} ({event_name}) added nothing on any budget fixture, so its words "
                                "aren't measured. Add a fixture to check/budget.py that makes it add context.")
    return worst["SessionStart"], worst["UserPromptSubmit"], problems


def measure_pstack(root: str, base_env: dict):
    """({part: words}, problems) for the vendored pstack plugin."""
    plugin = os.path.join(root, PSTACK_PLUGIN)
    parts = {part: 0 for part in PSTACK_PARTS}
    if not os.path.isdir(plugin):
        return parts, [f"{PSTACK_PLUGIN} is missing, so pstack can't be measured: bin/jetos pstack vendor TAG"]
    parts.update(plugin_descriptions(plugin))
    problems = []
    hooks_file = os.path.join(plugin, "hooks", "hooks.json")
    config = {}
    if os.path.exists(hooks_file):
        try:
            config = read_json(hooks_file).get("hooks", {})
        except (OSError, ValueError, AttributeError) as e:
            return parts, [f"pstack's hooks/hooks.json can't be read ({e}), so its hook output isn't measured."]
    part_for = {"SessionStart": "session_start", "UserPromptSubmit": "per_prompt"}
    with tempfile.TemporaryDirectory(prefix="jetos-budget-pstack-") as tmp:
        env = fixture_env(base_env, tmp)
        env["CLAUDE_PLUGIN_ROOT"] = plugin
        for event_name, part in part_for.items():
            event = {"hook_event_name": event_name, "session_id": SESSION_ID, "source": "startup", "cwd": root,
                     "prompt": LONG_PROMPT}
            for group in config.get(event_name, []) if isinstance(config, dict) else []:
                for hook in group.get("hooks", []) if isinstance(group, dict) else []:
                    if not isinstance(hook, dict) or hook.get("type") != "command" or not hook.get("command"):
                        problems.append(f"pstack has a {event_name} hook that isn't a command ({hook!r}), so its "
                                        "words can't be measured. Review it, then extend check/budget.py.")
                        continue
                    stdout, problem = run_command(["/bin/sh", "-c", hook["command"]], event, env, root)
                    if problem:
                        problems.append(f"pstack's {event_name} hook {problem}")
                    parts[part] += words(injected(stdout))
    return parts, problems


# ---- baseline -----------------------------------------------------------------------------------------

def read_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def baseline_problems(root: str, parts: dict, baseline: dict | None) -> list[str]:
    fix = "Review what changed in pstack, then run: bin/jetos budget rebaseline"
    if baseline is None:
        return [f"{BASELINE} is missing, so pstack's words can't be held to a baseline. {fix}"]
    try:
        tag = read_json(os.path.join(root, LOCK)).get("tag")
    except (OSError, ValueError, AttributeError):
        tag = None
    problems = []
    if baseline.get("tag") != tag:
        problems.append(f"pstack is pinned to {tag} but its word baseline was recorded at {baseline.get('tag')}. {fix}")
    recorded = baseline.get("words") if isinstance(baseline.get("words"), dict) else {}
    for part in PSTACK_PARTS:
        was = recorded.get(part, 0)
        if parts.get(part, 0) > was:
            problems.append(f"pstack's {part.replace('_', ' ')} grew from {was} to {parts[part]} words. {fix}")
    return problems


def rebaseline(root: str, base_env: dict, today: str | None = None) -> dict:
    """Record pstack's measured words as its baseline. Refused when the vendored copy doesn't match its lock, so a
    baseline always describes a pinned release."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "install"))
    import pstack  # this checkout's vendoring code, applied to the repo at root
    try:
        ok, line = pstack.status(root)
    except (KeyError, TypeError, AttributeError) as e:  # a lock missing its fields
        ok, line = False, f"{LOCK} is malformed ({type(e).__name__}: {e}); re-vendor with bin/jetos pstack vendor TAG"
    if not ok:
        raise BudgetError(f"not re-baselined: {line}")
    lock = read_json(os.path.join(root, LOCK))
    parts, problems = measure_pstack(root, base_env)
    if problems:
        raise BudgetError("not re-baselined, because pstack couldn't be measured: " + "; ".join(problems))
    record = {"tag": lock.get("tag"), "tree_sha256": lock.get("tree_sha256"),
              "recorded": today or dt.date.today().isoformat(), "words": parts, "total": sum(parts.values()),
              "how": "bin/jetos budget rebaseline (check/budget.py); jetos check fails if any part grows"}
    with open(os.path.join(root, BASELINE), "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
        f.write("\n")
    return record


# ---- the measurement ----------------------------------------------------------------------------------

def measure(root: str, manifest: dict, base_env: dict, now_utc: dt.datetime | None = None) -> Budget:
    b = Budget()
    path = os.path.join(root, CLAUDE_MD)
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            b.claude_md = words(f.read())
    else:
        b.problems.append(f"{CLAUDE_MD} is missing; it is JetOS's one CLAUDE.md (ISA D8).")
    parts = plugin_descriptions(os.path.join(root, "plugin"))
    b.skills = parts["skills"] + parts["agents"]  # agent descriptions load every session too
    b.session_hooks, b.prompt_hooks, problems = measure_jetos_hooks(root, manifest, base_env, now_utc)
    b.problems += problems
    if b.jetos > JETOS_LIMIT:
        b.problems.append(f"JetOS loads {b.jetos} words before the first prompt, over its {JETOS_LIMIT}: "
                          f"{breakdown_session(b)}. Cut prose, or move a rule into a check.")
    if b.per_prompt > PROMPT_LIMIT:
        b.problems.append(f"JetOS can add {b.per_prompt} words to a prompt, over its {PROMPT_LIMIT}: "
                          + ", ".join(f"{n} {w}" for n, w in b.prompt_hooks.items()) + ".")
    b.pstack, problems = measure_pstack(root, base_env)
    b.problems += problems
    try:
        b.baseline = read_json(os.path.join(root, BASELINE))
    except (OSError, ValueError):
        b.baseline = None
    if b.baseline is not None and not isinstance(b.baseline, dict):
        b.baseline = None
    b.problems += baseline_problems(root, b.pstack, b.baseline)
    return b


def breakdown_session(b: Budget) -> str:
    return (f"CLAUDE.md {b.claude_md}, skill descriptions {b.skills}, SessionStart "
            + " + ".join(f"{n} {w}" for n, w in b.session_hooks.items()))


def summary(b: Budget) -> str:
    base = b.baseline.get("total") if b.baseline else None
    return (f"JetOS {b.jetos} of {JETOS_LIMIT} words before the first prompt (CLAUDE.md {b.claude_md}, skills "
            f"{b.skills}, SessionStart {b.session_start}); per prompt {b.per_prompt} of {PROMPT_LIMIT}; "
            f"pstack {b.pstack_total} (baseline {base if base is not None else 'none'})")


def report(b: Budget) -> list[str]:
    lines = [f"JetOS before the first prompt: {b.jetos} of {JETOS_LIMIT} words",
             f"  {CLAUDE_MD:<34}{b.claude_md:>6}",
             f"  {'skill and agent descriptions':<34}{b.skills:>6}"]
    lines += [f"  {'SessionStart hooks/' + n:<34}{w:>6}" for n, w in b.session_hooks.items()]
    lines += [f"JetOS per prompt, worst case: {b.per_prompt} of {PROMPT_LIMIT} words"]
    lines += [f"  {'hooks/' + n:<34}{w:>6}" for n, w in b.prompt_hooks.items()]
    base = (b.baseline or {}).get("words") or {}
    lines += [f"pstack (vendor/open-pstack): {b.pstack_total} words, baseline "
              f"{(b.baseline or {}).get('total', 'none')} at {(b.baseline or {}).get('tag', 'none')}"]
    lines += [f"  {part.replace('_', ' '):<34}{b.pstack.get(part, 0):>6}   baseline {base.get(part, '-')}"
              for part in PSTACK_PARTS]
    return lines


def main(argv, root: str, manifest: dict, base_env: dict, out=sys.stdout) -> int:
    if argv == ["rebaseline"]:
        try:
            record = rebaseline(root, base_env)
        except BudgetError as e:
            print(str(e), file=out)
            return 1
        print(f"pstack baseline recorded at {record['tag']}: {record['total']} words "
              f"({', '.join(f'{k} {v}' for k, v in record['words'].items())}). Commit {BASELINE}.", file=out)
        return 0
    if argv:
        print("usage: bin/jetos budget [rebaseline]", file=out)
        return 2
    b = measure(root, manifest, base_env)
    for line in report(b) + b.problems:
        print(line, file=out)
    return 0 if not b.problems else 1
