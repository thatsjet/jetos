"""Tests for reading the triage doctrine (ISA ISC-32): the YAML subset it uses, and refusing everything else."""
import textwrap

from helpers import RamCase
import doctrine as d

DOCTRINE = textwrap.dedent("""\
    ---
    version: 1.2.0
    mode: drafts-only   # never sends
    owner:
      name: someone
    rules:
      # newsletters first
      - match:
          sender_regex: '(?i)@news\\.example\\.com$'
        class: no-action-file
        label: FYI
      - match: { subject_regex: "invoice|receipt", category: updates }
        class: no-action-file
        label: "Receipts"
      - class: needs-reply
        match:
          sender_regex: ^pat@example\\.org$
          subject_regex: "\\\\bquestion\\\\b"
      - match:
          category: CATEGORY_HUMAN-DIRECT
        class: needs-jet-decision
    ---

    # Prose below the frontmatter is ignored.
    """)


def mail(sender="", subject="", labels=()):
    return {"threadId": "t", "sender": sender, "subject": subject, "labelIds": list(labels)}


class Parsing(RamCase):
    def test_the_documented_shape_parses(self):
        doc = d.load_text(DOCTRINE)
        self.assertEqual((doc.version, doc.mode, len(doc.rules), doc.skipped), ("1.2.0", "drafts-only", 4, []))
        self.assertEqual(doc.rules[1].category, "CATEGORY_UPDATES")
        self.assertEqual(doc.rules[1].label, "Receipts")
        self.assertEqual(doc.rules[0].brief, "sender=(?i)@news\\.example\\.com$")
        self.assertEqual(doc.rules[2].subject.pattern, "\\bquestion\\b")

    def test_scalars_quotes_and_comments(self):
        self.assertEqual(d.scalar("'it''s'  # note", 1), "it's")
        self.assertEqual(d.scalar('"a\\tb\\\\s\\s"', 1), "a\tb\\s\\s")
        self.assertEqual(d.scalar("plain value # trailing", 1), "plain value")
        self.assertEqual(d.scalar("a#b", 1), "a#b")
        for bad in ('"open', "'x' extra", "| block"):
            with self.assertRaises(d.DoctrineError):
                d.scalar(bad, 1)

    def test_inline_maps_keep_commas_and_braces_inside_quotes(self):
        self.assertEqual(d.flow_map('{ subject_regex: "a{2,}, b", category: social } # c', 1),
                         {"subject_regex": "a{2,}, b", "category": "social"})
        for bad in ("{ a: 1", "{ a: 1 } trailing", "{ novalue }"):
            with self.assertRaises(d.DoctrineError):
                d.flow_map(bad, 1)

    def test_structural_errors_fail_the_whole_file(self):
        cases = {
            "no frontmatter": "version: 1\nrules: []\n",
            "never closed": "---\nrules: []\n",
            "tab indent": "---\nrules:\n\t- match: {category: x}\n---\n",
            "no rules key": "---\nversion: 1\n---\n",
            "rules is a scalar": "---\nrules: everything\n---\n",
            "item without dash": "---\nrules:\n  match: {category: x}\n---\n",
            "duplicate key": "---\nrules:\n  - class: keep-inbox\n    class: needs-reply\n---\n",
            "too deep": "---\nrules:\n  - match:\n      category:\n        deeper: x\n---\n",
            "bad key line": "---\nrules:\n  - just text\n---\n",
        }
        for name, text in cases.items():
            with self.assertRaises(d.DoctrineError, msg=name):
                d.load_text(text)

    def test_one_bad_rule_is_skipped_and_the_rest_run(self):
        doc = d.load_text("---\nrules:\n  - match: {category: x}\n    class: maybe\n"
                          "  - match: {sender_regex: '(unclosed'}\n    class: keep-inbox\n"
                          "  - match: {sender_regex: '(?x) a'}\n    class: keep-inbox\n"
                          "  - match: {colour: red}\n    class: keep-inbox\n"
                          "  - match: {category: social}\n    class: keep-inbox\n---\n")
        self.assertEqual([r.n for r in doc.rules], [5])
        self.assertEqual(len(doc.skipped), 4)
        self.assertIn('class "maybe"', doc.skipped[0])
        self.assertIn("invalid sender_regex", doc.skipped[1])
        self.assertIn('"(?x)"', doc.skipped[2])
        self.assertIn('unknown match key "colour"', doc.skipped[3])

    def test_every_rule_failing_fails_the_doctrine(self):
        with self.assertRaises(d.DoctrineError):
            d.load_text("---\nrules:\n  - match: {category: x}\n---\n")

    def test_empty_rules_is_a_valid_doctrine_that_matches_nothing(self):
        self.assertEqual(d.load_text("---\nrules: []\n---\n").rules, [])


class Classify(RamCase):
    def setUp(self):
        super().setUp()
        self.rules = d.load_text(DOCTRINE).rules

    def test_first_match_wins_and_every_condition_must_hold(self):
        self.assertEqual(d.classify(mail("digest@NEWS.example.com"), self.rules),
                         ("no-action-file", "rule:1:sender=(?i)@news\\.example\\.com$", "FYI"))
        self.assertEqual(d.classify(mail(subject="Your Invoice"), self.rules)[0], "needs-jet-decision")
        self.assertEqual(d.classify(mail(subject="Your Invoice", labels=["category_updates"]), self.rules)[:2],
                         ("no-action-file", "rule:2:subject=invoice|receipt+cat=updates"))
        self.assertEqual(d.classify(mail("pat@example.org", "A question for you"), self.rules)[0], "needs-reply")
        self.assertEqual(d.classify(mail("pat@example.org", "Questions"), self.rules)[1], "default:unmatched")

    def test_when_two_rules_match_the_earlier_one_decides(self):
        rules = d.load_text("---\nrules:\n  - match: {sender_regex: example}\n    class: keep-inbox\n"
                            "  - match: {sender_regex: '@example\\.com$'}\n    class: no-action-file\n---\n").rules
        self.assertEqual(d.classify(mail("a@example.com"), rules)[:2], ("keep-inbox", "rule:1:sender=example"))

    def test_unmatched_and_odd_input_go_to_the_owner(self):
        self.assertEqual(d.classify({"sender": 5, "labelIds": "INBOX"}, self.rules),
                         ("needs-jet-decision", "default:unmatched", None))
        self.assertEqual(d.classify(mail("x@example.net", labels=["CATEGORY_HUMAN-DIRECT"]), self.rules)[0],
                         "needs-jet-decision")
