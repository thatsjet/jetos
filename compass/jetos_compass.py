"""`bin/jetos compass`: Compass, the user's record of their general state of life, replacing LifeOS's TELOS (ISA D11,
ISC-36 to ISC-38). Python standard library only, and no network, ever.

    bin/jetos compass show                                 everything, compact
    bin/jetos compass due [--json] [--as-of YYYY-MM-DD]    goals and areas past their cadence, most overdue first
    bin/jetos compass checkin ITEM STATUS NOTE...          add a check-in (STATUS: on-track|at-risk|off-track|done)
    bin/jetos compass log SHORTHAND...                     add a quick state log, e.g. E4 M3 W
    bin/jetos compass seed --from-telos PATH [--out FILE]  a DRAFT compass.md from a LifeOS TELOS.md (telos_seed.py)
    bin/jetos compass trim ITEM keep|drop                  decide one seeded item; `trim --pending` lists the undecided

$JETOS_COMPASS_DIR (default ~/.config/jetos/compass) is the user's data, which dotfiles owns and never this repo (D1):
  compass.md      the record below; the user edits it by hand, and only seed and trim ever write it
  checkins.jsonl  {ts, item, status, note} per check-in; item is a goal id or an area name
  state.jsonl     {ts, raw, values} per quick state log; hooks/compass_log.py writes it when a prompt is shorthand
  trim.jsonl      {ts, item, kind, decision, line} per keep or drop while trimming the seed
  config.toml     optional shorthand letters, e.g. `[shorthand]` then `H = { name = "health", min = 1, max = 5 }`
                  (min and max make a scale; without them the letter is a flag, so a bare `W` means done)

compass.md is strict on purpose. A line that doesn't fit is reported with its line number and the fix; nothing
is guessed, because a guessed goal is worse than a refused one. The shape:

    ---
    format: jetos-compass-1
    ---
    # Compass
    ## Mission            free text
    ## Beliefs            `- one belief per bullet`
    ## Goals              `- **G0** · active · every 14d · text`  (status: active, paused, done, dropped)
    ## Areas              `- **Faith** · every 30d · where it stands now`  (the state may be blank)

A trailing ` · pending` marks an item the seed wrote and the user hasn't kept or dropped yet. Beliefs have no id in the
file, so they are named `belief:` plus six hex characters of their text, which stays put when another line goes.
An item comes due when its cadence has run out since its last check-in (on the day itself); one never checked in
is the most overdue of all. Only active goals come due; areas always can. Check-ins are keyed by name, so renaming
an area or goal id starts its history over.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # telos_seed sits beside this file

try:
    import tomllib
except ImportError:  # Python before 3.11: a config.toml then can't be read, and saying so is the fix
    tomllib = None

FORMAT = "jetos-compass-1"
SECTIONS = ("Mission", "Beliefs", "Goals", "Areas")
GOAL_STATUSES = ("active", "paused", "done", "dropped")
CHECKIN_STATUSES = ("on-track", "at-risk", "off-track", "done")
DEFAULT_GOAL_CADENCE, DEFAULT_AREA_CADENCE = 14, 30
# letter -> (name, (min, max)) for a scale, or (name, None) for a flag that a bare letter sets.
DEFAULT_LETTERS = {"E": ("energy", (1, 5)), "M": ("mood", (1, 5)), "S": ("sleep", (1, 5)), "W": ("workout", None)}

GOAL_ID = re.compile(r"[A-Z]+[0-9]+")
LETTER_KEY = re.compile(r"[A-Z]{1,3}")
ITEM_LINE = re.compile(r"- \*\*(?P<head>[^*]*)\*\*(?P<rest>.*)")
SEPARATOR = re.compile(r"\s+·\s+")
PENDING = re.compile(r"\s+·\s+pending\s*$")
CADENCE = re.compile(r"every (\d+)d")
H1, H2 = re.compile(r"#\s"), re.compile(r"##\s+(.*?)\s*$")
TOKEN = re.compile(r"([A-Za-z]+)(\d*)")
GOAL_EXAMPLE = "- **G1** · active · every 14d · what done looks like"
AREA_EXAMPLE = "- **Health** · every 30d · where it stands now"


class CompassError(Exception):
    """A problem the user can fix; the CLI prints it and exits 1."""


class ConfigError(CompassError):
    """config.toml can't be used. The hook tells Claude instead of silently dropping a log."""


