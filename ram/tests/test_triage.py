"""Tests for Ram's mail pre-sort (ISA ISC-32): proposal rows, idempotent re-runs, metrics, and failing safe."""
import json
import os

from helpers import RamCase
import triage as t

DOCTRINE = ("---\nversion: 0.1.0\nmode: drafts-only\nrules:\n"
            "  - match: {sender_regex: '@shop\\.example\\.com>?$'}\n    class: no-action-file\n    label: Receipts\n"
            "  - match: {subject_regex: 'can you'}\n    class: needs-reply\n"
            "  - match: {category: personal}\n    class: keep-inbox\n---\n")
MAIL = [
    {"threadId": "t1", "sender": "Orders <orders@shop.example.com>", "subject": "Your order shipped",
     "labelIds": ["INBOX"]},
    {"threadId": "t2", "sender": "Sam Rivera <sam@example.net>", "subject": "Can you look at the draft?"},
    {"id": "t3", "sender": "Lee <lee@example.org>", "subject": "Photos", "labelIds": ["category_personal"]},
    {"threadId": "t4", "sender": "Unknown <who@unknown.example>", "subject": "Hello"},
    {"sender": "no id at all"},
    "not a thread",
]


class Classify(RamCase):
    def run_triage(self, mail=MAIL, as_of="2027-01-04"):
        path = self.write("mail.json", mail)
        return self.cli(t.main, "classify", "--mail-json", path, "--as-of", as_of)

    def rows(self, as_of="2027-01-04"):
        return [json.loads(line) for line in self.read("state", "ram", "triage", f"{as_of}.jsonl").splitlines()]

    def test_rows_follow_the_doctrine_and_carry_proposals_only(self):
        self.write("data/TriageDoctrine.md", DOCTRINE)
        code, out, err = self.run_triage()
        self.assertEqual(code, 0)
        rows = {r["threadId"]: r for r in self.rows()}
        self.assertEqual({k: r["class"] for k, r in rows.items()},
                         {"t1": "no-action-file", "t2": "needs-reply", "t3": "keep-inbox", "t4": "needs-jet-decision"})
        self.assertEqual(rows["t1"]["proposed_label"], "Receipts")
        self.assertEqual(rows["t2"]["draft_status"], "pending")
        self.assertEqual(rows["t4"]["reason"], "default:unmatched")
        self.assertEqual(list(rows["t1"]), ["ts", "threadId", "sender", "subject", "class", "reason",
                                            "proposed_label"])
        self.assertIn("2 input row(s) had no threadId or id", err)
        self.assertIn("doctrine: v0.1.0 (drafts-only) — 3 rule(s)", out)
        self.assertIn("* needs-reply", out)

    def test_a_rerun_adds_only_new_threads_and_metrics_keep_one_row_a_day(self):
        self.write("data/TriageDoctrine.md", DOCTRINE)
        self.run_triage()
        code, out, _ = self.run_triage(MAIL + [{"threadId": "t5", "sender": "a@shop.example.com", "subject": "x"}])
        self.assertIn("1 new, 4 already triaged today", out)
        self.assertEqual(len(self.rows()), 5)
        self.run_triage([], as_of="2027-01-05")
        self.assertEqual(self.read("state", "ram", "triage", "2027-01-05.jsonl"), "")
        metrics = [json.loads(line) for line in self.read("state", "ram", "metrics.jsonl").splitlines()]
        self.assertEqual(metrics, [
            {"date": "2027-01-04", "triaged": 5, "no_action": 2, "needs_reply": 1, "needs_jet": 1, "kept": 1},
            {"date": "2027-01-05", "triaged": 0, "no_action": 0, "needs_reply": 0, "needs_jet": 0, "kept": 0}])

    def test_corrupt_history_is_kept_and_counted_honestly(self):
        self.write("data/TriageDoctrine.md", DOCTRINE)
        self.write("state/ram/metrics.jsonl", "garbage line\n")
        self.write("state/ram/triage/2027-01-04.jsonl",
                   '{"threadId":"t1","class":"keep-inbox"}\n{"threadId":"t1","class":"needs-reply"}\nnot json\n')
        code, _, err = self.run_triage()
        self.assertEqual(code, 0)
        self.assertIn("1 unparseable line(s)", err)
        self.assertIn("kept as it is", err)
        metrics = self.read("state", "ram", "metrics.jsonl").splitlines()
        self.assertEqual(metrics[0], "garbage line")
        self.assertEqual(json.loads(metrics[1])["triaged"], 4)  # t1 once (its first row), then t2, t3, t4
        self.assertEqual(json.loads(metrics[1])["kept"], 2)

    def test_a_missing_doctrine_fails_safe(self):
        code, out, err = self.run_triage()
        self.assertEqual(code, 0)
        self.assertIn("FAIL-SAFE", err)
        self.assertIn("doctrine file not found", out)
        self.assertEqual({r["class"] for r in self.rows()}, {"needs-jet-decision"})

    def test_an_unparseable_doctrine_fails_safe(self):
        self.write("data/TriageDoctrine.md", "---\nrules:\n\t- broken\n---\n")
        code, out, err = self.run_triage()
        self.assertEqual(code, 0)
        self.assertIn("tab is used for indentation", err)
        self.assertEqual({r["class"] for r in self.rows()}, {"needs-jet-decision"})

    def test_bad_input_is_an_error_and_writes_nothing(self):
        for mail, message in ((None, "not found"), ('{"threadId": 1}', "array of threads"), ("{oops", "not valid JSON")):
            path = os.path.join(self.tmp.name, "missing.json") if mail is None else self.write("bad.json", mail)
            code, _, err = self.cli(t.main, "classify", "--mail-json", path, "--as-of", "2027-01-04")
            self.assertEqual(code, 1)
            self.assertIn(message, err)
        self.assertFalse(os.path.exists(self.state))
        for argv, message in ((("classify",), "needs --mail-json"), (("sort",), 'unknown command "sort"'),
                              (("classify", "--mail-json", "x", "--as-of", "2027-13-01"), "real YYYY-MM-DD"),
                              (("classify", "--bogus"), 'unknown argument "--bogus"')):
            code, _, err = self.cli(t.main, *argv)
            self.assertEqual(code, 1, argv)
            self.assertIn(message, err)

    def test_the_engine_has_no_way_to_touch_mail(self):
        """Drafts only, enforced by structure: nothing in Ram's engines can open a network connection."""
        ram = os.path.dirname(os.path.abspath(t.__file__))
        for name in os.listdir(ram):
            if name.endswith(".py"):
                with open(os.path.join(ram, name), encoding="utf-8") as f:
                    source = f.read()
                for banned in ("import urllib", "import http", "import socket", "import smtplib", "import subprocess",
                               "from urllib", "from http", "import requests"):
                    self.assertNotIn(banned, source, f"{name} must stay local-only")
