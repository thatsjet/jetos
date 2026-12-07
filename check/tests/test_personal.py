"""Tests for `jetos check personal` (ISA ISC-41): a throwaway git repo, a throwaway term list."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, CHECK)
import personal  # noqa: E402

AT = "@"  # fixtures build addresses at run time, so this file never trips the check it tests


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class Personal(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.outside = tempfile.mkdtemp()
        self.terms = os.path.join(self.outside, "terms")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        subprocess.run(["git", "init", "-q", self.root], check=True, env=env)
        write(os.path.join(self.root, "code.py"), "# the user's harness\nprint('hello')\n")
        write(os.path.join(self.root, "vendor", "up.py"), "# by Quentin Exampleson, quentin" + AT + "upstream.dev\n")
        write(self.terms, "# my terms\n\\bQuentin\\b\n(?i)acme corp\n")
        self.env = env

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.outside, ignore_errors=True)

    def add(self, rel, text):
        write(os.path.join(self.root, rel), text)

    def run_check(self, terms=None):
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True, env=self.env)
        return personal.run(self.root, terms or self.terms)

    def test_a_clean_repo_passes_and_vendor_is_skipped(self):
        ok, summary, details = self.run_check()
        self.assertTrue(ok, details)
        self.assertIn("2 of your terms", summary)

    def test_a_term_is_found_with_its_file_and_line_but_not_its_text(self):
        self.add("docs/notes.md", "intro\nwritten by Quentin\n")
        ok, summary, details = self.run_check()
        self.assertFalse(ok)
        self.assertIn("docs/notes.md: line 2 (personal-terms line 2)", details[0])
        self.assertNotIn("Quentin", " ".join(details) + summary)

    def test_case_insensitive_terms_work(self):
        self.add("a.md", "We work at ACME Corp.\n")
        self.assertFalse(self.run_check()[0])

    def test_built_in_patterns_run_without_a_list(self):
        self.add("a.py", "path = '/Users" + "/quentin/projects/x'\n")
        self.add("b.py", "mail = 'q" + AT + "realmail.net'\n")
        ok, summary, details = self.run_check(os.path.join(self.root, "none"))
        self.assertFalse(ok)
        self.assertIn("built-in patterns only", summary)
        self.assertEqual(len([d for d in details if d.startswith(("a.py", "b.py"))]), 2)

    def test_example_emails_and_placeholder_paths_pass(self):
        self.add("a.py", "to = 'someone@example.com'\ncc = 'x@db.example.org'\nbcc = 't@example.invalid'\n"
                           "home = '$HOME/projects'\n")
        self.assertTrue(self.run_check()[0])

    def test_untracked_files_are_not_scanned(self):
        write(os.path.join(self.root, "scratch.txt"), "Quentin\n")
        ok, _, _ = personal.run(self.root, self.terms)
        self.assertTrue(ok)

    def test_a_bad_pattern_fails_the_check_rather_than_switching_it_off(self):
        write(self.terms, "(unclosed\n")
        ok, summary, _ = self.run_check()
        self.assertFalse(ok)
        self.assertIn("line 1 isn't a valid regular expression", summary)


if __name__ == "__main__":
    unittest.main()