# ---- paths --------------------------------------------------------------------------------------------

def compass_dir() -> str:
    if os.environ.get("JETOS_COMPASS_DIR"):
        return os.environ["JETOS_COMPASS_DIR"]
    base = os.environ.get("JETOS_CONFIG_DIR") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "jetos")
    return os.path.join(base, "compass")


def compass_path() -> str:
    return os.path.join(compass_dir(), "compass.md")


def data_path(name: str) -> str:
    return os.path.join(compass_dir(), name)


# ---- the record ---------------------------------------------------------------------------------------

@dataclass
class Goal:
    id: str
    status: str
    cadence: int
    text: str
    pending: bool
    line: int  # 1-based line number in compass.md

    kind = "goal"

    @property
    def key(self) -> str:
        return self.id


@dataclass
class Area:
    name: str
    cadence: int
    state: str
    pending: bool
    line: int

    kind = "area"

    @property
    def key(self) -> str:
        return self.name


@dataclass
class Belief:
    text: str
    pending: bool
    line: int

    kind = "belief"

    @property
    def key(self) -> str:
        return belief_ref(self.text)


@dataclass
class Compass:
    lines: list
    mission: str = ""
    beliefs: list = field(default_factory=list)
    goals: list = field(default_factory=list)
    areas: list = field(default_factory=list)
    problems: list = field(default_factory=list)

    def items(self) -> list:
        """Every trimmable item in file order."""
        return sorted([*self.beliefs, *self.goals, *self.areas], key=lambda i: i.line)


def belief_ref(text: str) -> str:
    return "belief:" + hashlib.sha1(" ".join(text.split()).casefold().encode()).hexdigest()[:6]


def _cadence(raw: str, n: int, problems: list):
    m = CADENCE.fullmatch(raw.strip())
    if not m or int(m.group(1)) < 1:
        problems.append(f'line {n}: cadence "{raw.strip()}" must be `every Nd` with N at least 1, e.g. every 14d.')
        return None
    return int(m.group(1))


def _split(rest: str) -> tuple:
    """(fields, pending) from what follows `**head**`. A trailing ` · ` with nothing after it is ignored."""
    pending = bool(PENDING.search(rest))
    rest = PENDING.sub("", rest)
    rest = re.sub(r"\s*·\s*$", "", rest)
    if not re.match(r"\s+·\s+", rest):
        return None, pending
    return SEPARATOR.split(rest.strip()[1:].strip()), pending


def _goal(line: str, n: int, problems: list):
    m = ITEM_LINE.fullmatch(line.rstrip())
    fields, pending = _split(m.group("rest")) if m else (None, False)
    if not m or fields is None or len(fields) < 3:
        problems.append(f"line {n}: a goal is `{GOAL_EXAMPLE}`; this line has {_shape(line)}.")
        return None
    gid, status, cadence_raw, text = m.group("head").strip(), fields[0], fields[1], " · ".join(fields[2:]).strip()
    ok = True
    if not GOAL_ID.fullmatch(gid):
        problems.append(f'line {n}: goal id "{gid}" must be capital letters then digits, like G1 or O2.')
        ok = False
    if status not in GOAL_STATUSES:
        problems.append(f'line {n}: status "{status}" must be one of {", ".join(GOAL_STATUSES)}.')
        ok = False
    cadence = _cadence(cadence_raw, n, problems)
    if not text:
        problems.append(f"line {n}: goal {gid} has no text. Say what done looks like after the cadence.")
        ok = False
    return Goal(gid, status, cadence, text, pending, n) if ok and cadence else None


