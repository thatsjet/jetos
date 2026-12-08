#!/usr/bin/env python3
"""JetOS statusline: the "Card" design the user picked on 2026-12-06 (ISA ISC-23, D10). Python standard library only.

    bin/jetos statusline            render: reads Claude Code's statusline JSON on stdin, prints the card
    bin/jetos statusline refresh    fetch location and weather into the cache (runs in the background)

The card (design: statusline/option-card.sh) is a rounded frame of 4 lines:
    top edge   current weather icon, temperature and place; tomorrow's icon and high/low on the right
    row 1      CONTEXT: N% and WEEK: N% as bold gauges; WEEK's tick marks an even burn to the reset
    row 2      folder, git branch, unpushed commits ↑N, uncommitted ●; model and effort on the right
    bottom edge
Colors move calm → warning → alarm at 50% and 80%. If the week is burning 10+ points ahead of an even
pace (judged once 20% is used), "resets Thu" becomes "out by Tue" in amber, and red at 25+. At 80% or a red
pace the whole frame turns red.

Everything Claude-related comes from Claude Code's own input. Location (ipinfo.io, by IP) and weather
(Open-Meteo) come from a cache that is refreshed in the background, so a render never waits on the network.
Settings: ~/.config/jetos/statusline.toml (see DEFAULTS); the user owns that file (D10).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

try:
    import tomllib
except ImportError:  # Python before 3.11
    tomllib = None

VS16 = "️"  # emoji presentation: base glyph + VS16 is 2 characters and 2 cells
BAR = 14
STALE_AFTER = 30 * 60        # refresh weather in the background after 30 minutes
DROP_AFTER = 6 * 3600        # older than 6 hours, show "weather pending" instead of old weather
REFRESH_LOCK_SECONDS = 120
WEEK = 7 * 24 * 3600
EDGE_MARGIN = 4              # Claude Code cuts a line that comes within 4 columns of the terminal edge

DEFAULTS = {
    "width": "auto",
    "appearance": "auto",      # auto | light | dark
    "weather": True,
    "tomorrow": True,
    "context": True,
    "week": True,
    "git": True,
    "model": True,
    "effort": True,
    "units": "fahrenheit",     # fahrenheit | celsius
    "warn_at": 50,
    "alarm_at": 80,
    "pace_warn": 10,
    "pace_alarm": 25,
    "pace_min_used": 20,
}

# Colors by role, from the design (Latte hues deepened to 4.5:1 or better on #eff1f5).
PALETTES = {
    "dark": {"frame": "#6c7086", "text": "#cdd6f4", "second": "#a6adc8", "quiet": "#9399b2", "track": "#585b70",
             "calm": "#a6e3a1", "warn": "#fab387", "alarm": "#f38ba8", "branch": "#cba6f7", "ahead": "#89b4fa",
             "dirty": "#f9e2af", "effort": "#b4befe"},
    "light": {"frame": "#7c7f93", "text": "#4c4f69", "second": "#5c5f77", "quiet": "#65687e", "track": "#9ca0b0",
              "calm": "#2b7a1e", "warn": "#b84a00", "alarm": "#d20f39", "branch": "#8839ef", "ahead": "#1a5fe0",
              "dirty": "#8f5c00", "effort": "#4f62d9"},
}

ICON_FOLDER, ICON_HOME, ICON_BRANCH = "", "", ""
EFFORT_ICONS = {"low": "\U000f0873", "medium": "\U000f0875", "high": "\U000f029a"}
EFFORT_FULL = "\U000f0874"

# WMO weather codes (Open-Meteo) to emoji bases; VS16 is added when drawn.
WMO = [((0,), "☀", "🌙"), ((1, 2), "🌤", "🌙"), ((3,), "☁", "☁"), ((45, 48), "🌫", "🌫"),
       ((51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82), "🌧", "🌧"),
       ((71, 73, 75, 77, 85, 86), "❄", "❄"), ((95, 96, 99), "⛈", "⛈")]
US_STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO",
    "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID",
    "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
    "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN",
    "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY", "North Carolina": "NC",
    "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA",
    "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX",
    "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV",
    "Wisconsin": "WI", "Wyoming": "WY", "District of Columbia": "DC"}


# ---- settings and paths ------------------------------------------------------------------------------------

def config_dir() -> str:
    return os.environ.get("JETOS_CONFIG_DIR") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "jetos")


def cache_path() -> str:
    base = os.environ.get("JETOS_CACHE_DIR") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "jetos")
    return os.path.join(base, "weather.json")


def load_settings() -> tuple[dict, dict]:
    """(settings, palette overrides by appearance). A missing or broken file means the defaults."""
    settings, colors = dict(DEFAULTS), {"dark": {}, "light": {}}
    path = os.path.join(config_dir(), "statusline.toml")
    if tomllib is None or not os.path.isfile(path):
        return settings, colors
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError):
        return settings, colors
    for key, value in data.items():
        if key == "width":
            if value == "auto" or (isinstance(value, int) and not isinstance(value, bool)):
                settings[key] = value
        elif key in DEFAULTS and isinstance(value, type(DEFAULTS[key])):
            settings[key] = value
    for mode in ("dark", "light"):
        for role, value in (data.get("colors", {}).get(mode, {}) or {}).items():
            if role in PALETTES[mode] and isinstance(value, str) and value.startswith("#") and len(value) == 7:
                colors[mode][role] = value
    return settings, colors


def appearance(setting: str) -> str:
    if setting in ("light", "dark"):
        return setting
    try:
        p = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True,
                           timeout=1)
        return "dark" if p.stdout.strip() == "Dark" else "light"
    except (OSError, subprocess.TimeoutExpired):
        return "dark"


def sgr(hex_color: str, bold: bool = False, italic: bool = False) -> str:
    h = hex_color.lstrip("#")
    parts = (["1"] if bold else []) + (["3"] if italic else []) + [f"38;2;{int(h[0:2], 16)};{int(h[2:4], 16)};{int(h[4:6], 16)}"]
    return ";".join(parts)


# ---- line building ------------------------------------------------------------------------------------------

class Line:
    """Text with color spans, tracking its width in terminal cells."""

    def __init__(self):
        self.out, self.cells = "", 0

    def put(self, style: str, text: str, cells: int | None = None) -> "Line":
        self.out += f"\033[0{';' + style if style else ''}m{text}"
        self.cells += len(text) if cells is None else cells
        return self

    def add(self, other: "Line") -> "Line":
        self.out += other.out
        self.cells += other.cells
        return self

    def done(self) -> str:
        return self.out + "\033[0m"


def level(pct: int, s: dict) -> str:
    return "alarm" if pct >= s["alarm_at"] else "warn" if pct >= s["warn_at"] else "calm"


def gauge(line: Line, pct: int, fill_style: str, p: dict, tick: int = -1, past_style: str = "") -> None:
    fill = min(BAR, (pct * BAR + 50) // 100)
    if pct > 0 and fill == 0:
        fill = 1
    tick_cell = -1 if tick < 0 else min(BAR - 1, (tick * BAR + 50) // 100)
    run, run_style = "", None
    for cell in range(BAR):
        glyph = "━"
        if cell == tick_cell:
            style, glyph = sgr(p["text"]), "┿"
        elif cell < fill:
            style = past_style if (tick_cell >= 0 and cell > tick_cell) else fill_style
        else:
            style = sgr(p["track"])
        if run and style != run_style:
            line.put(run_style, run)
            run = ""
        run_style = style
        run += glyph
    if run:
        line.put(run_style, run)


# ---- data ---------------------------------------------------------------------------------------------------

def number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def epoch(value) -> float | None:
    """Epoch seconds from an integer or an ISO 8601 string."""
    n = number(value)
    if n is not None:
        return n / 1000 if n > 1e12 else n
    if isinstance(value, str):
        try:
            return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def week_state(event: dict, now: float, s: dict) -> dict | None:
    """Weekly usage, the even-burn mark, and the pace verdict. None when Claude Code sent no weekly limit."""
    seven = ((event.get("rate_limits") or {}).get("seven_day") or {})
    used = number(seven.get("used_percentage", seven.get("utilization")))
    if used is None:
        return None
    used = max(0, min(100, round(used)))
    resets = epoch(seven.get("resets_at"))
    out = {"used": used, "par": -1, "ahead": 0, "pace": "ok", "reset_label": "", "out_label": ""}
    if resets is None:
        return out
    local = dt.datetime.fromtimestamp(resets).astimezone()
    out["reset_label"] = local.strftime("%a")
    elapsed = max(0.0, min(WEEK, now - (resets - WEEK)))
    out["par"] = round(elapsed / WEEK * 100)
    out["ahead"] = used - out["par"]
    if used >= s["pace_min_used"] and elapsed > 0 and out["ahead"] >= s["pace_warn"]:
        out["pace"] = "alarm" if out["ahead"] >= s["pace_alarm"] else "warn"
        rate = used / elapsed
        when = dt.datetime.fromtimestamp(now + (100 - used) / rate).astimezone()
        today = dt.datetime.fromtimestamp(now).astimezone().date()
        out["out_label"] = when.strftime("%-I%p").lower() if when.date() == today else when.strftime("%a")
    return out


def git_state(cwd: str) -> dict | None:
    try:
        p = subprocess.run(["git", "-C", cwd, "status", "--porcelain=v2", "--branch"], capture_output=True,
                           text=True, timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    branch, ahead, dirty = "", 0, False
    for line in p.stdout.splitlines():
        if line.startswith("# branch.head "):
            branch = line.split(" ", 2)[2]
        elif line.startswith("# branch.ab "):
            ahead = int(line.split()[2].lstrip("+") or 0)
        elif line and not line.startswith("#"):
            dirty = True
    if branch == "(detached)":
        branch = "detached"
    return {"branch": branch, "ahead": ahead, "dirty": dirty}


def read_cache(now: float) -> tuple[dict | None, bool]:
    """(weather, stale). Weather older than DROP_AFTER is treated as missing."""
    try:
        with open(cache_path(), encoding="utf-8") as f:
            data = json.load(f)
        age = now - float(data["fetched_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None, True
    if age > DROP_AFTER:
        return None, True
    return data, age > STALE_AFTER


def start_refresh(now: float) -> None:
    """Fetch weather in a detached process, at most once per REFRESH_LOCK_SECONDS. Never waits."""
    lock = cache_path() + ".lock"
    try:
        if os.path.exists(lock) and now - os.path.getmtime(lock) < REFRESH_LOCK_SECONDS:
            return
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        with open(lock, "w") as f:
            f.write(str(now))
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "refresh"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def wmo_icon(code, is_day: bool = True) -> str:
    for codes, day, night in WMO:
        if code in codes:
            return day if is_day else night
    return "☁"


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "jetos-statusline/1.0"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def build_cache(place: dict, forecast: dict, now: float) -> dict:
    """The cache record from ipinfo.io's and Open-Meteo's answers."""
    region = place.get("region", "")
    label = place.get("city", "")
    short = US_STATES.get(region) if place.get("country") in (None, "US") else None
    if short or region:
        label = f"{label}, {short or region}" if label else (short or region)
    current, daily = forecast["current"], forecast["daily"]
    return {"fetched_at": now, "place": label,
            "temp": round(current["temperature_2m"]), "code": int(current["weather_code"]),
            "is_day": bool(current.get("is_day", 1)),
            "tomorrow": {"hi": round(daily["temperature_2m_max"][1]), "lo": round(daily["temperature_2m_min"][1]),
                         "code": int(daily["weather_code"][1])}}


def refresh(settings: dict) -> int:
    now = time.time()
    try:
        place = fetch_json("https://ipinfo.io/json")
        lat, lon = (float(x) for x in place["loc"].split(","))
        unit = "celsius" if settings["units"] == "celsius" else "fahrenheit"
        forecast = fetch_json(
            "https://api.open-meteo.com/v1/forecast?"
            f"latitude={lat:.3f}&longitude={lon:.3f}&current=temperature_2m,weather_code,is_day"
            f"&daily=temperature_2m_max,temperature_2m_min,weather_code&temperature_unit={unit}"
            "&timezone=auto&forecast_days=2")
        record = build_cache(place, forecast, now)
    except Exception:
        return 1  # keep the old cache; the next render tries again after the lock expires
    path = cache_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(record, f)
    os.replace(path + ".tmp", path)
    return 0


# ---- the card -----------------------------------------------------------------------------------------------

def short_path(cwd: str) -> str:
    home = os.path.expanduser("~")
    if cwd == home:
        return "~"
    return "~" + cwd[len(home):] if cwd.startswith(home + os.sep) else cwd


def card_width(setting, columns: int | None) -> int:
    if setting == "auto":
        return max(60, 78 if columns is None else columns - EDGE_MARGIN)
    return max(60, setting)


def render(event: dict, now: float, settings: dict, colors: dict, mode: str, weather: dict | None,
           git: dict | None, *, columns: int | None = None) -> list[str]:
    s, p = settings, {**PALETTES[mode], **colors.get(mode, {})}
    width = card_width(s["width"], columns)
    ctx = number((event.get("context_window") or {}).get("used_percentage"))
    ctx = None if ctx is None else max(0, min(100, round(ctx)))
    week = week_state(event, now, s) if s["week"] else None

    alarm = (s["context"] and ctx is not None and ctx >= s["alarm_at"]) or (
        week is not None and (week["used"] >= s["alarm_at"] or week["pace"] == "alarm"))
    bezel = sgr(p["alarm"] if alarm else p["frame"])

    # top edge: weather
    left, right = Line(), None
    if s["weather"] and weather:
        left.put("", wmo_icon(weather.get("code"), weather.get("is_day", True)) + VS16, 2)
        left.put(sgr(p["text"]), f" {weather['temp']}°").put(sgr(p["second"]), f" {weather['place']}")
        if s["tomorrow"] and weather.get("tomorrow"):
            t = weather["tomorrow"]
            right = Line().put(sgr(p["quiet"]), "tomorrow ").put("", wmo_icon(t["code"]) + VS16, 2)
            right.put(sgr(p["text"]), f" {t['hi']}°").put(sgr(p["quiet"]), "/").put(sgr(p["second"]), f"{t['lo']}°")
    elif s["weather"]:
        left.put(sgr(p["quiet"], italic=True), "weather pending")
    top = Line().put(bezel, "╭─ " if left.cells else "╭─")
    top.add(left)
    if right:
        top.put(bezel, " " + "─" * max(1, width - 8 - left.cells - right.cells) + " ").add(right).put(bezel, " ─╮")
    else:
        room = width - top.cells - 1  # cells left before the corner
        top.put(bezel, (" " + "─" * max(1, room - 1) if left.cells else "─" * max(1, room)) + "╮")

    def row(a: Line, b: Line) -> Line:
        gap = max(1, width - 6 - a.cells - b.cells)
        return Line().put(bezel, "│  ").add(a).put("", " " * gap).add(b).put(bezel, "  │")

    # row 1: the gauges
    g1, g2 = Line(), Line()
    if s["context"]:
        if ctx is None:
            g1.put(sgr(p["quiet"]), "CONTEXT: --%")
        else:
            style = sgr(p[level(ctx, s)], bold=True)
            g1.put(style, f"CONTEXT: {ctx}%").put("", "  ")
            gauge(g1, ctx, sgr(p[level(ctx, s)]), p)
    if s["week"]:
        if week is None:
            g2.put(sgr(p["quiet"]), "WEEK: --%")
        else:
            lvl = level(week["used"], s)
            g2.put(sgr(p[lvl], bold=True), f"WEEK: {week['used']}%").put("", "  ")
            past = sgr(p[week["pace"]]) if week["pace"] != "ok" else sgr(p[lvl])
            gauge(g2, week["used"], sgr(p[lvl]), p, tick=week["par"], past_style=past)
            if week["pace"] != "ok":
                g2.put("", "  ").put(sgr(p[week["pace"]], bold=True), f"out by {week['out_label']}")
            elif week["reset_label"]:
                g2.put("", "  ").put(sgr(p["quiet"]), f"resets {week['reset_label']}")

    # row 2: work
    cwd = event.get("workspace", {}).get("current_dir") or event.get("cwd") or os.getcwd()
    path = short_path(cwd)
    right2 = Line()
    if s["model"]:
        name = ((event.get("model") or {}).get("display_name") or "").removeprefix("Claude ").strip()
        if name:
            right2.put(sgr(p["second"]), name)
    effort = ((event.get("effort") or {}).get("level") or "") if s["effort"] else ""
    if effort:
        right2.put("", "   " if right2.cells else "").put(sgr(p["effort"]), f"{EFFORT_ICONS.get(effort, EFFORT_FULL)} {effort}")
    left2 = Line()
    parts = path.split("/")
    for attempt in (path, "…/" + "/".join(parts[-2:]), "…/" + parts[-1]):
        left2 = Line().put(sgr(p["quiet"]), (ICON_HOME if path == "~" else ICON_FOLDER) + " ")
        left2.put(sgr(p["text"]), attempt)
        if s["git"] and git and git["branch"]:
            left2.put(sgr(p["branch"]), f"   {ICON_BRANCH} {git['branch']}")
            if git["ahead"]:
                left2.put(sgr(p["ahead"]), f" ↑{git['ahead']}")
            if git["dirty"]:
                left2.put(sgr(p["dirty"]), " ●")
        if width - 6 - left2.cells - right2.cells >= 3:
            break

    bottom = Line().put(bezel, "╰" + "─" * (width - 2) + "╯")
    lines = [top]
    if g1.cells or g2.cells:
        lines.append(row(g1, g2))
    lines += [row(left2, right2), bottom]
    return [ln.done() for ln in lines]


def main(argv) -> int:
    settings, colors = load_settings()
    if argv[:1] == ["refresh"]:
        return refresh(settings)
    try:
        event = json.loads(sys.stdin.read() or "{}")
        if not isinstance(event, dict):
            event = {}
    except ValueError:
        event = {}
    now = time.time()
    weather, stale = read_cache(now) if settings["weather"] else (None, False)
    if settings["weather"] and stale:
        start_refresh(now)
    cwd = (event.get("workspace") or {}).get("current_dir") or event.get("cwd") or os.getcwd()
    git = git_state(cwd) if settings["git"] else None
    mode = appearance(settings["appearance"])
    columns = shutil.get_terminal_size((0, 0)).columns or None
    print("\n".join(render(event, now, settings, colors, mode, weather, git, columns=columns)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
