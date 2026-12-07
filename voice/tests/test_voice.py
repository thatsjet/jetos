"""Tests for JetOS voice (ISA ISC-30). No test calls ElevenLabs or plays audio: providers and players are fakes."""
import calendar
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import jetos_voice as v  # noqa: E402

AUDIO = b"ID3" + b"\x00" * 300


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JETOS_CONFIG_DIR": self.tmp.name, "JETOS_STATE_DIR": self.tmp.name})
        self.env.start()
        # These tests use fake providers and players, so they may run speak(); the silence switch is for real runs.
        os.environ.pop("JETOS_VOICE_DISABLED", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write_config(self, text):
        with open(v.config_path(), "w") as f:
            f.write(text)

    def log_rows(self):
        path = os.path.join(self.tmp.name, "voice.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f]


class Text(unittest.TestCase):
    def test_the_last_closer_without_its_prefix(self):
        reply = "Answer.\n\n🗣️ Assistant: First.\nmore\n🗣️ Assistant: The mini is awake."
        self.assertEqual(v.closer_text(reply), "The mini is awake.")
        self.assertEqual(v.closer_text("🗣️ Plain spoken line."), "Plain spoken line.")
        self.assertIsNone(v.closer_text("No closer here."))
        self.assertIsNone(v.closer_text("🗣️ Assistant:   "))

    def test_pronunciations_replace_whole_words_only(self):
        rules = {**v.PRONOUNCE, "example.org": "example dot org", "example.net": "example dot net"}
        said = v.pronounce("Email support@example.org or see example.net about JetOS.", rules)
        self.assertEqual(said, "Email support@example dot org or see example dot net about jet oh ess.")
        self.assertEqual(v.pronounce("notjetos and jetosx stay", rules), "notjetos and jetosx stay")

    def test_no_personal_pronunciations_are_built_in(self):
        self.assertEqual(sorted(v.PRONOUNCE), ["JetOS", "jetos"])


class ElevenLabsProvider(unittest.TestCase):
    def test_the_request_matches_what_lifeos_sent(self):
        req = v.ElevenLabs("k-123").request("Hello", v.DEFAULTS)
        self.assertEqual(req.full_url, "https://api.elevenlabs.io/v1/text-to-speech/nPczCjzI2devNBz1zQrb")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Xi-api-key"), "k-123")
        body = json.loads(req.data)
        self.assertEqual(body["model_id"], "eleven_turbo_v2_5")
        self.assertEqual(body["voice_settings"], {"stability": 0.35, "similarity_boost": 0.8, "style": 0.9, "speed": 1.1})

    def test_audio_comes_back(self):
        provider = v.ElevenLabs("k", opener=lambda req, timeout: FakeResponse(AUDIO))
        self.assertEqual(provider.synthesize("hi", v.DEFAULTS), AUDIO)

    def test_failures_become_voice_errors(self):
        def http_401(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 401, "no", {}, None)

        def offline(req, timeout):
            raise urllib.error.URLError("down")

        for opener, words in ((http_401, "HTTP 401"), (offline, "couldn't reach"),
                              (lambda req, timeout: FakeResponse(b"x"), "no audio")):
            with self.assertRaises(v.VoiceError) as e:
                v.ElevenLabs("k", opener=opener).synthesize("hi", v.DEFAULTS)
            self.assertIn(words, str(e.exception))


class LocalCommandProvider(unittest.TestCase):
    def test_a_local_command_returns_audio(self):
        script = "import sys; sys.stdin.read(); sys.stdout.buffer.write(b'RIFF' + b'x' * 200)"
        audio = v.CommandVoice([sys.executable, "-c", script]).synthesize("hello", v.DEFAULTS)
        self.assertTrue(audio.startswith(b"RIFF"))
        self.assertEqual(v.audio_suffix(audio), ".wav")
        self.assertEqual(v.audio_suffix(AUDIO), ".mp3")

    def test_command_failures_become_voice_errors(self):
        with self.assertRaises(v.VoiceError):
            v.CommandVoice([])
        with self.assertRaises(v.VoiceError):
            v.CommandVoice([sys.executable, "-c", "import sys; sys.exit(3)"]).synthesize("x", v.DEFAULTS)
        with self.assertRaises(v.VoiceError):
            v.CommandVoice(["/nonexistent/voice-binary"]).synthesize("x", v.DEFAULTS)


class Settings(Env):
    def test_defaults_then_overrides(self):
        self.assertEqual(v.load_settings()[0], v.DEFAULTS)
        self.write_config('provider = "command"\ncommand = ["piper"]\nspeed = 1\nstability = true\n'
                          '[pronounce]\nRam = "Rahm"\n')
        s, rules = v.load_settings()
        self.assertEqual((s["provider"], s["command"], s["speed"]), ("command", ["piper"], 1))
        self.assertEqual(s["stability"], 0.35)  # true is not a number
        self.assertEqual(rules["Ram"], "Rahm")
        self.assertEqual(rules["JetOS"], "jet oh ess")
        self.assertNotIn("example.org", rules)

    def test_pronunciations_come_from_the_config_pronounce_table(self):
        self.assertEqual(v.load_settings()[1], v.PRONOUNCE)
        self.write_config('[pronounce]\n"example.org" = "example dot org"\n"example.net" = "example dot net"\n')
        rules = v.load_settings()[1]
        self.assertEqual(rules["example.org"], "example dot org")
        self.assertEqual(rules["example.net"], "example dot net")
        self.assertEqual(rules["jetos"], "jet oh ess")

    def test_on_and_off_do_not_touch_the_settings_file(self):
        self.write_config("speed = 1.2\n")
        v.set_enabled(False)
        self.assertFalse(v.load_settings()[0]["enabled"])
        v.set_enabled(True)
        self.assertTrue(v.load_settings()[0]["enabled"])
        with open(v.config_path()) as f:
            self.assertEqual(f.read(), "speed = 1.2\n")

    def test_the_provider_is_chosen_by_settings(self):
        self.assertIsInstance(v.provider_for({**v.DEFAULTS, "provider": "command", "command": ["x"]}), v.CommandVoice)
        with self.assertRaises(v.VoiceError):
            v.provider_for({**v.DEFAULTS, "provider": "parrot"})


class Speak(Env):
    def test_a_spoken_reply_is_logged(self):
        heard = []
        provider = mock.Mock(synthesize=mock.Mock(return_value=AUDIO))
        self.write_config('[pronounce]\n"example.org" = "example dot org"\n')
        ok = v.speak("Check example.org.", provider=provider, player=lambda audio, vol: heard.append((audio, vol)))
        self.assertTrue(ok)
        self.assertEqual(provider.synthesize.call_args.args[0], "Check example dot org.")
        self.assertEqual(heard, [(AUDIO, 0.8)])
        self.assertEqual([r["ok"] for r in self.log_rows()], [True])

    def test_a_failure_is_logged_and_alerts(self):
        alerts = []
        provider = mock.Mock(synthesize=mock.Mock(side_effect=v.VoiceError("ElevenLabs said HTTP 401")))
        ok = v.speak("Hi.", provider=provider, player=lambda a, b: None, alert=alerts.append)
        self.assertFalse(ok)
        self.assertEqual(alerts, ["ElevenLabs said HTTP 401"])
        self.assertEqual(self.log_rows()[0]["error"], "ElevenLabs said HTTP 401")

    def test_a_missing_key_alerts_too(self):
        alerts = []
        with mock.patch.object(v, "api_key", side_effect=v.VoiceError("no ElevenLabs key in the Keychain")):
            self.assertFalse(v.speak("Hi.", player=lambda a, b: None, alert=alerts.append))
        self.assertIn("Keychain", alerts[0])

    def test_voice_off_or_empty_text_does_nothing(self):
        provider = mock.Mock()
        v.set_enabled(False)
        self.assertFalse(v.speak("Hi.", provider=provider))
        v.set_enabled(True)
        self.assertFalse(v.speak("   ", provider=provider))
        provider.synthesize.assert_not_called()
        self.assertEqual(self.log_rows(), [])

    def test_long_text_is_capped(self):
        provider = mock.Mock(synthesize=mock.Mock(return_value=AUDIO))
        v.speak("word " * 200, provider=provider, player=lambda a, b: None)
        self.assertLessEqual(len(provider.synthesize.call_args.args[0]), v.MAX_CHARS)


class Report(Env):
    def write_log(self, rows):
        with open(os.path.join(self.tmp.name, "voice.jsonl"), "w") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")

    def test_failure_rate_over_the_window(self):
        now = calendar.timegm(time.strptime("2026-12-06T12:00:00Z", "%Y-%m-%dT%H:%M:%SZ"))
        self.write_log([{"ts": "2026-12-06T11:00:00Z", "ok": True}, {"ts": "2026-12-05T11:00:00Z", "ok": False},
                        {"ts": "2026-12-01T11:00:00Z", "ok": True}, {"ts": "2026-11-20T11:00:00Z", "ok": False},
                        {"ts": "garbage"}])
        r = v.report(7, now=now)
        self.assertEqual((r["attempts"], r["failed"]), (3, 1))
        self.assertAlmostEqual(r["rate"], 1 / 3)

    def test_no_attempts_is_zero(self):
        self.assertEqual(v.report(7)["attempts"], 0)


class Silence(Env):
    def test_the_silence_switch_stops_speech_before_any_provider_or_process(self):
        provider = mock.Mock()
        with mock.patch.dict(os.environ, {"JETOS_VOICE_DISABLED": "1"}), \
                mock.patch.object(v.subprocess, "Popen") as popen:
            self.assertFalse(v.speak("Hi.", provider=provider, player=lambda a, b: None))
            v.speak_in_background("Hi.")
        provider.synthesize.assert_not_called()
        popen.assert_not_called()
        self.assertEqual(self.log_rows(), [])

    def test_a_test_run_can_never_start_real_speech_even_with_the_switch_off(self):
        os.environ.pop("JETOS_VOICE_DISABLED", None)  # the 2026-12-06 bug: a test cleared its environment
        with mock.patch.object(v.subprocess, "Popen") as popen:
            v.speak_in_background("Hi.")
        popen.assert_not_called()
        with self.assertRaises(v.VoiceError):
            v.play(AUDIO, 0.5)

    def test_every_check_run_is_silenced(self):
        sys.path.insert(0, os.path.join(HERE, "..", "..", "check"))
        import runner
        self.assertEqual(runner.clean_env()["JETOS_VOICE_DISABLED"], "1")


class Player(Env):
    def test_only_a_real_player_is_ever_stopped(self):
        pid_file = os.path.join(self.tmp.name, "voice-player.pid")
        with open(pid_file, "w") as f:
            f.write(str(os.getpid()))  # this test process is python, not afplay: it must survive
        self.assertFalse(v.stop_previous_player(pid_file))
        with open(pid_file, "w") as f:
            f.write("not a pid")
        self.assertFalse(v.stop_previous_player(pid_file))
        self.assertFalse(v.stop_previous_player(os.path.join(self.tmp.name, "missing.pid")))


class Cli(Env):
    def test_setup_needs_a_terminal(self):
        with mock.patch.object(sys, "stdin", io.StringIO("")), mock.patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(v.main(["setup"]), 2)

    def test_on_off_and_usage(self):
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(v.main(["off"]), 0)
            self.assertFalse(v.load_settings()[0]["enabled"])
            self.assertEqual(v.main(["on"]), 0)
        with mock.patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(v.main([]), 2)


if __name__ == "__main__":
    unittest.main()
