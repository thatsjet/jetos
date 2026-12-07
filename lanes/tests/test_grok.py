"""Tests for the Grok lane. Nothing here touches the network or the real Keychain."""
import io
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jetos_grok as g  # noqa: E402

KEY = "test-key-not-real"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_returning(payload, seen=None):
    def opener(req, timeout):
        if seen is not None:
            seen.append(req)
        return FakeResponse(json.dumps(payload).encode())
    return opener


def answer(text):
    return {"choices": [{"message": {"content": text}}]}


class Ask(unittest.TestCase):
    def test_a_question_gets_the_answer_text(self):
        seen = []
        out = g.ask("say hi", key_reader=lambda: KEY, opener=opener_returning(answer(" hi there "), seen))
        self.assertEqual(out, "hi there")
        body = json.loads(seen[0].data)
        self.assertEqual(body["model"], g.MODEL)
        self.assertEqual(body["messages"], [{"role": "user", "content": "say hi"}])
        self.assertEqual(seen[0].get_header("Authorization"), f"Bearer {KEY}")
        self.assertEqual(seen[0].full_url, g.URL)

    def test_model_tokens_and_system_are_passed(self):
        seen = []
        g.ask("q", model="grok-x", max_tokens=9, system="be brief", key_reader=lambda: KEY,
              opener=opener_returning(answer("a"), seen))
        body = json.loads(seen[0].data)
        self.assertEqual((body["model"], body["max_tokens"]), ("grok-x", 9))
        self.assertEqual(body["messages"][0], {"role": "system", "content": "be brief"})

    def test_a_secret_is_never_sent(self):
        seen = []
        for q in ("my key is sk-" + "a" * 30, "token ghp_" + "b" * 36, "AKIA" + "C" * 16):
            with self.assertRaises(g.GrokError):
                g.ask(q, key_reader=lambda: KEY, opener=opener_returning(answer("x"), seen))
        self.assertEqual(seen, [])

    def test_errors_never_echo_the_key(self):
        def unauthorized(req, timeout):
            raise urllib.error.HTTPError(g.URL, 401, "nope", {}, None)
        with self.assertRaises(g.GrokError) as cm:
            g.ask("q", key_reader=lambda: KEY, opener=unauthorized)
        self.assertIn("HTTP 401", str(cm.exception))
        self.assertNotIn(KEY, str(cm.exception))

    def test_bad_answers_are_errors(self):
        for payload in ({}, {"choices": []}, answer("   "), {"choices": [{"message": {}}]}):
            with self.assertRaises(g.GrokError):
                g.ask("q", key_reader=lambda: KEY, opener=opener_returning(payload))

    def test_an_unreachable_server_is_an_error(self):
        def down(req, timeout):
            raise urllib.error.URLError("no route")
        with self.assertRaises(g.GrokError) as cm:
            g.ask("q", key_reader=lambda: KEY, opener=down)
        self.assertIn("couldn't reach xAI", str(cm.exception))


class Key(unittest.TestCase):
    def test_a_missing_key_says_how_to_add_it(self):
        fake = mock.Mock(return_value=mock.Mock(returncode=44, stdout=""))
        with self.assertRaises(g.GrokError) as cm:
            g.api_key(run=fake)
        self.assertIn("bin/jetos grok setup", str(cm.exception))
        self.assertEqual(fake.call_args[0][0][:4], ["security", "find-generic-password", "-s", g.KEYCHAIN_SERVICE])


class Cli(unittest.TestCase):
    def test_no_question_prints_usage(self):
        with mock.patch("sys.stderr", new=io.StringIO()) as err:
            self.assertEqual(g.main([]), 2)
        self.assertIn("bin/jetos grok", err.getvalue())

    def test_setup_names_the_keychain_service(self):
        with mock.patch("sys.stdout", new=io.StringIO()) as out:
            self.assertEqual(g.main(["setup"]), 0)
        self.assertIn(g.KEYCHAIN_SERVICE, out.getvalue())

    def test_a_dash_reads_the_question_from_stdin(self):
        with mock.patch.object(g, "ask", return_value="ok") as asked, \
                mock.patch("sys.stdin", new=io.StringIO("a long brief\nover two lines\n")), \
                mock.patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(g.main(["-", "--model", "grok-x"]), 0)
        self.assertEqual(asked.call_args[0][0], "a long brief\nover two lines")
        self.assertEqual(asked.call_args[1]["model"], "grok-x")

    def test_a_failure_exits_one_with_a_message(self):
        with mock.patch.object(g, "ask", side_effect=g.GrokError("boom")), \
                mock.patch("sys.stderr", new=io.StringIO()) as err:
            self.assertEqual(g.main(["hi"]), 1)
        self.assertIn("grok: boom", err.getvalue())


if __name__ == "__main__":
    unittest.main()
