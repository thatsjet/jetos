"""Tests for the ISA validator (ISA ISC-6)."""
import os
import sys
import unittest

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, CHECK)
import isa  # noqa: E402

ROOT = os.path.join(CHECK, "..")


IDEAL = "\n## Ideal State\n\nThe deploy finishes in under ten minutes, every time.\n"
REFUSED = "\n## Must not become\n\n- A deploy that needs a person watching it.\n"


def doc(criteria, retired="none", decisions=("- **D1 · Repos. Decided:** one repo.",), fmt=True,
        ideal=IDEAL, refused=REFUSED):
    head = "---\nproject: x\nformat: jetos-isa-0 (spec)\n---\n" if fmt else "---\nproject: x\n---\n"
    return (head + ideal + refused + "\n## Criteria\n\nRetired IDs: " + retired + "\n\n" + "\n".join(criteria)
            + "\n\n## Decisions\n" + "\n".join(decisions) + "\n")


GOOD = [
    "- [ ] **ISC-1** One thing. **Check:** a test.",
    "- [x] **ISC-2** *(verified 2026-12-06: it ran)* Two. **Check:** a probe. **D1**",
    "- [ ] **ISC-3** Three. **Check:** lint (to build).",
]


class Valid(unittest.TestCase):
    def test_a_well_formed_isa_passes(self):
        self.assertEqual(isa.lint(doc(GOOD)), [])

    def test_the_real_isa_passes(self):
        with open(os.path.join(ROOT, "ISA.md"), encoding="utf-8") as f:
            self.assertEqual(isa.lint(f.read()), [])

    def test_a_gap_listed_as_retired_passes(self):
        self.assertEqual(isa.lint(doc([GOOD[0], GOOD[2]], retired="ISC-2.")), [])

    def test_a_list_of_decisions_in_one_bold_span_is_read(self):
        two = ("- **D1 · A. Decided:** a.", "- **D2 · B. Decided:** b.")
        self.assertEqual(isa.lint(doc(["- [ ] **ISC-1** x. **Check:** y. **D1, D2**"], decisions=two)), [])

    def test_summary_counts(self):
        self.assertEqual(isa.summary(doc(GOOD)), "3 criteria (1 verified)")


class Invalid(unittest.TestCase):
    def assertProblem(self, text, fragment, baseline=None):
        problems = isa.lint(text, baseline)
        self.assertTrue(any(fragment in p for p in problems), f"wanted {fragment!r} in {problems}")

    def test_missing_check(self):
        self.assertProblem(doc(["- [ ] **ISC-1** No check here."]), "ISC-1 has no check")

    def test_empty_check(self):
        self.assertProblem(doc(["- [ ] **ISC-1** Empty. **Check:**"]), "ISC-1 has no check")

    def test_a_check_on_an_unindented_line_does_not_belong_to_the_criterion(self):
        self.assertProblem(doc(["- [ ] **ISC-1** Starts here.", "**Check:** orphaned."]), "ISC-1 has no check")

    def test_an_unindented_line_ends_the_criterion(self):
        text = doc(["- [ ] **ISC-1** Starts here.", "A paragraph in between.", "  **Check:** indented under it."])
        self.assertProblem(text, "ISC-1 has no check")

    def test_indented_lines_belong_to_the_criterion(self):
        text = doc(["- [ ] **ISC-1** The statusline:", "  - **Line 1:** weather.", "",
                    "  **Check:** a snapshot test. **D1**"])
        self.assertEqual(isa.lint(text), [])
        self.assertIn("a snapshot test", isa.parse(text).live[1][1])

    def test_a_cited_decision_on_a_continuation_line_must_exist(self):
        text = doc(["- [ ] **ISC-1** The statusline:", "  **Check:** a snapshot test. **D7**"])
        self.assertTrue(any("cites D7" in p for p in isa.lint(text)))

    def test_duplicate_id(self):
        self.assertProblem(doc([GOOD[0], "- [ ] **ISC-1** Again. **Check:** x."]), "ISC-1 is used twice")

    def test_gap_without_retirement(self):
        self.assertProblem(doc([GOOD[0], GOOD[2]]), "ISC-2 is missing")

    def test_live_and_retired(self):
        self.assertProblem(doc(GOOD, retired="ISC-2"), "ISC-2 is both live and retired")

    def test_checked_without_evidence(self):
        self.assertProblem(doc(["- [x] **ISC-1** Done, trust me. **Check:** x."]), "without evidence")

    def test_unknown_decision(self):
        self.assertProblem(doc(["- [ ] **ISC-1** x. **Check:** y. **D9**"]), "cites D9")

    def test_no_format_line(self):
        self.assertProblem(doc(GOOD, fmt=False), "format: jetos-isa-0")

    def test_no_retired_line(self):
        self.assertProblem(doc(GOOD).replace("Retired IDs: none\n", ""), "no `Retired IDs:` line")

    def test_malformed_criterion(self):
        self.assertProblem(doc(GOOD + ["- [X] **ISC-4** capital X. **Check:** y."]), "doesn't parse")

    def test_malformed_retired_list(self):
        self.assertProblem(doc(GOOD, retired="ISC-4, four"), "doesn't parse")


