"""Tests for Ram's first-session-of-the-day greeting (ISA ISC-32): when it speaks, when it stays silent, and that
it never breaks a session."""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import ram_greeting as rg  # noqa: E402

# These tests run the real hook, which speaks through JetOS voice. Never let a test reach the speakers, even when
# run directly with unittest rather than through `jetos check` (on 2026-12-06 they did: several voices at once).
os.environ["JETOS_VOICE_DISABLED"] = "1"

PACIFIC = dt.timezone(dt.timedelta(hours=-8))


def at(hour, minute=0, day=4):
    """A UTC instant that is hour:minute on 2027-01-<day> in Pacific standard time (the default timezone)."""
    return dt.datetime(2027, 1, day, hour, minute, tzinfo=PACIFIC).astimezone(dt.timezone.utc)


class Greeting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.env = mock.patch.dict(os.environ, {"JETOS_RAM_DIR": self.data, "JETOS_STATE_DIR": self.tmp.name,
                                                "TERM": "xterm-256color", "JETOS_VOICE_DISABLED": "1"}, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def greet(self, when, event=None):
        with mock.patch.object(rg.ram, "now_utc", return_value=when):
            return rg.check(event or {"hook_event_name": "SessionStart", "source": "startup"})

    def engagement(self):
        path = os.path.join(self.tmp.name, "ram", "engagement.jsonl")
        with open(path) as f:
            return [json.loads(line) for line in f]

    def test_first_session_of_the_day_is_invited_and_later_ones_are_silent(self):
        d = self.greet(at(8, 15))
        self.assertEqual(d.action, "context")
        self.assertIn("today's brief is ready", d.reason)
        self.assertIn('"hey Ram, let\'s start the day"', d.reason)
        self.assertIsNone(self.greet(at(9)))
        self.assertIsNone(self.greet(at(15)))
        with open(os.path.join(self.tmp.name, "ram", "delivery.json")) as f:
            self.assertEqual(json.load(f)["last_delivered"], "2027-01-04")
        rows = self.engagement()
        self.assertEqual([(r["delivered"], r.get("note")) for r in rows],
                         [(True, None), (False, "already-delivered"), (False, "already-delivered")])
        self.assertEqual((rows[0]["minutes"], rows[0]["daypart"], rows[0]["kind"]), (495, "morning", "session-start"))

    def test_the_next_day_greets_again_and_old_locks_are_cleared(self):
        self.greet(at(8))
        self.assertIsNotNone(self.greet(at(8, day=5)))
        self.assertEqual(sorted(f for f in os.listdir(os.path.join(self.tmp.name, "ram")) if "lock" in f),
                         ["delivery.lock-2027-01-05"])

    def test_the_line_follows_the_time_of_day(self):
        self.assertIn("this afternoon", self.greet(at(13)).reason)
        os.remove(os.path.join(self.tmp.name, "ram", "delivery.json"))
        os.remove(os.path.join(self.tmp.name, "ram", "delivery.lock-2027-01-04"))
        self.assertIn("this evening", self.greet(at(18)).reason)

    def test_quiet_hours_are_silent_and_keep_the_slot(self):
        self.assertIsNone(self.greet(at(22)))
        self.assertIsNone(self.greet(at(6, 29)))
        self.assertEqual([r["note"] for r in self.engagement()], ["quiet-hours", "quiet-hours"])
        self.assertIsNotNone(self.greet(at(6, 30)))

    def test_quiet_hours_come_from_config_and_equal_ends_mean_none(self):
        os.makedirs(self.data)
        with open(os.path.join(self.data, "config.toml"), "w") as f:
            f.write('[cos]\ntimezone = "UTC"\nquiet_hours_start = "00:00"\nquiet_hours_end = "00:00"\n')
        self.assertIsNotNone(self.greet(dt.datetime(2027, 1, 4, 23, 50, tzinfo=dt.timezone.utc)))
        self.assertFalse(rg.is_quiet(60, "09:00", "17:00"))
        self.assertTrue(rg.is_quiet(600, "09:00", "17:00"))

    def test_subagents_scheduled_runs_and_the_switch_stay_silent_without_spending_the_day(self):
        self.assertIsNone(self.greet(at(8), {"agent_id": "a1"}))
        for env in ({"CLAUDE_CODE_SUBAGENT_NAME": "x"}, {"TERM": "", "JETOS_NOTIFICATION_CHANNEL": ""},
                    {"JETOS_NOTIFICATION_CHANNEL": "headless"}, {"JETOS_RAM_GREETING_OFF": "1"}):
            with mock.patch.dict(os.environ, env):
                self.assertIsNone(self.greet(at(8)), env)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "ram", "delivery.json")))
        with mock.patch.dict(os.environ, {"TERM": "", "CLAUDE_CODE_ENTRYPOINT": "claude-desktop"}):
            self.assertIsNotNone(self.greet(at(8)))

    def test_a_lost_race_is_silent(self):
        os.makedirs(os.path.join(self.tmp.name, "ram"))
        open(os.path.join(self.tmp.name, "ram", "delivery.lock-2027-01-04"), "w").close()
        self.assertIsNone(self.greet(at(8)))
        self.assertEqual(self.engagement()[0]["note"], "lost-delivery-race")

    def test_a_corrupt_record_reads_as_not_delivered_and_heals(self):
        os.makedirs(os.path.join(self.tmp.name, "ram"))
        with open(os.path.join(self.tmp.name, "ram", "delivery.json"), "w") as f:
            f.write("[1, 2")
        self.assertIsNotNone(self.greet(at(8)))
        with open(os.path.join(self.tmp.name, "ram", "delivery.json")) as f:
            self.assertEqual(json.load(f), {"last_delivered": "2027-01-04"})

    def test_it_never_raises(self):
        with mock.patch.object(rg, "greet", side_effect=RuntimeError("boom")):
            self.assertIsNone(rg.check({}))
        with mock.patch.object(rg.ram, "load_config", side_effect=OSError("disk")):
            self.assertIsNone(self.greet(at(8)))

    def test_the_greeting_is_spoken_once(self):
        with mock.patch.object(rg, "speak") as speak:
            self.greet(at(8))
        speak.assert_called_once_with(rg.VOICE_LINES["morning"])

    def test_speak_uses_jetos_voice_in_the_background_and_respects_off(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "voice"))
        import jetos_voice
        with mock.patch.dict(os.environ, {"JETOS_STATE_DIR": tempfile.mkdtemp(), "JETOS_CONFIG_DIR": tempfile.mkdtemp()}), \
                mock.patch.object(jetos_voice, "speak_in_background") as bg:
            rg.speak("Good morning.")
            bg.assert_called_once_with("Good morning.")
            jetos_voice.set_enabled(False)
            rg.speak("Good morning.")
            self.assertEqual(bg.call_count, 1)
            bg.side_effect = RuntimeError("boom")
            jetos_voice.set_enabled(True)
            self.assertIsNone(rg.speak("Good morning."))  # a voice failure never reaches the session

    def test_as_claude_code_runs_it(self):
        os.makedirs(self.data)
        with open(os.path.join(self.data, "config.toml"), "w") as f:
            f.write('quiet = "00:00-00:00"\n')  # no quiet hours, so the real clock can't make this flaky
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        script = os.path.join(HOOKS, "ram_greeting.py")
        payload = json.dumps({"hook_event_name": "SessionStart", "source": "startup", "session_id": "s1"})
        first = subprocess.run([sys.executable, script], input=payload, capture_output=True, text=True, timeout=30,
                               env=env)
        out = json.loads(first.stdout)["hookSpecificOutput"]
        self.assertEqual((first.returncode, out["hookEventName"]), (0, "SessionStart"))
        self.assertIn("Ram (the user's chief of staff)", out["additionalContext"])
        second = subprocess.run([sys.executable, script], input=payload, capture_output=True, text=True, timeout=30,
                                env=env)
        self.assertEqual((second.returncode, second.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
