"""Tests for the rules lint (ISA ISC-2, check/rules.py) and `jetos check rules` (check/runner.py)."""
import os
import shutil
import sys
import tempfile
import unittest

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, CHECK)
import rules  # noqa: E402
import runner  # noqa: E402

ROOT = os.path.abspath(os.path.join(CHECK, ".."))
CHECKS = ("hooks", "secrets")


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class TempRepo(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        write(self.root, "hooks/guard.py", "")
        write(self.root, "bin/jetos", "")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def lint(self, text):
        return rules.lint(text, self.root, CHECKS)


class Blocks(unittest.TestCase):
    def test_items_paragraphs_continuations_headings_and_fences(self):
        text = ("# Title\n\nIntro paragraph\nthat wraps.\n\n## Hard rules\n\n- first item\n  continues here\n"
                "1. second item\n\n```\n- not an item, it's code\n```\n\n## Elsewhere\n\n* third\n")
        got = [(b.line, b.text, b.is_item, b.in_rules) for b in rules.blocks(text)]
        self.assertEqual(got, [(3, "Intro paragraph that wraps.", False, False),
                               (8, "first item continues here", True, True),
                               (10, "second item", True, True),
                               (18, "third", True, False)])

    def test_what_counts_as_a_rule(self):
        def rule(text, is_item=True, in_rules=False):
            return rules.is_rule(rules.Block(1, text, is_item, in_rules))
        self.assertTrue(rule("anything at all", in_rules=True))
        self.assertTrue(rule("Never do X."))
        self.assertTrue(rule("You must do X."))
        self.assertTrue(rule("Don’t do X.", is_item=False))
        self.assertTrue(rule("Do not do X."))
        self.assertFalse(rule("`bin/jetos budget` breaks down always-loaded words."))
        self.assertFalse(rule("Run `never-ending --always` for logs."))
        self.assertFalse(rule("Plain routing line.", is_item=True))
        self.assertFalse(rule("A paragraph under rules.", is_item=False, in_rules=True))
        self.assertTrue(rules.RULE_HEADING.search("## Reply format"))
        self.assertTrue(rules.RULE_HEADING.search("## Hard rules"))
        self.assertFalse(rules.RULE_HEADING.search("## Where things are"))


class Lint(TempRepo):
    def test_tagged_rules_pass(self):
        r = self.lint("## Rules\n\n- Guarded. (enforced: hooks/guard.py)\n- Scanned. (enforced: bin/jetos check secrets)\n"
                      "- Both. (enforced: hooks/guard.py, bin/jetos check hooks)\n- A call. (judgment)\n"
                      "- Folder too. (enforced: hooks)\n")
        self.assertEqual((r.rules, r.judgment, r.problems), (5, 1, []))

    def test_an_untagged_rule_fails_and_is_listed(self):
        r = self.lint("## Rules\n\n- Never do the thing.\n")
        self.assertEqual(r.untagged, ["line 3: Never do the thing."])
        self.assertIn("line 3 is a rule with no enforcer", r.problems[0])
        self.assertIn("(judgment)", r.problems[0])

    def test_a_rule_outside_a_rules_section_still_needs_a_tag(self):
        r = self.lint("## Where things are\n\n- `bin/jetos x`: does x.\n- Always run x first.\n\nYou must not skip x.\n")
        self.assertEqual(r.rules, 2)
        self.assertEqual([u.split(":")[0] for u in r.untagged], ["line 4", "line 6"])

    def test_the_tag_must_end_the_rule(self):
        r = self.lint("## Rules\n\n- (enforced: hooks/guard.py) Never do it here.\n")
        self.assertEqual(len(r.untagged), 1)

    def test_a_tag_on_a_continuation_line_counts(self):
        r = self.lint("## Rules\n\n- Never do the thing that is long enough\n  to wrap. (enforced: hooks/guard.py)\n")
        self.assertEqual((r.rules, r.problems), (1, []))

    def test_tagged_paths_must_exist_inside_the_repo(self):
        text = ("## Rules\n\n- A. (enforced: hooks/gone.py)\n- B. (enforced: /etc/hosts)\n- C. (enforced: ../x.py)\n"
                "- D. (enforced: ~/x.py)\n- E. (enforced: hooks/guard.py, hooks/gone.py)\n- F. (enforced: )\n")
        problems = "\n".join(self.lint(text).problems)
        self.assertIn("line 3 names hooks/gone.py, which doesn't exist", problems)
        self.assertIn("line 4 names /etc/hosts, which isn't a path inside this repo", problems)
        self.assertIn("line 5 names ../x.py, which isn't a path inside this repo", problems)
        self.assertIn("line 6 names ~/x.py, which isn't a path inside this repo", problems)
        self.assertIn("line 7 names hooks/gone.py", problems)
        self.assertIn("line 8 names an empty enforcer", problems)

    def test_a_check_must_be_one_jetos_check_runs(self):
        problems = "\n".join(self.lint("## Rules\n\n- A. (enforced: bin/jetos check vibes)\n"
                                       "- B. (enforced: bin/jetos check)\n").problems)
        self.assertIn("line 3 names `bin/jetos check vibes`, but the checks are: hooks, secrets", problems)
        self.assertIn("line 4 names `bin/jetos check`", problems)
        os.unlink(os.path.join(self.root, "bin", "jetos"))
        self.assertIn("bin/jetos, which doesn't exist",
                      "\n".join(self.lint("## Rules\n\n- A. (enforced: bin/jetos check hooks)\n").problems))

    def test_code_is_not_prose(self):
        r = self.lint("## Notes\n\n```\nnever run this\n```\n\nUse `--never-cache` with `always`.\n")
        self.assertEqual(r.rules, 0)


class CheckRules(TempRepo):
    def claude_md(self, text):
        write(self.root, "claude/CLAUDE.md", text)

    def check(self, core=None):
        return runner.check_rules(self.root, core=core or os.path.join(self.root, "no-core.md"))

    def test_a_good_file_passes(self):
        self.claude_md("# JetOS\n\n## Hard rules\n\n- Never X. (enforced: hooks/guard.py)\n- Y. (judgment)\n")
        r = self.check()
        self.assertTrue(r.ok, r.details)
        self.assertEqual(r.summary, "claude/CLAUDE.md: 2 rules name their enforcer (1 judgment); no core.md on this "
                                    "machine")

    def test_a_missing_file_or_one_with_no_rules_fails(self):
        self.assertFalse(self.check().ok)
        self.claude_md("# JetOS\n\nJust a routing table.\n")
        r = self.check()
        self.assertFalse(r.ok)
        self.assertIn("has no rule lines the lint can see", "\n".join(r.details))

    def test_an_untagged_or_badly_tagged_rule_fails(self):
        self.claude_md("## Rules\n\n- Never X.\n- Y. (enforced: hooks/gone.py)\n")
        r = self.check()
        self.assertFalse(r.ok)
        self.assertEqual(len(r.details), 2)

    def test_too_many_judgment_rules_fail(self):
        n = rules.MAX_JUDGMENT
        self.claude_md("## Rules\n\n" + "".join(f"- Call {i}. (judgment)\n" for i in range(n)))
        self.assertTrue(self.check().ok)
        self.claude_md("## Rules\n\n" + "".join(f"- Call {i}. (judgment)\n" for i in range(n + 1)))
        r = self.check()
        self.assertFalse(r.ok)
        self.assertIn(f"has {n + 1} (judgment) rules, over {n}", "\n".join(r.details))

    def test_core_md_is_reported_but_never_fails(self):
        self.claude_md("## Rules\n\n- Never X. (enforced: hooks/guard.py)\n")
        write(self.root, "core/core.md", "# Core\n\n## Hard rules\n\n- Never Z.\n- W. (enforced: hooks/gone.py)\n"
                                         "- V. (enforced: hooks/guard.py)\n")
        r = self.check(core=os.path.join(self.root, "core", "core.md"))
        self.assertTrue(r.ok, r.details)
        self.assertIn("core.md: 3 rules, 1 untagged (reported, never failed)", r.summary)
        self.assertEqual(len(r.details), 2)
        self.assertTrue(all(d.startswith("core.md (reported only) ") for d in r.details))

    def test_the_default_core_path_follows_the_memory_folder(self):
        old = os.environ.get("JETOS_MEMORY_DIR")
        os.environ["JETOS_MEMORY_DIR"] = self.root
        try:
            self.assertEqual(runner.core_path(), os.path.join(self.root, "core.md"))
        finally:
            if old is None:
                del os.environ["JETOS_MEMORY_DIR"]
            else:
                os.environ["JETOS_MEMORY_DIR"] = old

    def test_the_real_claude_md_passes(self):
        r = runner.check_rules(ROOT, core=os.path.join(self.root, "no-core.md"))
        self.assertTrue(r.ok, r.details)


if __name__ == "__main__":
    unittest.main()