def _area(line: str, n: int, problems: list):
    m = ITEM_LINE.fullmatch(line.rstrip())
    rest = m.group("rest") if m else ""
    fields, pending = _split(rest) if m else (None, False)
    if not m or not fields:
        problems.append(f"line {n}: an area is `{AREA_EXAMPLE}`; this line has {_shape(line)}.")
        return None
    name = m.group("head").strip()
    if not name or "·" in name:
        problems.append(f'line {n}: area name "{name}" must be plain words between the ** marks.')
        return None
    cadence = _cadence(fields[0], n, problems)
    return Area(name, cadence, " · ".join(fields[1:]).strip(), pending, n) if cadence else None


def _belief(line: str, n: int, problems: list):
    text = line.rstrip()
    if not text.startswith("- ") or not text[2:].strip():
        problems.append(f"line {n}: in Beliefs, each belief is one bullet, `- the belief`; this line has "
                        f"{_shape(line)}.")
        return None
    pending = bool(PENDING.search(text))
    return Belief(PENDING.sub("", text)[2:].strip(), pending, n)


def _shape(line: str) -> str:
    shown = line.strip()
    return f'"{shown[:60]}{"…" if len(shown) > 60 else ""}"'


def parse(text: str) -> Compass:
    """The record and every problem in it. Problems name the line and the fix; parse never raises."""
    lines = text.replace("\r\n", "\n").split("\n")
    c = Compass(lines)
    problems = c.problems
    start = 0
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end is None:
            problems.append("line 1: the frontmatter never closes. Add a `---` line after `format: jetos-compass-1`.")
            return c
        declared = [ln.split(":", 1)[1].strip() for ln in lines[1:end] if ln.startswith("format:")]
        if declared != [FORMAT]:
            got = f'"{declared[0]}"' if declared else "no format"
            problems.append(f"line 2: the frontmatter declares {got}; this JetOS reads `format: {FORMAT}`.")
        start = end + 1
    else:
        problems.append(f"line 1: compass.md must start with frontmatter: `---`, `format: {FORMAT}`, `---`.")
    section, seen, mission = None, set(), []
    parsers = {"Beliefs": (_belief, c.beliefs), "Goals": (_goal, c.goals), "Areas": (_area, c.areas)}
    for i in range(start, len(lines)):
        n, line = i + 1, lines[i]
        heading = H2.fullmatch(line)
        if heading:
            name = heading.group(1).strip().title()
            if name not in SECTIONS:
                problems.append(f'line {n}: "## {heading.group(1)}" isn\'t a Compass section. Use '
                                f"{', '.join('## ' + s for s in SECTIONS)}.")
                section = "unknown"
            elif name in seen:
                problems.append(f"line {n}: ## {name} appears twice. Merge them into one section.")
                section = "unknown"
            else:
                seen.add(name)
                section = name
            continue
        if section == "Mission":
            mission.append(line)
        elif not line.strip() or section == "unknown":
            continue
        elif section is None:
            if not H1.match(line):
                problems.append(f"line {n}: text before the first section. Move it under ## Mission or delete it.")
        else:
            parse_line, into = parsers[section]
            item = parse_line(line, n, problems)
            if item is not None:
                into.append(item)
    for name in SECTIONS:
        if name not in seen:
            problems.append(f"compass.md has no ## {name} section. Add the heading, even with nothing under it.")
    c.mission = "\n".join(mission).strip()
    _duplicates(c)
    return c


def _duplicates(c: Compass) -> None:
    seen: dict = {}
    for item in [*c.goals, *c.areas, *c.beliefs]:
        folded = item.key.casefold()
        if folded in seen:
            first = seen[folded]
            what = "the same text" if item.kind == "belief" else f'the name "{item.key}"'
            c.problems.append(f"line {item.line}: {item.kind} has {what}, already used by the {first.kind} on line "
                              f"{first.line}. Names must be unique; rename or delete one.")
        else:
            seen[folded] = item


def load(path: str | None = None) -> Compass:
    """compass.md, parsed. Raises CompassError when it's missing or has any problem, listing them all."""
    path = path or compass_path()
    if not os.path.exists(path):
        raise CompassError(f"no compass at {path}. Seed one: bin/jetos compass seed --from-telos PATH/TELOS.md")
    try:
        with open(path, encoding="utf-8") as f:
            c = parse(f.read())
    except UnicodeDecodeError as e:
        raise CompassError(f"{path} isn't UTF-8 text ({e}). Re-save it as UTF-8.") from None
    if c.problems:
        raise CompassError(f"{path} has {len(c.problems)} problem(s); fix them and run again:\n  "
                           + "\n  ".join(c.problems))
    return c


