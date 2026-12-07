"""JetOS voice: speak a reply's 🗣️ line through ElevenLabs (ISA ISC-30, D9). Python standard library only.

    bin/jetos voice setup            store the ElevenLabs API key in the Keychain (asks for it; needs a terminal)
    bin/jetos voice say TEXT         speak TEXT now (to judge the voice by ear)
    bin/jetos voice on | off         turn spoken replies on or off
    bin/jetos voice report [DAYS]    attempts, failures and failure rate over DAYS (default 7)

hooks/voice_reply.py calls `speak` in the background after each reply. Every attempt is logged to
~/.local/state/jetos/voice.jsonl; a failed one also raises a macOS notification, so voice never fails silently
(LifeOS's failed 126 of 277 times in its last 30 days without anyone noticing).

Each provider has one method, `synthesize(text, settings) -> audio bytes`. Two ship: ElevenLabs (the default)
and CommandVoice, which runs a local voice model's command line. Switching to a local model when the
ElevenLabs subscription ends is two lines of ~/.config/jetos/voice.toml, no new code:
    provider = "command"
    command = ["piper", "--model", "~/voices/voice.onnx", "--output_file", "-"]
Settings: ~/.config/jetos/voice.toml (see DEFAULTS). Its [pronounce] table maps a word or domain to how it is
spoken, e.g. `"example.org" = "example dot org"`; none are set by default.
"""
from __future__ import annotations

import calendar
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

try:
    import tomllib
except ImportError:
    tomllib = None

KEYCHAIN_SERVICE = "jetos-elevenlabs"
MAX_CHARS = 300
DEFAULTS = {
    "enabled": True,
    "provider": "elevenlabs",              # elevenlabs | command (a local voice model; see CommandVoice)
    "command": [],                         # for provider = "command": argv of a program that reads text on stdin
                                           # and writes WAV or MP3 audio to stdout, e.g. a local TTS model's CLI
    "voice_id": "nPczCjzI2devNBz1zQrb",   # the ElevenLabs voice LifeOS's settings still named (D9)
    "model_id": "eleven_turbo_v2_5",       # what LifeOS used with ElevenLabs
    "stability": 0.35,
    "similarity_boost": 0.8,
    "style": 0.9,
    "speed": 1.1,
    "volume": 0.8,
}
# Built-in pronunciations. Personal ones (domains, names) go in the [pronounce] table of voice.toml, which
# load_settings() merges over these: `"example.org" = "example dot org"`.
PRONOUNCE = {"JetOS": "jet oh ess", "jetos": "jet oh ess"}
CLOSER = re.compile(r"^\s*🗣️\s*(?:[^:\n]{0,24}:\s*)?(.+?)\s*$")


class VoiceError(Exception):
    pass


# ---- settings, key, logs ------------------------------------------------------------------------------------

def config_dir() -> str:
    return os.environ.get("JETOS_CONFIG_DIR") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "jetos")


def state_dir() -> str:
    return os.environ.get("JETOS_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "jetos")


def config_path() -> str:
    return os.path.join(config_dir(), "voice.toml")


def load_settings() -> tuple[dict, dict]:
    """(settings, pronunciations). A missing or broken file means the defaults; `enabled` lives in a small
    separate file so `voice on|off` never rewrites the user's settings."""
    settings, pronounce = dict(DEFAULTS), dict(PRONOUNCE)
    if tomllib is not None and os.path.isfile(config_path()):
        try:
            with open(config_path(), "rb") as f:
                data = tomllib.load(f)
            for key, value in data.items():
                if key in DEFAULTS and accepts(DEFAULTS[key], value):
                    settings[key] = value
            for word, said in (data.get("pronounce") or {}).items():
                if isinstance(word, str) and isinstance(said, str):
                    pronounce[word] = said
        except (OSError, ValueError):
            pass
    toggle = os.path.join(state_dir(), "voice-enabled")
    if os.path.isfile(toggle):
        with open(toggle) as f:
            settings["enabled"] = f.read().strip() == "on"
    return settings, pronounce


def accepts(default, value) -> bool:
    """A setting keeps its default's type; a number may be written as 1 or 1.0, but never as true/false."""
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, float):
        return isinstance(value, (int, float))
    return isinstance(value, type(default))


def set_enabled(on: bool) -> None:
    os.makedirs(state_dir(), exist_ok=True)
    with open(os.path.join(state_dir(), "voice-enabled"), "w") as f:
        f.write("on\n" if on else "off\n")


