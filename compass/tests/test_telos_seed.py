"""Tests for seeding a draft compass.md from a LifeOS TELOS.md (ISA ISC-36). The TELOS here is invented: it has
the real file's shapes (a goal list given twice, Ongoing goals, Core Beliefs nested under Beliefs, a Faith section,
CURRENT_STATE and IDEAL_STATE folders) and none of its content."""
import os

from helpers import CompassCase
import jetos_compass as jc
import telos_seed

TELOS = """# TELOS

## Mission

Make useful things by hand,
and teach others to.

---

## Beliefs

- Tools should be repaired, not replaced.
- Small daily practice beats rare heroics.
  It compounds quietly.
  - a nested detail, not a belief of its own

### Core Beliefs

- Honesty in measurement.
- tools should be repaired,   not replaced.

## Faith

* Gratitude first, every morning.

## GOALS

- **G0:** Open the workshop to the public
- **G1:** Ship the kite kit
- **Ongoing:** Keep the shop floor clear

### Active

- **G0:** Open the workshop to the public — measurable: doors open by May
- **G1**: Ship the kite kit, detailed version
- **Ongoing:** Keep the shop floor clear
- **ongoing:** Read one book a month
- **G2:**

## Narratives

- **G9:** outside the Goals section, so not a goal
"""
FILES = {
    "CURRENT_STATE/Health.md": "---\nupdated: 2027-01-01\n---\n# Health\n\nRunning three days a week. Knee is fine.\n",
    "CURRENT_STATE/CRAFT.md": "# Craft\n\n| a | b |\n\n- **Two** benches built so far! More soon.\n",
    "CURRENT_STATE/README.md": "# About this folder\n\nNot an area.\n",
    "IDEAL_STATE/Health.md": "# Health\n\nRun a half marathon.\n",
    "IDEAL_STATE/Home_Life.md": "# Home life\n\nA calm house.\n",
}
EXPECTED = """---
format: jetos-compass-1
---
# Compass

## Mission

Make useful things by hand,
and teach others to.

## Beliefs

- Tools should be repaired, not replaced. · pending
- Small daily practice beats rare heroics. It compounds quietly. · pending
- Honesty in measurement. · pending
- Gratitude first, every morning. · pending

## Goals

- **G0** · active · every 14d · Open the workshop to the public · pending
- **G1** · active · every 14d · Ship the kite kit · pending
- **O1** · active · every 14d · Keep the shop floor clear · pending
- **O2** · active · every 14d · Read one book a month · pending

## Areas

- **Craft** · every 30d · Two benches built so far! · pending
- **Health** · every 30d · Running three days a week. · pending
- **Home Life** · every 30d · pending
"""


class Seed(CompassCase):
    def setUp(self):
        super().setUp()
        self.telos_dir = os.path.join(self.tmp.name, "TELOS")
        self.telos = self.put("TELOS.md", TELOS)
        for rel, text in FILES.items():
            self.put(rel, text)

    def put(self, rel, text):
        path = os.path.join(self.telos_dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_the_draft_holds_everything_once_and_every_item_is_pending(self):
        code, out, err = self.cli("seed", "--from-telos", self.telos)
        self.assertEqual((code, err), (0, "compass seed: skipped G2: its line has no text after the label.\n"))
        self.assertIn("4 goals, 3 areas, 4 beliefs, mission copied", out)
        self.assertEqual(self.read("compass.md"), EXPECTED)
        c = jc.load()
        self.assertTrue(all(item.pending for item in c.items()))
        self.assertEqual(len(self.cli("trim", "--pending")[1].splitlines()), 11)

    def test_the_draft_is_trimmed_through_the_engine(self):
        self.cli("seed", "--from-telos", self.telos)
        self.cli("trim", "G1", "keep")
        self.cli("trim", "O2", "drop")
        self.cli("trim", jc.belief_ref("Honesty in measurement."), "drop")
        text = self.read("compass.md")
        self.assertIn("- **G1** · active · every 14d · Ship the kite kit\n", text)
        self.assertNotIn("Read one book", text)
        self.assertNotIn("Honesty", text)
        self.assertEqual(len(self.read("trim.jsonl").splitlines()), 3)

    def test_it_never_overwrites_a_compass(self):
        self.write("compass.md", "The user's trimmed compass")
        code, _, err = self.cli("seed", "--from-telos", self.telos)
        self.assertEqual(code, 1)
        self.assertIn("already exists, and seeding never overwrites a compass. Pass --out FILE", err)
        self.assertEqual(self.read("compass.md"), "The user's trimmed compass")
        draft = os.path.join(self.tmp.name, "draft.md")
        self.assertEqual(self.cli("seed", "--from-telos", self.telos, "--out", draft)[0], 0)
        with open(draft, encoding="utf-8") as f:
            self.assertEqual(f.read(), EXPECTED)
        code, _, err = self.cli("seed", "--from-telos", self.telos, "--out", draft)
        self.assertEqual(code, 1)
        self.assertIn("Pick a new --out path", err)

    def test_a_bare_telos_still_seeds_a_valid_draft_and_says_what_was_missing(self):
        bare = os.path.join(self.tmp.name, "bare", "TELOS.md")
        os.makedirs(os.path.dirname(bare))
        with open(bare, "w", encoding="utf-8") as f:
            f.write("# TELOS\n\nNothing structured here.\n")
        code, out, err = self.cli("seed", "--from-telos", bare)
        self.assertEqual(code, 0)
        for warning in ("no ## Mission text", "no ## Goals section", "no CURRENT_STATE/*.md or IDEAL_STATE/*.md"):
            self.assertIn(warning, err)
        self.assertIn("0 goals, 0 areas, 0 beliefs, mission empty", out)
        self.assertEqual(jc.parse(self.read("compass.md")).problems, [])

    def test_bad_arguments(self):
        self.assertIn("TELOS file not found", self.cli("seed", "--from-telos", os.path.join(self.tmp.name, "nope"))[2])
        self.assertIn("usage: bin/jetos compass seed", self.cli("seed")[2])
        self.assertIn("--from-telos needs a value", self.cli("seed", "--from-telos")[2])

    def test_headings_with_a_note_in_parentheses_still_match(self):
        # The real TELOS heads its goals "## GOALS (measurable milestones toward the problems)"; the first real
        # seed (2026-12-06) found no goals because only a bare "## Goals" matched.
        lines = ["## GOALS (measurable milestones toward the problems)", "", "- **G0:** Ship it.",
                 "## Faith (the root under the missions)", "- Grace first."]
        self.assertEqual(telos_seed.section(lines, 2, "goals"), ["", "- **G0:** Ship it."])
        self.assertEqual(telos_seed.section(lines, 2, "faith"), ["- Grace first."])
        self.assertIsNone(telos_seed.section(lines, 2, "goal"))

    def test_pieces(self):
        self.assertEqual(telos_seed.area_name("HOME_LIFE"), "Home Life")
        self.assertEqual(telos_seed.area_name("side-projects"), "side projects")
        self.assertEqual(telos_seed.bullets(["- one", "  more", "", "  not joined after a blank", "- two"]),
                         ["one more", "two"])
