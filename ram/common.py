"""What Ram's engines share: paths, config, calendar-safe date math, atomic writes and the flag parser (ISA ISC-32).

Ported from LifeOS's TOOLS/lib/cos-shared.ts. Python standard library only, and no network, ever: calendar
and mail arrive as JSON files that the session wrote from the Claude connectors.

    $JETOS_RAM_DIR (default ~/.config/jetos/ram)   the user's data, which dotfiles owns and never this repo (D1)
      config.toml          timezone, quiet hours, brief_ready_by; optional, defaults below
      TriageDoctrine.md    the mail rules (triage.py)
      ledger.json          the commitments ledger (ledger.py)
      PunchList.md         the punch list the brief excerpts (brief.py)
    $JETOS_STATE_DIR/ram (default ~/.local/state/jetos/ram)   runtime state, rebuilt as Ram works
      triage/<date>.jsonl, metrics.jsonl, brief-<date>.md, delivery.json, engagement.jsonl
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile

try:
    import tomllib
except ImportError:  # Python before 3.11: config.toml is then ignored and the defaults apply
    tomllib = None

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python before 3.9 isn't supported by JetOS
    ZoneInfo = None

DEFAULT_TIMEZONE = "America/Los_Angeles"
DEFAULT_CONFIG = {"timezone": DEFAULT_TIMEZONE, "quiet_start": "21:30", "quiet_end": "06:30",
                  "brief_ready_by": "06:30"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
MONTH_DAY = re.compile(r"(\d{2})-(\d{2})")


class RamError(Exception):
    """A problem the user can fix; the CLI prints it and exits 1."""


# ---- paths --------------------------------------------------------------------------------------------

def ram_dir() -> str:
    if os.environ.get("JETOS_RAM_DIR"):
        return os.environ["JETOS_RAM_DIR"]
    base = os.environ.get("JETOS_CONFIG_DIR") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "jetos")
    return os.path.join(base, "ram")


def state_dir() -> str:
    base = os.environ.get("JETOS_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "jetos")
    return os.path.join(base, "ram")


def config_path() -> str:
    return os.path.join(ram_dir(), "config.toml")


# ---- config -------------------------------------------------------------------------------------------

def valid_timezone(name: str) -> bool:
    if ZoneInfo is None or not isinstance(name, str) or not name:
        return False
    try:
        ZoneInfo(name)
        return True
    except Exception:  # ZoneInfoNotFoundError, ValueError for a malformed key
        return False


def _clock(value, warnings: list, label: str):
    """'HH:MM' normalized to two-digit hours, or None (with a warning) when it isn't a clock time."""
    if value is None:
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip()) if isinstance(value, str) else None
    if not m:
        warnings.append(f'config.toml: {label} "{value}" is not HH:MM, so the default is used')
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        warnings.append(f'config.toml: {label} "{value}" is out of range, so the default is used')
        return None
    return f"{hour:02d}:{minute:02d}"


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def load_config(path: str | None = None) -> dict:
    """config.toml, read tolerantly. Keys may sit at the top or under [cos] (LifeOS's file works unchanged),
    and quiet hours may be `quiet = "21:30-06:30"`, a `quiet_hours = {start, end}` table, or the
    `quiet_hours_start` / `quiet_hours_end` pair. A missing or bad value falls back to its default with a
    warning; a bad file never raises. Returns the values plus `source` and `warnings`."""
    path = path or config_path()
    warnings: list = []
    if not os.path.exists(path):
        return {**DEFAULT_CONFIG, "source": "defaults", "warnings": warnings}
    try:
        if tomllib is None:
            raise ValueError("this Python has no tomllib (needs 3.11 or later)")
        with open(path, "rb") as f:
            table = tomllib.load(f)
    except Exception as e:
        warnings.append(f"config.toml: unreadable ({e}), so the defaults are used. Fix {path}.")
        return {**DEFAULT_CONFIG, "source": "defaults", "warnings": warnings}

    scoped = table.get("cos") if isinstance(table.get("cos"), dict) else {}

    def pick(*keys):
        for key in keys:
            if scoped.get(key) is not None:
                return scoped[key]
            if table.get(key) is not None:
                return table[key]
        return None

    timezone = _text(pick("timezone", "tz", "time_zone")) or DEFAULT_TIMEZONE
    if not valid_timezone(timezone):
        warnings.append(f'config.toml: timezone "{timezone}" is not an IANA zone, so the default is used')
        timezone = DEFAULT_TIMEZONE

    start = end = None
    quiet = pick("quiet", "quiet_hours")
    if _text(quiet):
        parts = re.split(r"\s*[-–—]\s*", quiet.strip())
        if len(parts) == 2:
            start = _clock(parts[0], warnings, "quiet start")
            end = _clock(parts[1], warnings, "quiet end")
        else:
            warnings.append(f'config.toml: quiet "{quiet}" is not "HH:MM-HH:MM", so the defaults are used')
    elif isinstance(quiet, dict):
        start = _clock(_text(quiet.get("start")), warnings, "quiet.start")
        end = _clock(_text(quiet.get("end")), warnings, "quiet.end")
    if start is None:
        start = _clock(_text(pick("quiet_hours_start", "quiet_start")), warnings, "quiet_hours_start")
    if end is None:
        end = _clock(_text(pick("quiet_hours_end", "quiet_end")), warnings, "quiet_hours_end")
    ready = _clock(_text(pick("brief_ready_by", "briefReadyBy")), warnings, "brief_ready_by")
    return {"timezone": timezone, "quiet_start": start or DEFAULT_CONFIG["quiet_start"],
            "quiet_end": end or DEFAULT_CONFIG["quiet_end"],
            "brief_ready_by": ready or DEFAULT_CONFIG["brief_ready_by"], "source": "config.toml",
            "warnings": warnings}