def find(c: Compass, item: str, kinds=("goal", "area", "belief")):
    """The goal, area or belief that `item` names (case-insensitive), or None."""
    folded = item.strip().casefold()
    for candidate in [*c.goals, *c.areas, *c.beliefs]:
        if candidate.kind in kinds and candidate.key.casefold() == folded:
            return candidate
    return None


# ---- check-ins and due --------------------------------------------------------------------------------

def now() -> dt.datetime:
    """The one real clock, local time with its offset. Tests patch this."""
    return dt.datetime.now().astimezone()


def timestamp() -> str:
    return now().isoformat(timespec="seconds")


def today() -> str:
    return now().date().isoformat()


def append_row(name: str, row: dict) -> str:
    path = data_path(name)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    return path


def read_rows(name: str, required: tuple) -> list:
    """Rows of a .jsonl file in the compass folder. A row that isn't an object with the required string fields is
    an error naming its line: a silently skipped check-in would make an item look more overdue than it is."""
    path = data_path(name)
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in required):
                raise CompassError(f"{path} line {n} isn't a JSON object with {', '.join(required)}. "
                                   "Fix or delete that line.")
            rows.append(row)
    return rows


def last_checkins() -> dict:
    """casefolded item -> the date (YYYY-MM-DD) of its latest check-in."""
    latest: dict = {}
    for row in read_rows("checkins.jsonl", ("ts", "item", "status")):
        day = row["ts"][:10]
        try:
            dt.date.fromisoformat(day)
        except ValueError:
            raise CompassError(f'{data_path("checkins.jsonl")}: ts "{row["ts"]}" doesn\'t start with a '
                               "YYYY-MM-DD date. Fix that row.") from None
        key = row["item"].casefold()
        latest[key] = max(latest.get(key, day), day)
    return latest


def due(c: Compass, as_of: str, latest: dict) -> list:
    """Active goals and all areas whose cadence has run out by as_of, most overdue first: never-checked items
    lead (in file order), then by days past the cadence. Each is {item, kind, text, cadence_days, last_checkin,
    days_overdue}; last_checkin and days_overdue are None when it was never checked in."""
    found = []
    for item in sorted([g for g in c.goals if g.status == "active"] + c.areas, key=lambda i: i.line):
        last = latest.get(item.key.casefold())
        if last is None:
            overdue = None
        else:
            overdue = (dt.date.fromisoformat(as_of) - dt.date.fromisoformat(last)).days - item.cadence
            if overdue < 0:
                continue
        found.append({"item": item.key, "kind": item.kind, "text": item.text if item.kind == "goal" else item.state,
                      "cadence_days": item.cadence, "last_checkin": last, "days_overdue": overdue, "line": item.line})
    found.sort(key=lambda d: (d["days_overdue"] is not None, -(d["days_overdue"] or 0), d["line"]))
    for d in found:
        del d["line"]
    return found


def due_line(d: dict) -> str:
    last = "never" if d["last_checkin"] is None else f"{d['last_checkin']}, {d['days_overdue']}d past cadence"
    text = f" · {d['text']}" if d["text"] else ""
    return f"**{d['item']}** ({d['kind']}){text} · every {d['cadence_days']}d · last check-in {last}"


def brief_lines(as_of: str) -> list:
    """Ram's brief section (ISC-37): nothing when there's no compass.md or nothing is due, else the single most
    overdue item with the command that checks it in. One item, never a list: LifeOS's standing "TELOS review
    overdue" nag on every prompt was ignored for five months. A compass that can't be read says so in one line
    instead of going quiet, because silence would look like nothing is due."""
    if not os.path.exists(compass_path()):
        return []
    try:
        found = due(load(), as_of, last_checkins())
    except (CompassError, OSError, UnicodeDecodeError) as e:
        first = str(e).splitlines()[0]
        return ["## Compass", "", f"- ⚠ No check-in today: {first} See `bin/jetos compass show`."]
    if not found:
        return []
    top = found[0]
    return ["## Compass", "", f"- {due_line(top)}",
            f"  - check in: `bin/jetos compass checkin {shlex.quote(top['item'])} STATUS NOTE` "
            f"(STATUS: {'|'.join(CHECKIN_STATUSES)})"]


