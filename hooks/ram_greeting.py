"""Ram's greeting: on the user's first session of the day, outside quiet hours, one line inviting the brief
(ISA ISC-32, D9). Ported from the user's LifeOS-era presence hook.

SessionStart, matcher "startup". A session start is the presence signal: the user sat down at the machine. The first
one each day adds a line telling Claude the brief is ready and that the user starts it by saying "hey Ram, let's
start the day". It's an invitation, never a command, and Claude doesn't start the brief unasked. The delivery
is recorded in $JETOS_STATE_DIR/ram/delivery.json so the rest of the day's sessions stay silent, and a lock file
per day picks one winner when sessions start at once.

Silent, and no slot spent, for: quiet hours (config.toml, default 21:30-06:30 in its timezone), subagents, and
sessions nobody is sitting at (no terminal or desktop app, or JETOS_NOTIFICATION_CHANNEL set to anything but
desktop). JETOS_RAM_GREETING_OFF=1 turns it off. Every session start, delivered or not, adds a row to
engagement.jsonl, so when the user actually engages becomes data.

It never blocks a session: check() catches its own errors and adds nothing. LifeOS also spoke the greeting
through Pulse; JetOS voice isn't built yet (ISC-30), so speak() below is the seam where it plugs in.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "ram"))
from jetos_hook import context, log_event, run  # noqa: E402
import common as ram  # noqa: E402

# Desktop apps that host an interactive Claude session without a terminal.
INTERACTIVE_APPS = {"com.t3tools.t3code"}
SUBAGENT_ENV = ("CLAUDE_AGENT_TYPE", "CLAUDE_CODE_SUBAGENT_NAME", "CLAUDE_CODE_SUBAGENT_TYPE")

VOICE_LINES = {
    "morning": "Good morning. Ram here — your brief is ready whenever you are.",
    "afternoon": "Good afternoon. Ram here — I have the day's picture whenever you want it.",
    "evening": "Good evening. Ram here — I can catch you up whenever you're ready.",
    "night": "Ram here — around if you need me.",
}
INVITE = 'Offer it in one line; start it only when the user says "hey Ram, let\'s start the day" (skill: ram).'
CONTEXT_LINES = {
    "morning": f"Ram (the user's chief of staff): first session of the day, and today's brief is ready. {INVITE}",
    "afternoon": ("Ram (the user's chief of staff): first session of the day, this afternoon. The brief compresses to "
                  f"what's left of the day. {INVITE}"),
    "evening": ("Ram (the user's chief of staff): first session of the day, this evening. The brief becomes a catch-up "
                f"and tomorrow's setup. {INVITE}"),
    "night": f"Ram (the user's chief of staff): the day's picture is ready whenever the user wants it. {INVITE}",
}


def speak(line: str) -> None:
    """Say the greeting through JetOS voice (ISC-30), in a detached process, so a voice failure can never hold up
    a session. Voice off means silence; any error here is swallowed, because the context line still lands."""
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "voice"))
        import jetos_voice
        if jetos_voice.load_settings()[0]["enabled"]:
            jetos_voice.speak_in_background(line)
    except Exception:
        pass


def is_subagent(event: dict) -> bool:
    if isinstance(event.get("agent_id"), str) and event["agent_id"]:
        return True
    if "/.claude/Agents/" in os.environ.get("CLAUDE_PROJECT_DIR", ""):
        return True
    return any(os.environ.get(name) for name in SUBAGENT_ENV)


def at_desk() -> bool:
    """True when someone is sitting at this session: a terminal, the Claude desktop app, or a known GUI front
    door. launchd and cron runs carry none of these, so they never spend the day's greeting."""
    channel = os.environ.get("JETOS_NOTIFICATION_CHANNEL")
    if channel:
        return channel == "desktop"
    env = os.environ
    if env.get("TERM") or env.get("TERM_PROGRAM") or env.get("KITTY_WINDOW_ID") or env.get("SSH_TTY"):
        return True
    return env.get("CLAUDE_CODE_ENTRYPOINT") == "claude-desktop" or env.get("__CFBundleIdentifier") in INTERACTIVE_APPS


def minutes_of(clock: str) -> int:
    hour, minute = clock.split(":")
    return int(hour) * 60 + int(minute)


def is_quiet(now: int, start: str, end: str) -> bool:
    """Quiet hours usually wrap midnight. start == end means no quiet hours: a mis-set config should cost a
    greeting, never silence Ram for good."""
    s, e = minutes_of(start), minutes_of(end)
    if s == e:
        return False
    return now >= s or now < e if s > e else s <= now < e


def read_delivery(path: str) -> dict:
    """The last delivery record. A missing or corrupt file reads as not delivered; the write heals it."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def claim_today(folder: str, today: str) -> bool:
    """One winner per day across sessions that start together: the first to create today's lock delivers.
    Any other error fails open, since a duplicate greeting costs less than a missed one."""
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        for name in os.listdir(folder):
            if name.startswith("delivery.lock-") and name != f"delivery.lock-{today}":
                try:
                    os.unlink(os.path.join(folder, name))
                except OSError:
                    pass
        os.close(os.open(os.path.join(folder, f"delivery.lock-{today}"), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        return True
    except FileExistsError:
        return False
    except OSError:
        return True


def greet(event: dict):
    if os.environ.get("JETOS_RAM_GREETING_OFF") == "1" or is_subagent(event) or not at_desk():
        return None
    config = ram.load_config()
    tz = ram.zone(config["timezone"])
    now = ram.now_utc()
    local = now.astimezone(tz)
    today, minutes = local.date().isoformat(), local.hour * 60 + local.minute
    daypart = ram.daypart_of(minutes)

    def engaged(delivered: bool, note: str | None = None):
        row = {"ts": now.isoformat(timespec="milliseconds").replace("+00:00", "Z"), "tz": config["timezone"],
               "minutes": minutes, "daypart": daypart, "kind": "session-start", "delivered": delivered}
        ram.append_engagement({**row, "note": note} if note else row)

    if is_quiet(minutes, config["quiet_start"], config["quiet_end"]):
        engaged(False, "quiet-hours")
        return None
    folder = ram.state_dir()
    path = os.path.join(folder, "delivery.json")
    prior = read_delivery(path)
    if prior.get("last_delivered") == today:
        engaged(False, "already-delivered")
        return None
    if not claim_today(folder, today):
        engaged(False, "lost-delivery-race")
        return None
    speak(VOICE_LINES[daypart])
    try:
        ram.atomic_write(path, json.dumps({**prior, "last_delivered": today}, indent=2) + "\n")
    except OSError:
        pass  # a failed write costs a second greeting next session, never this one
    engaged(True)
    return context(CONTEXT_LINES[daypart])


def check(event: dict):
    try:
        return greet(event)
    except Exception as e:  # the greeting is never worth a blocked or noisy session
        log_event({"hook": "ram_greeting.py", "event": "SessionStart", "action": "error", "error": type(e).__name__})
        return None


if __name__ == "__main__":
    raise SystemExit(run(check, "SessionStart"))