def api_key() -> str:
    try:
        p = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"], capture_output=True,
                           text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise VoiceError(f"can't read the Keychain ({type(e).__name__})") from None
    key = p.stdout.strip()
    if p.returncode != 0 or not key:
        raise VoiceError("no ElevenLabs key in the Keychain: run bin/jetos voice setup")
    return key


def log_attempt(record: dict) -> None:
    try:
        os.makedirs(state_dir(), mode=0o700, exist_ok=True)
        with open(os.path.join(state_dir(), "voice.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **record}) + "\n")
    except OSError:
        pass


def notify(message: str) -> None:
    """A macOS notification for a failed attempt. Only our own fixed text goes into the script."""
    safe = re.sub(r'[^A-Za-z0-9 .,:()/_-]', "", message)[:160]
    try:
        subprocess.run(["osascript", "-e", f'display notification "{safe}" with title "JetOS voice failed"'],
                       capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


# ---- text ---------------------------------------------------------------------------------------------------

def closer_text(reply: str) -> str | None:
    """The spoken text of a reply's last 🗣️ line, without its "🗣️ Name:" prefix."""
    lines = [line for line in reply.splitlines() if "🗣️" in line]
    if not lines:
        return None
    m = CLOSER.match(lines[-1])
    return m.group(1).strip() if m and m.group(1).strip() else None


def pronounce(text: str, rules: dict) -> str:
    for word in sorted(rules, key=len, reverse=True):
        text = re.sub(rf"(?<![\w.]){re.escape(word)}(?![\w])", rules[word], text)
    return text


# ---- provider -----------------------------------------------------------------------------------------------

class ElevenLabs:
    """Text to MP3 through ElevenLabs' text-to-speech API."""

    def __init__(self, key: str, opener=urllib.request.urlopen):
        self.key, self.opener = key, opener

    def request(self, text: str, s: dict) -> urllib.request.Request:
        body = {"text": text, "model_id": s["model_id"],
                "voice_settings": {"stability": s["stability"], "similarity_boost": s["similarity_boost"],
                                   "style": s["style"], "speed": s["speed"]}}
        return urllib.request.Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{s['voice_id']}", method="POST",
            data=json.dumps(body).encode(),
            headers={"Accept": "audio/mpeg", "Content-Type": "application/json", "xi-api-key": self.key})

    def synthesize(self, text: str, s: dict) -> bytes:
        try:
            with self.opener(self.request(text, s), timeout=20) as r:
                audio = r.read()
        except urllib.error.HTTPError as e:
            raise VoiceError(f"ElevenLabs said HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise VoiceError(f"couldn't reach ElevenLabs ({type(e).__name__})") from None
        if len(audio) < 100:
            raise VoiceError("ElevenLabs returned no audio")
        return audio


class CommandVoice:
    """Text to audio through a local program (the user plans a local voice model once the ElevenLabs subscription
    ends, D9). The program reads the text on stdin and writes WAV or MP3 to stdout; no network, no key."""

    def __init__(self, argv: list):
        if not argv or not all(isinstance(a, str) for a in argv):
            raise VoiceError('provider = "command" needs command = ["program", "args"...] in voice.toml')
        self.argv = [os.path.expanduser(a) for a in argv]

    def synthesize(self, text: str, s: dict) -> bytes:
        try:
            p = subprocess.run(self.argv, input=text.encode(), capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise VoiceError(f"the local voice command failed to run ({type(e).__name__})") from None
        if p.returncode != 0:
            raise VoiceError(f"the local voice command exited with {p.returncode}")
        if len(p.stdout) < 100:
            raise VoiceError("the local voice command returned no audio")
        return p.stdout


def provider_for(settings: dict):
    if settings["provider"] == "command":
        return CommandVoice(settings["command"])
    if settings["provider"] == "elevenlabs":
        return ElevenLabs(api_key())
    raise VoiceError(f"unknown voice provider {settings['provider']!r}: use elevenlabs or command")


def audio_suffix(audio: bytes) -> str:
    return ".wav" if audio[:4] == b"RIFF" else ".mp3"


def stop_previous_player(pid_file: str) -> bool:
    """Stop the reply still talking, if any. Only a process that is still afplay gets stopped: a reused process
    ID must never be killed. Returns whether one was stopped."""
    try:
        with open(pid_file) as f:
            pid = int(f.read().strip())
        name = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True, timeout=2)
        if name.stdout.strip().endswith("afplay"):
            os.kill(pid, signal.SIGTERM)
            return True
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return False


def play(audio: bytes, volume: float) -> None:
    """Play with macOS's afplay. A newer reply stops the one still talking, so voices never overlap."""
    if under_test():
        raise VoiceError("refusing to play audio inside a test run")
    pid_file = os.path.join(state_dir(), "voice-player.pid")
    stop_previous_player(pid_file)
    fd, path = tempfile.mkstemp(suffix=audio_suffix(audio), prefix="jetos-voice-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(audio)
        proc = subprocess.Popen(["/usr/bin/afplay", "-v", str(volume), path], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        os.makedirs(state_dir(), exist_ok=True)
        with open(pid_file, "w") as f:
            f.write(str(proc.pid))
        code = proc.wait(timeout=120)
        if code not in (0, -signal.SIGTERM):
            raise VoiceError(f"afplay exited with {code}")
    except subprocess.TimeoutExpired:
        raise VoiceError("playback ran over 2 minutes") from None
    finally:
        os.remove(path)


def silenced() -> bool:
    """JETOS_VOICE_DISABLED=1 means nothing may reach the speakers. `jetos check` sets it for every test it runs:
    on 2026-12-06 a test ran the real greeting hook and spoke aloud, several voices at once."""
    return bool(os.environ.get("JETOS_VOICE_DISABLED"))


def under_test() -> bool:
    """A process that has loaded unittest is a test run. It may call speak() with fake providers and players, but
    it can never start real speech: a test that cleared its environment slipped past the switch above, and about
    ten greetings played at once (2026-12-06)."""
    return "unittest" in sys.modules


def speak(text: str, provider=None, player=play, alert=notify) -> bool:
    """Say text. Logs every attempt; alerts on failure. Returns whether it played."""
    if silenced():
        return False
    settings, rules = load_settings()
    if not settings["enabled"] or not text.strip():
        return False
    spoken = pronounce(text.strip(), rules)[:MAX_CHARS]
    start = time.monotonic()
    try:
        audio = (provider or provider_for(settings)).synthesize(spoken, settings)
        player(audio, settings["volume"])
    except VoiceError as e:
        log_attempt({"ok": False, "chars": len(spoken), "ms": round((time.monotonic() - start) * 1000),
                     "error": str(e)})
        alert(str(e))
        return False
    log_attempt({"ok": True, "chars": len(spoken), "ms": round((time.monotonic() - start) * 1000)})
    return True


def speak_in_background(text: str) -> None:
    """Start speak() in a detached process, so a hook never waits on the network or the speakers."""
    if silenced() or under_test():
        return
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "say", text], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def report(days: int = 7, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    rows = []
    try:
        with open(os.path.join(state_dir(), "voice.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    ts = calendar.timegm(time.strptime(row["ts"], "%Y-%m-%dT%H:%M:%SZ"))
                except (ValueError, KeyError):
                    continue
                if now - ts <= days * 86400:
                    rows.append(row)
    except OSError:
        pass
    failed = sum(1 for r in rows if not r.get("ok"))
    return {"attempts": len(rows), "failed": failed, "rate": (failed / len(rows)) if rows else 0.0}


def main(argv) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "say" and len(argv) > 1:
        return 0 if speak(" ".join(argv[1:])) else 1
    if cmd in ("on", "off"):
        set_enabled(cmd == "on")
        print(f"voice {cmd}")
        return 0
    if cmd == "report":
        r = report(int(argv[1]) if len(argv) > 1 and argv[1].isdigit() else 7)
        print(f"{r['attempts']} attempts, {r['failed']} failed ({r['rate']:.1%}); ISC-30 asks for under 5%")
        return 0 if r["rate"] < 0.05 else 1
    if cmd == "setup":
        if not sys.stdin.isatty():
            print("Run this in a regular terminal window: it asks for the key without showing it.\n"
                  "  bin/jetos voice setup", file=sys.stderr)
            return 2
        print("Paste the ElevenLabs API key when asked (it won't show). It goes in the Keychain as "
              f"'{KEYCHAIN_SERVICE}'.")
        return subprocess.run(["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE, "-a",
                               os.environ.get("USER", "jetos"), "-w"]).returncode
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