def checkin(item: str, status: str, note: str) -> dict:
    c = load()
    target = find(c, item, kinds=("goal", "area"))
    if target is None:
        names = [g.id for g in c.goals] + [a.name for a in c.areas]
        raise CompassError(f'"{item}" isn\'t a goal id or area name. Valid: {", ".join(names) or "(none yet)"}.')
    if status not in CHECKIN_STATUSES:
        raise CompassError(f'status "{status}" must be one of {", ".join(CHECKIN_STATUSES)}.')
    if not note.strip():
        raise CompassError("a check-in needs a note: one line on where it stands.")
    row = {"ts": timestamp(), "item": target.key, "status": status, "note": note.strip()}
    append_row("checkins.jsonl", row)
    return row


# ---- quick state log ----------------------------------------------------------------------------------

def load_letters(path: str | None = None) -> dict:
    """The shorthand letters: the defaults, with config.toml's [shorthand] table added or overriding."""
    path = path or data_path("config.toml")
    letters = dict(DEFAULT_LETTERS)
    if not os.path.exists(path):
        return letters
    if tomllib is None:
        raise ConfigError(f"{path} needs Python 3.11 or later to read (tomllib). Upgrade python3 or remove the file.")
    try:
        with open(path, "rb") as f:
            table = tomllib.load(f)
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path} isn't valid TOML ({e}). Fix it.") from None
    extra = table.get("shorthand", {})
    if not isinstance(extra, dict):
        raise ConfigError(f"{path}: [shorthand] must be a table of letters, e.g. H = {{ name = \"health\" }}.")
    for key, spec in extra.items():
        if not LETTER_KEY.fullmatch(key):
            raise ConfigError(f'{path}: shorthand key "{key}" must be 1 to 3 capital letters.')
        if not isinstance(spec, dict) or not isinstance(spec.get("name"), str) or not spec["name"].strip():
            raise ConfigError(f'{path}: shorthand {key} needs a name, '
                              f'e.g. {key} = {{ name = "focus", min = 1, max = 5 }}.')
        low, high = spec.get("min"), spec.get("max")
        if low is None and high is None:
            letters[key] = (spec["name"].strip(), None)
        elif isinstance(low, int) and isinstance(high, int) and not isinstance(low, bool) and low <= high:
            letters[key] = (spec["name"].strip(), (low, high))
        else:
            raise ConfigError(f"{path}: shorthand {key} needs both min and max as whole numbers with min <= max, "
                              "or neither (a flag).")
    return letters


def parse_shorthand(text: str, letters: dict) -> list:
    """[(letter, name, value)] for text that is entirely shorthand, e.g. "E4 m3 W". value is an int for a scale
    and True for a flag. Raises CompassError naming the first token that doesn't fit, and why."""
    tokens = text.split()
    if not tokens:
        raise CompassError("nothing to log. Shorthand looks like: E4 M3 W")
    found, used = [], set()
    valid = ", ".join(f"{k} ({n}{f' {r[0]}-{r[1]}' if r else ''})" for k, (n, r) in sorted(letters.items()))
    for token in tokens:
        m = TOKEN.fullmatch(token)
        key = m.group(1).upper() if m else None
        if key not in letters:
            raise CompassError(f'"{token}" isn\'t shorthand. Letters: {valid}.')
        name, scale = letters[key]
        if key in used:
            raise CompassError(f"{key} appears twice. Log each letter once.")
        used.add(key)
        digits = m.group(2)
        if scale is None:
            if digits:
                raise CompassError(f'{key} ({name}) takes no number: a bare {key} means done.')
            found.append((key, name, True))
            continue
        if not digits:
            raise CompassError(f"{key} ({name}) needs a number from {scale[0]} to {scale[1]}, e.g. {key}{scale[1]}.")
        value = int(digits)
        if not scale[0] <= value <= scale[1]:
            raise CompassError(f"{key}{value}: {name} runs from {scale[0]} to {scale[1]}.")
        found.append((key, name, value))
    return found


