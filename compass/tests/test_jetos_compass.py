"""Tests for the Compass engine (ISA ISC-36, ISC-37, ISC-38): strict parsing, due order, check-ins, the quick state
log, and the keep/drop trim record."""
import json
import os

from helpers import VALID, CompassCase
import jetos_compass as jc

NOW_TS = "2027-03-10T08:15:00-07:00"


def checkins(*rows):
    return "".join(json.dumps({"ts": f"{day}T09:00:00-07:00", "item": item, "status": "on-track", "note": "n"}) + "\n"
                   for item, day in rows)


def replace_line(text, number, new):
    lines = text.split("\n")
    lines[number - 1] = new
    return "\n".join(lines)


class Parse(CompassCase):
    def test_a_valid_compass_reads_back_whole(self):
        c = jc.parse(VALID)
        self.assertEqual(c.problems, [])
        self.assertEqual(c.mission, "Build a quiet workshop that outlasts me.\nTeach two apprentices a year.")
        self.assertEqual([(b.text, b.pending) for b in c.beliefs],
                         [("Slow is smooth and smooth is fast.", False), ("Measure twice.", True)])
        self.assertEqual([(g.id, g.status, g.cadence, g.text, g.pending, g.line) for g in c.goals],
                         [("G1", "active", 14, "Ship the kite kit by June — measurable: 40 kits sold", False, 18),
                          ("G2", "paused", 7, "Learn the cello", False, 19),
                          ("O1", "active", 30, "Keep the shop floor clear", True, 20)])
        self.assertEqual([(a.name, a.cadence, a.state, a.pending) for a in c.areas],
                         [("Health", 30, "Running three days a week.", False), ("Craft", 10, "", False),
                          ("Home Life", 30, "", True)])

    def test_every_malformed_line_is_named_with_its_number_and_fix(self):
        cases = [
            (18, "- **G1** · started · every 14d · Ship it", 'line 18: status "started" must be one of active'),
            (18, "- **G1** · active · every two weeks · Ship it", 'line 18: cadence "every two weeks" must be'),
            (18, "- **G1** · active · every 0d · Ship it", "line 18: cadence"),
            (18, "- **Goal one** · active · every 14d · Ship it", 'line 18: goal id "Goal one" must be capital'),
            (18, "- **G1** · active", "line 18: a goal is `- **G1** · active · every 14d"),
            (18, "- G1 · active · every 14d · Ship it", "line 18: a goal is"),
            (18, "Ship the kite kit", "line 18: a goal is"),
            (18, "- **G1** · active · every 14d ·", "line 18: a goal is"),
            (18, "- **G2** · active · every 14d · Duplicate id", "line 19: goal has the name \"G2\", already used by "
                                                              "the goal on line 18"),
            (22, "- **Health** · monthly · fine", 'line 22: cadence "monthly"'),
            (22, "- **Health**", "line 22: an area is `- **Health** · every 30d"),
            (22, "- **G1** · every 30d", 'line 22: area has the name "G1", already used by the goal on line 18'),
            (13, "Slow is smooth.", "line 13: in Beliefs, each belief is one bullet"),
            (13, "- Measure twice.", "line 14: belief has the same text, already used by the belief on line 13"),
            (22, "## Dreams", 'line 22: "## Dreams" isn\'t a Compass section'),
            (22, "## Goals", "line 22: ## Goals appears twice"),
            (5, "Stray text", "line 5: text before the first section"),
            (2, "format: telos-9", 'line 2: the frontmatter declares "telos-9"'),
            (1, "# Compass", "line 1: compass.md must start with frontmatter"),
        ]
        for number, new, expected in cases:
            with self.subTest(new=new):
                problems = jc.parse(replace_line(VALID, number, new)).problems
                self.assertTrue(any(expected in p for p in problems), problems)

    def test_missing_sections_and_unclosed_frontmatter(self):
        problems = jc.parse(VALID.replace("## Areas", "")).problems
        self.assertIn("compass.md has no ## Areas section. Add the heading, even with nothing under it.", problems)
        problems = jc.parse("---\nformat: jetos-compass-1\n# Compass\n").problems
        self.assertEqual(problems, ["line 1: the frontmatter never closes. Add a `---` line after "
                                    "`format: jetos-compass-1`."])

    def test_load_refuses_a_broken_file_and_lists_every_problem(self):
        self.write("compass.md", replace_line(replace_line(VALID, 18, "- **G1** · late"), 22, "- **Health**"))
        code, _, err = self.cli("show")
        self.assertEqual(code, 1)
        self.assertIn("has 2 problem(s)", err)
        self.assertIn("line 18:", err)
        self.assertIn("line 22:", err)

    def test_no_compass_names_the_seed_command(self):
        code, _, err = self.cli("due")
        self.assertEqual(code, 1)
        self.assertIn("bin/jetos compass seed --from-telos", err)

    def test_windows_line_endings_and_a_lowercase_heading_still_read(self):
        c = jc.parse(VALID.replace("## Areas", "## areas").replace("\n", "\r\n"))
        self.assertEqual((c.problems, len(c.areas)), ([], 3))


