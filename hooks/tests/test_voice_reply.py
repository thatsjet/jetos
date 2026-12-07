"""Tests for the voice Stop hook (ISA ISC-30): speak the 🗣️ line in the background, or stay silent."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HOOKS)
import voice_reply as vr  # noqa: E402
import jetos_voice  # noqa: E402  (voice_reply put voice/ on the path)

REPLY = "Done.\n\n🗣️ Assistant: The mini is awake and the watchdog is quiet."


class VoiceReply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JETOS_CONFIG_DIR": self.tmp.name, "JETOS_STATE_DIR": self.tmp.name})
        self.env.start()
        os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
        os.environ.pop("JETOS_HEADLESS", None)
        self.spoken = mock.patch.object(jetos_voice, "speak_in_background")
        self.say = self.spoken.start()

    def tearDown(self):
        self.spoken.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_the_closer_is_spoken_in_the_background(self):
        self.assertIsNone(vr.check({"last_assistant_message": REPLY}))
        self.say.assert_called_once_with("The mini is awake and the watchdog is quiet.")

    def test_silence_when_voice_is_off(self):
        jetos_voice.set_enabled(False)
        vr.check({"last_assistant_message": REPLY})
        self.say.assert_not_called()

    def test_silence_without_a_closer_or_a_message(self):
        vr.check({"last_assistant_message": "No closer."})
        vr.check({})
        self.say.assert_not_called()

    def test_silence_in_headless_runs(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            vr.check({"last_assistant_message": REPLY})
        self.say.assert_not_called()

    def test_as_claude_code_runs_it_with_voice_off(self):
        jetos_voice.set_enabled(False)
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "voice_reply.py")],
                           input=json.dumps({"hook_event_name": "Stop", "last_assistant_message": REPLY}),
                           capture_output=True, text=True, timeout=30, env={**os.environ})
        self.assertEqual((p.returncode, p.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