class AgainstBaseline(unittest.TestCase):
    def test_an_id_cannot_vanish(self):
        problems = isa.lint(doc(GOOD[:2]), baseline=doc(GOOD))
        self.assertTrue(any("ISC-3 existed" in p for p in problems), problems)

    def test_retiring_an_id_is_fine(self):
        self.assertEqual(isa.lint(doc([GOOD[0], GOOD[1]], retired="ISC-3"), baseline=doc(GOOD)), [])

    def test_a_retired_id_cannot_come_back(self):
        before = doc(GOOD[:2], retired="ISC-3")
        after = doc(GOOD)  # ISC-3 is live again, and the retired line no longer lists it
        problems = isa.lint(after, baseline=before)
        self.assertTrue(any("ISC-3 was retired" in p for p in problems), problems)

    def test_adding_the_next_id_is_fine(self):
        new = GOOD + ["- [ ] **ISC-4** Four. **Check:** x."]
        self.assertEqual(isa.lint(doc(new), baseline=doc(GOOD)), [])


class Articulation(unittest.TestCase):
    """ISC-42: a goal that can't fail can't finish; an articulation names what it refuses."""

    def problems(self, **kw):
        return " ".join(isa.lint(doc(GOOD, **kw)))

    def test_an_ideal_state_is_required(self):
        self.assertIn("no `## Ideal State` section", self.problems(ideal=""))
        self.assertIn("no `## Ideal State` section", self.problems(ideal="\n## Ideal State\n\n"))

    def test_a_refused_failure_mode_is_required(self):
        self.assertIn("nothing named under `## Must not become`", self.problems(refused=""))
        self.assertIn("nothing named under", self.problems(refused="\n## Must not become\n\nSome prose.\n"))

    def test_anti_vision_is_accepted_as_the_heading(self):
        self.assertEqual(self.problems(refused="\n## Anti-vision\n\n- Never a login step.\n"), "")

    def test_a_list_elsewhere_does_not_count_as_refused(self):
        self.assertIn("nothing named under", self.problems(refused="", ideal=IDEAL + "\n- a bullet\n"))

    def test_the_starter_template_fails_until_filled(self):
        text = isa.TEMPLATE.format(slug="x", title="X", date="2026-12-07")
        problems = " ".join(isa.lint(text))
        self.assertIn("starter template's placeholder", problems)
        filled = (text.replace("(What is broken today, specifically. Not \"it should be better\": what happens, how "
                               "often.)", "Deploys take an hour.")
                  .replace("(What it is like when this is right. What would delight you?)", "Calm.")
                  .replace("(One to three sentences a stranger could judge a year from now, yes or no.)",
                           "Every deploy under ten minutes.")
                  .replace("(A failure mode this refuses: what it must never turn into. At least one.)",
                           "Never a manual step.")
                  .replace("(A claim about the world once this works.)", "Deploys finish in 10 minutes.")
                  .replace("(How a stranger would test it.)", "the deploy log."))
        self.assertEqual(isa.lint(filled), [])


class Command(unittest.TestCase):
    """bin/jetos isa new and check, in a throwaway git repo."""

    def setUp(self):
        import subprocess
        import tempfile
        self.sp = subprocess
        self.repo = tempfile.mkdtemp()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        for args in (("init", "-q"), ("config", "user.email", "t@example.invalid"), ("config", "user.name", "t")):
            subprocess.run(["git", "-C", self.repo, *args], check=True, env=self.env)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.repo, ignore_errors=True)

    def run_isa(self, *args):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = isa.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def test_new_writes_a_starter_that_fails_until_filled(self):
        code, out = self.run_isa("new", self.repo, "--title", "Deploys")
        self.assertEqual(code, 0, out)
        with open(os.path.join(self.repo, "ISA.md")) as f:
            self.assertIn("# Deploys: Ideal State Articulation", f.read())
        code, out = self.run_isa("check", self.repo)
        self.assertEqual(code, 1)
        self.assertIn("placeholder", out)

    def test_new_never_overwrites(self):
        with open(os.path.join(self.repo, "ISA.md"), "w") as f:
            f.write("mine\n")
        code, out = self.run_isa("new", self.repo)
        self.assertEqual(code, 1)
        self.assertIn("won't overwrite", out)
        with open(os.path.join(self.repo, "ISA.md")) as f:
            self.assertEqual(f.read(), "mine\n")

    def test_check_compares_with_the_last_commit(self):
        path = os.path.join(self.repo, "ISA.md")
        with open(path, "w") as f:
            f.write(doc(GOOD))
        for args in (("add", "ISA.md"), ("commit", "-qm", "isa")):
            self.sp.run(["git", "-C", self.repo, *args], check=True, env=self.env)
        code, out = self.run_isa("check", self.repo)
        self.assertEqual(code, 0, out)
        self.assertIn("compared with the last commit", out)
        with open(path, "w") as f:
            f.write(doc(GOOD[:2]))
        code, out = self.run_isa("check", path)
        self.assertEqual(code, 1)
        self.assertIn("ISC-3 existed", out)

    def test_check_names_the_fix_when_there_is_no_isa(self):
        code, out = self.run_isa("check", self.repo)
        self.assertEqual(code, 1)
        self.assertIn("bin/jetos isa new", out)


if __name__ == "__main__":
    unittest.main()