def describe(found: list) -> str:
    return ", ".join(f"{name} done" if value is True else f"{name} {value}" for _, name, value in found)


def record_state(text: str, found: list) -> dict:
    """Append one quick state log (already parsed by parse_shorthand) to state.jsonl."""
    row = {"ts": timestamp(), "raw": " ".join(text.split()), "values": {name: value for _, name, value in found}}
    append_row("state.jsonl", row)
    return row


# ---- trim ---------------------------------------------------------------------------------------------

def atomic_write(path: str, text: str) -> None:
    """Write via a temp file in the same folder and a rename, so a crash never leaves half a compass."""
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".tmp-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def trim(item: str, decision: str) -> dict:
    """keep clears an item's pending mark; drop deletes its line. Every decision goes to trim.jsonl. The rest of
    compass.md is left byte for byte as it was, and the result must still parse before it's written."""
    if decision not in ("keep", "drop"):
        raise CompassError(f'decision "{decision}" must be keep or drop.')
    path = compass_path()
    c = load(path)
    target = find(c, item)
    if target is None:
        names = [i.key for i in c.items()]
        raise CompassError(f'"{item}" isn\'t in compass.md. Items: {", ".join(names) or "(none)"}.')
    if decision == "keep" and not target.pending:
        raise CompassError(f"{target.key} is already kept (it isn't pending). Nothing to do.")
    lines = list(c.lines)
    original = lines[target.line - 1]
    if decision == "keep":
        lines[target.line - 1] = PENDING.sub("", original)
    else:
        del lines[target.line - 1]
    updated = parse("\n".join(lines))
    if updated.problems:  # an invariant: trim never turns a valid compass into an invalid one
        raise CompassError(f"trimming {target.key} would break compass.md ({updated.problems[0]}); nothing written.")
    atomic_write(path, "\n".join(lines))
    row = {"ts": timestamp(), "item": target.key, "kind": target.kind, "decision": decision, "line": original.strip()}
    append_row("trim.jsonl", row)
    return row


def pending_lines(c: Compass) -> list:
    out = []
    for item in c.items():
        if not item.pending:
            continue
        if item.kind == "goal":
            out.append(f"{item.key} · goal · {item.status} · every {item.cadence}d · {item.text}")
        elif item.kind == "area":
            out.append(f"{item.key} · area · every {item.cadence}d · {item.state or '(no current state yet)'}")
        else:
            out.append(f"{item.key} · belief · {item.text}")
    return out


# ---- show ---------------------------------------------------------------------------------------------

def show(c: Compass, latest: dict, states: list) -> list:
    def last(key):
        return latest.get(key.casefold(), "never")

    mission = " ".join(c.mission.split())
    lines = [f"Compass ({compass_path()})", "", f"Mission: {mission or '(empty)'}", "", f"Beliefs ({len(c.beliefs)})"]
    lines += [f"- {b.text}{' · pending' if b.pending else ''}" for b in c.beliefs] or ["- (none)"]
    lines += ["", f"Goals ({len(c.goals)})"]
    lines += [f"- {g.id} · {g.status} · every {g.cadence}d · last {last(g.id)} · {g.text}"
              f"{' · pending' if g.pending else ''}" for g in c.goals] or ["- (none)"]
    lines += ["", f"Areas ({len(c.areas)})"]
    lines += [f"- {a.name} · every {a.cadence}d · last {last(a.name)} · {a.state or '(no current state yet)'}"
              f"{' · pending' if a.pending else ''}" for a in c.areas] or ["- (none)"]
    lines.append("")
    if states:
        logged = states[-1].get("values")
        logged = logged if isinstance(logged, dict) else {}
        values = ", ".join(f"{k} done" if v is True else f"{k} {v}" for k, v in logged.items()) or "(no values)"
        lines.append(f"Latest state: {states[-1]['ts'][:16].replace('T', ' ')} · {values}")
    else:
        lines.append("Latest state: none logged yet (type shorthand like E4 M3 W as a whole prompt)")
    waiting = sum(1 for i in c.items() if i.pending)
    if waiting:
        lines.append(f"Trim: {waiting} item(s) pending. List them: bin/jetos compass trim --pending")
    return lines