class Due(CompassCase):
    def setUp(self):
        super().setUp()
        self.write("compass.md", VALID)

    def test_most_overdue_first_never_leads_paused_and_fresh_are_left_out(self):
        self.write("checkins.jsonl", checkins(("G1", "2027-02-20"), ("health", "2027-01-01"), ("Craft", "2027-03-05"),
                                              ("G2", "2026-01-01")))
        found = jc.due(jc.load(), "2027-03-10", jc.last_checkins())
        self.assertEqual([(d["item"], d["last_checkin"], d["days_overdue"]) for d in found],
                         [("O1", None, None), ("Home Life", None, None), ("Health", "2027-01-01", 38),
                          ("G1", "2027-02-20", 4)])

    def test_due_on_the_day_the_cadence_runs_out_and_the_latest_check_in_counts(self):
        self.write("checkins.jsonl", checkins(("Craft", "2027-01-01"), ("Craft", "2027-02-28"), ("Craft", "2027-02-01")))
        craft = [d for d in jc.due(jc.load(), "2027-03-10", jc.last_checkins()) if d["item"] == "Craft"]
        self.assertEqual(craft, [{"item": "Craft", "kind": "area", "text": "", "cadence_days": 10,
                                  "last_checkin": "2027-02-28", "days_overdue": 0}])
        self.assertEqual([d for d in jc.due(jc.load(), "2027-03-09", jc.last_checkins()) if d["item"] == "Craft"], [])

    def test_cli_text_and_json(self):
        self.write("checkins.jsonl", checkins(("O1", "2027-03-01"), ("Home Life", "2027-03-01"),
                                              ("Health", "2027-03-01"), ("Craft", "2027-03-01")))
        code, out, _ = self.cli("due", "--as-of", "2027-03-10")
        self.assertEqual((code, out), (0, "- **G1** (goal) · Ship the kite kit by June — measurable: 40 kits sold · "
                                          "every 14d · last check-in never\n"))
        code, out, _ = self.cli("due", "--json", "--as-of", "2027-03-01")
        self.assertEqual(json.loads(out), {"as_of": "2027-03-01", "due": [
            {"item": "G1", "kind": "goal", "text": "Ship the kite kit by June — measurable: 40 kits sold",
             "cadence_days": 14, "last_checkin": None, "days_overdue": None}]})
        self.write("checkins.jsonl", checkins(("G1", "2027-03-10"), ("O1", "2027-03-10"), ("Home Life", "2027-03-10"),
                                              ("Health", "2027-03-10"), ("Craft", "2027-03-10")))
        self.assertEqual(self.cli("due")[1], "Nothing due as of 2027-03-10.\n")

    def test_a_corrupt_check_in_row_is_an_error_not_a_skip(self):
        self.write("checkins.jsonl", checkins(("G1", "2027-03-01")) + "{not json\n")
        code, _, err = self.cli("due")
        self.assertEqual(code, 1)
        self.assertIn("checkins.jsonl line 2 isn't a JSON object with ts, item, status", err)
        self.write("checkins.jsonl", json.dumps({"ts": "yesterday", "item": "G1", "status": "done"}) + "\n")
        self.assertIn('ts "yesterday" doesn\'t start with a YYYY-MM-DD date', self.cli("due")[2])

    def test_a_bad_as_of_names_the_shape(self):
        self.assertIn("--as-of must be YYYY-MM-DD", self.cli("due", "--as-of", "March")[2])