# ---- dates --------------------------------------------------------------------------------------------
# Plain YYYY-MM-DD arithmetic. The only places a real clock is read are now_in() and today_in(), and --as-of
# bypasses both, so a fixture run always gives the same answer.

def is_iso_date(value) -> bool:
    if not isinstance(value, str) or not ISO_DATE.fullmatch(value):
        return False
    try:
        dt.date.fromisoformat(value)
        return True
    except ValueError:
        return False


def is_month_day(value) -> bool:
    m = MONTH_DAY.fullmatch(value) if isinstance(value, str) else None
    if not m:
        return False
    month, day = int(m.group(1)), int(m.group(2))
    if not 1 <= month <= 12 or day < 1:
        return False
    return day <= _days_in_month(2024, month)  # 02-29 is a real annual date; expansion clamps it


def _days_in_month(year: int, month: int) -> int:
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    return (nxt - dt.timedelta(days=1)).day


def add_days(iso: str, days: int) -> str:
    return (dt.date.fromisoformat(iso) + dt.timedelta(days=days)).isoformat()


def days_between(start: str, end: str) -> int:
    """Whole days from start to end; negative when end is earlier."""
    return (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days


def next_annual(month_day: str, as_of: str) -> str:
    """The next MM-DD on or after as_of. 02-29 becomes 02-28 in other years, so the rule never vanishes."""
    month, day = int(month_day[:2]), int(month_day[3:])
    year = int(as_of[:4])
    candidate = _clamped(year, month, day)
    return candidate if candidate >= as_of else _clamped(year + 1, month, day)


def _clamped(year: int, month: int, day: int) -> str:
    return dt.date(year, month, min(day, _days_in_month(year, month))).isoformat()


def relative_days(days: int) -> str:
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    return f"in {days} days" if days > 0 else f"{abs(days)} days ago"


def weekday_of(iso: str) -> str:
    return WEEKDAYS[dt.date.fromisoformat(iso).weekday()]


def zone(name: str):
    return ZoneInfo(name if valid_timezone(name) else DEFAULT_TIMEZONE)


def now_utc() -> dt.datetime:
    """The one real clock. Tests patch this."""
    return dt.datetime.now(dt.timezone.utc)


def today_in(timezone: str) -> str:
    return now_utc().astimezone(zone(timezone)).date().isoformat()


def now_in(timezone: str) -> str:
    """Wall-clock time in the zone, e.g. '2026-08-25 06:12 PDT'."""
    return now_utc().astimezone(zone(timezone)).strftime("%Y-%m-%d %H:%M %Z")


def minutes_in(timezone: str, at: dt.datetime | None = None) -> int:
    local = (at or now_utc()).astimezone(zone(timezone))
    return local.hour * 60 + local.minute


def daypart_of(minutes: int) -> str:
    """morning 05:00-11:59, afternoon 12:00-16:59, evening 17:00-21:29, night otherwise. The first session of a
    day isn't always in the morning, so anything that greets resolves its daypart here."""
    if 5 * 60 <= minutes < 12 * 60:
        return "morning"
    if 12 * 60 <= minutes < 17 * 60:
        return "afternoon"
    if 17 * 60 <= minutes < 21 * 60 + 30:
        return "evening"
    return "night"


def collate_key(text: str):
    """Approximates JavaScript's localeCompare, which the LifeOS engines sorted with: case-insensitive first,
    then lowercase before uppercase."""
    return text.lower(), text.swapcase()


# ---- files --------------------------------------------------------------------------------------------

def atomic_write(path: str, text: str) -> None:
    """Write via a temp file in the same folder and a rename, so a crash never leaves half a file."""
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


def append_lines(path: str, lines: list) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write("".join(line + "\n" for line in lines))


def compact_json(value) -> str:
    """One JSON line, shaped like JavaScript's JSON.stringify so rows match LifeOS's."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def append_engagement(row: dict) -> None:
    """One row in state/engagement.jsonl each time the user shows up, so when they engage is data, not a guess.
    Never raises: a lost row costs one data point, never a session."""
    try:
        append_lines(os.path.join(state_dir(), "engagement.jsonl"), [compact_json(row)])
    except Exception:
        pass


# ---- arguments ----------------------------------------------------------------------------------------

def parse_args(argv: list) -> tuple:
    """(positional, flags) the way the LifeOS engines read them: `--key value`, `--key=value`, bare `--flag`."""
    positional, flags = [], {}
    i = 0
    while i < len(argv):
        token = argv[i]
        if not token.startswith("--"):
            positional.append(token)
        elif "=" in token:
            key, value = token[2:].split("=", 1)
            flags[key] = value
        elif i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            flags[token[2:]] = argv[i + 1]
            i += 1
        else:
            flags[token[2:]] = True
        i += 1
    return positional, flags


def flag_str(flags: dict, name: str):
    value = flags.get(name)
    return value if isinstance(value, str) else None


def flag_bool(flags: dict, name: str) -> bool:
    value = flags.get(name)
    if value is True:
        return True
    return isinstance(value, str) and value not in ("false", "0")


def flag_int(flags: dict, name: str, fallback: int) -> int:
    value = flag_str(flags, name)
    if value is None:
        return fallback
    try:
        return int(float(value.strip() or "0"))
    except (ValueError, OverflowError):
        raise RamError(f'--{name} must be a number, got "{value}"') from None


def resolve_as_of(flags: dict, config: dict) -> str:
    raw = flag_str(flags, "as-of")
    if raw is None:
        raw = flag_str(flags, "asOf")
    if raw is None:
        return today_in(config["timezone"])
    if not is_iso_date(raw):
        raise RamError(f'--as-of must be YYYY-MM-DD, got "{raw}"')
    return raw