# ---- cli ----------------------------------------------------------------------------------------------

def _take(args: list, flag: str, with_value: bool):
    """Remove --flag (and its value) from args. Returns the value, True for a bare flag, or None when absent."""
    if flag not in args:
        return None
    i = args.index(flag)
    if not with_value:
        del args[i]
        return True
    if i + 1 >= len(args) or args[i + 1].startswith("--"):
        raise CompassError(f"{flag} needs a value.")
    value = args[i + 1]
    del args[i:i + 2]
    return value


def _as_of(args: list) -> str:
    raw = _take(args, "--as-of", True)
    if raw is None:
        return today()
    try:
        dt.date.fromisoformat(raw)
    except ValueError:
        raise CompassError(f'--as-of must be YYYY-MM-DD, got "{raw}".') from None
    return raw


def _no_extra(args: list, usage: str) -> None:
    if args:
        raise CompassError(f"unexpected {' '.join(args)!r}. Usage: {usage}")


def run(argv: list, out, err) -> int:
    args = list(argv)
    verb = args.pop(0) if args else None
    if verb == "show":
        _no_extra(args, "bin/jetos compass show")
        c = load()
        states = read_rows("state.jsonl", ("ts",))
        print("\n".join(show(c, last_checkins(), states)), file=out)
    elif verb == "due":
        as_json = bool(_take(args, "--json", False))
        as_of = _as_of(args)
        _no_extra(args, "bin/jetos compass due [--json] [--as-of YYYY-MM-DD]")
        found = due(load(), as_of, last_checkins())
        if as_json:
            print(json.dumps({"as_of": as_of, "due": found}, ensure_ascii=False, indent=2), file=out)
        else:
            print("\n".join(f"- {due_line(d)}" for d in found) or f"Nothing due as of {as_of}.", file=out)
    elif verb == "checkin":
        if len(args) < 3:
            raise CompassError("usage: bin/jetos compass checkin ITEM STATUS NOTE "
                               f"(STATUS: {'|'.join(CHECKIN_STATUSES)})")
        row = checkin(args[0], args[1], " ".join(args[2:]))
        print(f"checked in {row['item']}: {row['status']} · {row['note']}", file=out)
    elif verb == "log":
        text = " ".join(args)
        found = parse_shorthand(text, load_letters())
        row = record_state(text, found)
        print(f"logged {describe(found)} at {row['ts']}", file=out)
    elif verb == "seed":
        import telos_seed
        source = _take(args, "--from-telos", True)
        target = _take(args, "--out", True)
        _no_extra(args, "bin/jetos compass seed --from-telos PATH [--out FILE]")
        if not source:
            raise CompassError("usage: bin/jetos compass seed --from-telos PATH/TELOS.md [--out FILE]")
        summary, warnings = telos_seed.seed(source, target)
        for warning in warnings:
            print(f"compass seed: {warning}", file=err)
        print(summary, file=out)
    elif verb == "trim":
        if _take(args, "--pending", False):
            _no_extra(args, "bin/jetos compass trim --pending")
            print("\n".join(pending_lines(load())) or "Nothing pending: every item is decided.", file=out)
        elif len(args) == 2:
            row = trim(args[0], args[1])
            print(f"{row['decision']} {row['item']} ({row['kind']})", file=out)
        else:
            raise CompassError("usage: bin/jetos compass trim ITEM keep|drop, or bin/jetos compass trim --pending")
    elif verb in ("help", "--help"):
        print(__doc__.split("\n\n")[1], file=out)
    else:
        print(__doc__.split("\n\n")[1], file=err)
        return 2
    return 0


def main(argv, out=None, err=None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    try:
        return run(argv, out, err)
    except CompassError as e:
        print(f"compass: {e}", file=err)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