class Checkin(CompassCase):
    def setUp(self):
        super().setUp()
        self.write("compass.md", VALID)

    def test_a_check_in_appends_one_dated_row_under_the_canonical_name(self):
        code, out, _ = self.cli("checkin", "home life", "at-risk", "garage", "still", "full")
        self.assertEqual((code, out), (0, "checked in Home Life: at-risk · garage still full\n"))
        self.assertEqual(json.loads(self.read("checkins.jsonl")),
                         {"ts": NOW_TS, "item": "Home Life", "status": "at-risk", "note": "garage still full"})
        self.assertEqual(jc.last_checkins(), {"home life": "2027-03-10"})

    def test_unknown_items_and_statuses_name_the_valid_ones_and_write_nothing(self):
        code, _, err = self.cli("checkin", "G9", "on-track", "note")
        self.assertEqual(code, 1)
        self.assertIn("Valid: G1, G2, O1, Health, Craft, Home Life.", err)
        self.assertIn("isn't a goal id or area name", self.cli("checkin", jc.belief_ref("Measure twice."),
                                                               "done", "n")[2])
        self.assertIn("must be one of on-track, at-risk, off-track, done",
                      self.cli("checkin", "G1", "great", "note")[2])
        self.assertIn("usage: bin/jetos compass checkin ITEM STATUS NOTE", self.cli("checkin", "G1", "done")[2])
        self.assertIn("needs a note", self.cli("checkin", "G1", "done", "  ")[2])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "checkins.jsonl")))


class StateLog(CompassCase):
    def test_shorthand_logs_values_by_name(self):
        code, out, _ = self.cli("log", "E4", "m3", "w")
        self.assertEqual((code, out), (0, f"logged energy 4, mood 3, workout done at {NOW_TS}\n"))
        self.assertEqual(json.loads(self.read("state.jsonl")),
                         {"ts": NOW_TS, "raw": "E4 m3 w", "values": {"energy": 4, "mood": 3, "workout": True}})
        self.assertEqual(jc.describe(jc.parse_shorthand("E5 S1", jc.DEFAULT_LETTERS)), "energy 5, sleep 1")

    def test_bad_shorthand_says_what_fits(self):
        cases = [("E7", "E7: energy runs from 1 to 5."), ("M0", "M0: mood runs from 1 to 5."), ("W2", "W (workout) takes no number"),
                 ("S", "S (sleep) needs a number from 1 to 5"), ("E4 X3", '"X3" isn\'t shorthand. Letters: E (energy 1-5)'),
                 ("E4 e5", "E appears twice"), ("", "nothing to log"), ("E4.5", '"E4.5" isn\'t shorthand')]
        for text, expected in cases:
            with self.subTest(text=text):
                code, _, err = self.cli("log", *text.split())
                self.assertEqual(code, 1)
                self.assertIn(expected, err)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "state.jsonl")))

    def test_config_adds_and_overrides_letters(self):
        self.write("config.toml", '[shorthand]\nH = { name = "health", min = 1, max = 10 }\n'
                                  'S = { name = "sleep hours", min = 0, max = 12 }\nK = { name = "walk" }\n')
        letters = jc.load_letters()
        self.assertEqual((letters["H"], letters["S"], letters["K"], letters["E"]),
                         (("health", (1, 10)), ("sleep hours", (0, 12)), ("walk", None), ("energy", (1, 5))))
        self.assertEqual(jc.describe(jc.parse_shorthand("h9 S0 k", letters)), "health 9, sleep hours 0, walk done")

    def test_a_bad_config_names_the_fix(self):
        cases = [("[shorthand\n", "isn't valid TOML"), ('[shorthand]\nhh = { name = "x" }\n', "1 to 3 capital letters"),
                 ("[shorthand]\nH = 3\n", "shorthand H needs a name"),
                 ('[shorthand]\nH = { name = "x", min = 1 }\n', "needs both min and max"),
                 ('[shorthand]\nH = { name = "x", min = 5, max = 1 }\n', "min <= max"),
                 ('shorthand = "E"\n', "[shorthand] must be a table")]
        for text, expected in cases:
            with self.subTest(text=text):
                self.write("config.toml", text)
                with self.assertRaises(jc.ConfigError) as ctx:
                    jc.load_letters()
                self.assertIn(expected, str(ctx.exception))


