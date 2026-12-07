"""Tests for JetOS's one CLAUDE.md (ISA ISC-1, ISC-2, D8): it holds no personal data, and its routing table matches
what the repo really has, so it can't drift from the commands, checks and skills it names. The rules lint itself is
`bin/jetos check rules` (check/rules.py).

Its length has no cap of its own. Its words count toward ISC-1's 2,000-word budget, which `bin/jetos check budget`
holds. That's where the tradeoff belongs: a second, tighter cap here forced cuts that changed what rules meant."""
import os
import re
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "check"))
import runner  # noqa: E402

PATH = os.path.join(ROOT, "claude", "CLAUDE.md")


def text():
    with open(PATH, encoding="utf-8") as f:
        return f.read()


def section(heading):
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text(), re.M | re.S)
    if not m:
        raise AssertionError(f"claude/CLAUDE.md has no '## {heading}' section")
    return m.group(1)


def dispatched_commands():
    """Every top-level `bin/jetos` command check/runner.py's main() answers to."""
    with open(os.path.join(ROOT, "check", "runner.py"), encoding="utf-8") as f:
        source = f.read()
    found = set(re.findall(r'argv\[:1\] == \["([\w-]+)"\]', source))
    for group in re.findall(r"argv\[:1\] in \(([^)]*)\)", source):
        found |= set(re.findall(r'\["([\w-]+)"\]', group))
    return found | {"check"}


class Shape(unittest.TestCase):
    def test_it_points_to_the_memory_core_instead_of_repeating_it(self):
        self.assertIn("~/.config/jetos/memory/core.md", section("Where things are") + text().split("## ")[0])

    def test_it_holds_no_personal_data(self):
        body = text()
        self.assertIsNone(re.search(r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}", body), "a phone-number shape")
        self.assertIsNone(re.search(r"\b\d{7,}\b", body), "a long run of digits")
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", body), "an email address")
        self.assertIn("555-01xx", body)  # the placeholder the phone rule tells tests to use

    def test_it_has_each_section(self):
        for heading in ("Where things are", "Hard rules", "Reply format"):
            self.assertTrue(section(heading).strip(), heading)


class Routing(unittest.TestCase):
    def test_every_command_is_named_and_every_named_command_exists(self):
        named = set(re.findall(r"^- `([\w-]+)", section("Where things are"), re.M))
        named |= set(re.findall(r"`([\w-]+)` is what", section("Where things are")))
        named |= set(re.findall(r"^- `[\w-]+` / `([\w-]+)`", section("Where things are"), re.M))
        named |= set(re.findall(r"\. `([\w-]+)` breaks down", section("Where things are")))
        self.assertEqual(named, dispatched_commands())

    def test_the_check_list_matches_jetos_check(self):
        m = re.search(r"every offline check \(([^)]*)\)", section("Where things are"))
        self.assertIsNotNone(m)
        self.assertEqual(tuple(c.strip() for c in m.group(1).split(",")), runner.CHECKS)

    def test_every_jetos_skill_is_named(self):
        skills = sorted(d for d in os.listdir(os.path.join(ROOT, "plugin", "skills"))
                        if os.path.isfile(os.path.join(ROOT, "plugin", "skills", d, "SKILL.md")))
        named = sorted(re.findall(r"`(\w+)`, ", section("Where things are").split("Skills (", 1)[1].split("\n")[0]))
        self.assertEqual(named, skills)

    def test_the_pstack_skills_it_routes_to_exist(self):
        where = section("Where things are")
        pstack = os.path.join(ROOT, "vendor", "open-pstack", "plugins", "pstack", "skills")
        work_loop = where.split("Work loop:", 1)[1].split("\n")[0]
        named = set(re.findall(r"`(?:pstack:)?([\w-]+)`", work_loop)) - {"pstack@open-pstack"}
        self.assertTrue({"poteto-mode", "figure-it-out", "in-your-own-words", "interrogate", "correct"} <= named)
        for skill in named:
            self.assertTrue(os.path.isfile(os.path.join(pstack, skill, "SKILL.md")), skill)


if __name__ == "__main__":
    unittest.main()