class Trim(CompassCase):
    def setUp(self):
        super().setUp()
        self.write("compass.md", VALID)
        self.ref = jc.belief_ref("Measure twice.")

    def test_pending_lists_the_undecided_in_file_order(self):
        code, out, _ = self.cli("trim", "--pending")
        self.assertEqual((code, out.splitlines()), (0, [
            f"{self.ref} · belief · Measure twice.",
            "O1 · goal · active · every 30d · Keep the shop floor clear",
            "Home Life · area · every 30d · (no current state yet)"]))

    def test_keep_clears_the_mark_and_drop_removes_the_line_leaving_the_rest_as_it_was(self):
        self.assertEqual(self.cli("trim", "o1", "keep")[:2], (0, "keep O1 (goal)\n"))
        self.assertEqual(self.read("compass.md"),
                         VALID.replace("Keep the shop floor clear · pending", "Keep the shop floor clear"))
        self.assertEqual(self.cli("trim", self.ref, "drop")[:2], (0, f"drop {self.ref} (belief)\n"))
        self.assertEqual(self.cli("trim", "Home Life", "drop")[0], 0)
        expected = VALID.replace("Keep the shop floor clear · pending", "Keep the shop floor clear") \
            .replace("- Measure twice. · pending\n", "").replace("- **Home Life** · every 30d · pending\n", "")
        self.assertEqual(self.read("compass.md"), expected)
        rows = [json.loads(line) for line in self.read("trim.jsonl").splitlines()]
        self.assertEqual(rows, [
            {"ts": NOW_TS, "item": "O1", "kind": "goal", "decision": "keep",
             "line": "- **O1** · active · every 30d · Keep the shop floor clear · pending"},
            {"ts": NOW_TS, "item": self.ref, "kind": "belief", "decision": "drop", "line": "- Measure twice. · pending"},
            {"ts": NOW_TS, "item": "Home Life", "kind": "area", "decision": "drop",
             "line": "- **Home Life** · every 30d · pending"}])
        self.assertEqual(self.cli("trim", "--pending")[1], "Nothing pending: every item is decided.\n")

    def test_a_belief_ref_survives_other_lines_going(self):
        before = jc.find(jc.load(), self.ref).line
        self.cli("trim", "G1", "drop")
        after = jc.find(jc.load(), self.ref)
        self.assertEqual((after.text, after.line), ("Measure twice.", before))
        self.cli("trim", jc.belief_ref("Slow is smooth and smooth is fast."), "drop")
        self.assertEqual(jc.find(jc.load(), self.ref).line, before - 1)

    def test_refusals_write_nothing(self):
        cases = [(("G1", "keep"), "G1 is already kept"), (("G9", "drop"), '"G9" isn\'t in compass.md. Items: '),
                 (("G1", "maybe"), 'decision "maybe" must be keep or drop'),
                 (("G1",), "usage: bin/jetos compass trim ITEM keep|drop")]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                code, _, err = self.cli("trim", *argv)
                self.assertEqual(code, 1)
                self.assertIn(expected, err)
        self.assertEqual(self.read("compass.md"), VALID)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "trim.jsonl")))


class Show(CompassCase):
    def test_show_is_compact_and_whole(self):
        self.write("compass.md", VALID)
        self.write("checkins.jsonl", checkins(("G1", "2027-03-01")))
        self.cli("log", "E2", "W")
        code, out, _ = self.cli("show")
        self.assertEqual(code, 0)
        for line in ("Mission: Build a quiet workshop that outlasts me. Teach two apprentices a year.",
                     "Beliefs (2)", "- Measure twice. · pending",
                     "- G1 · active · every 14d · last 2027-03-01 · Ship the kite kit by June — measurable: 40 kits sold",
                     "- Craft · every 10d · last never · (no current state yet)",
                     "Latest state: 2027-03-10 08:15 · energy 2, workout done",
                     "Trim: 3 item(s) pending. List them: bin/jetos compass trim --pending"):
            self.assertIn(line, out.splitlines())

    def test_usage(self):
        self.assertEqual(self.cli()[0], 2)
        self.assertIn("bin/jetos compass show", self.cli("help")[1])
        self.assertIn("unexpected 'extra'", self.cli("show", "extra")[2])
