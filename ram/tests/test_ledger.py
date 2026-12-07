"""Tests for Ram's commitments ledger (ISA ISC-32): expansion, the due radar, the CLI verbs and safe writes."""
import json
import os

from helpers import RamCase
import common as c
import ledger as lg


def rule(rule_id, date, recurrence="once", lead=0, prep=(), name=None):
    return {"id": rule_id, "name": name or rule_id.title(), "date": date, "lead_days": lead, "prep": list(prep),
            "recurrence": recurrence}


class Engine(RamCase):
    def test_annual_rules_land_on_their_next_date_and_feb_29_clamps(self):
        ledger = {"rules": [rule("bday", "03-01", "annual", lead=5), rule("leap", "02-29", "annual")], "instances": []}
        result = lg.expand(ledger, "2027-02-10")
        got = {i["rule_id"]: (i["occurs_on"], i["surface_from"]) for i in result["created"]}
        self.assertEqual(got, {"bday": ("2027-03-01", "2027-02-24"), "leap": ("2027-02-28", "2027-02-28")})
        self.assertEqual(c.next_annual("03-01", "2027-03-02"), "2028-03-01")

    def test_expand_is_idempotent_and_follows_a_changed_lead(self):
        ledger = {"rules": [rule("trip", "2027-01-20", lead=3)], "instances": []}
        lg.expand(ledger, "2027-01-01")
        self.assertEqual(lg.expand(ledger, "2027-01-01")["created"], [])
        ledger["instances"][0]["status"] = "surfaced"
        ledger["rules"][0]["lead_days"] = 10
        result = lg.expand(ledger, "2027-01-01")
        self.assertEqual([i["surface_from"] for i in result["updated"]], ["2027-01-10"])
        self.assertEqual(ledger["instances"][0]["status"], "surfaced")
        self.assertEqual(len(ledger["instances"]), 1)

    def test_awareness_beyond_horizon_and_bad_dates_are_skipped_with_reasons(self):
        ledger = {"rules": [rule("watch", "06-01", "awareness"), rule("far", "2028-01-01"),
                            rule("bad", "13-40", "annual"), rule("open", None)], "instances": []}
        reasons = dict(lg.expand(ledger, "2027-01-01")["skipped"])
        self.assertIn("awareness", reasons["watch"])
        self.assertIn("beyond the 90-day horizon", reasons["far"])
        self.assertIn("needs an MM-DD date", reasons["bad"])
        self.assertNotIn("open", reasons)
        self.assertEqual(ledger["instances"], [])

    def test_due_surfaces_marks_flags_overdue_and_retires_stale(self):
        ledger = {"rules": [rule("soon", "2027-01-05", lead=7, prep=["book table"]), rule("late", "2026-12-30"),
                            rule("old", "2026-11-01"), rule("later", "2027-03-01", lead=7),
                            rule("open", None, "annual")], "instances": []}
        for r in ledger["rules"]:
            if r["date"]:
                ledger["instances"].append({"rule_id": r["id"], "occurs_on": r["date"],
                                            "surface_from": c.add_days(r["date"], -r["lead_days"]), "status": "pending"})
        report = lg.due(ledger, "2027-01-01")
        self.assertEqual([i["rule"]["id"] for i in report["items"]], ["late", "soon"])
        self.assertTrue(report["items"][0]["overdue"])
        self.assertEqual([s["rule"]["id"] for s in report["stale"]], ["old"])
        self.assertEqual([r["id"] for r in report["unconfirmed"]], ["open"])
        self.assertTrue(report["marked"])
        lines = lg.render_due(report, include_unconfirmed=True)
        self.assertEqual(lines[0], "- **Late** — OVERDUE — was 2026-12-30 (2 days ago) · new")
        self.assertEqual(lines[1], "- **Soon** — 2027-01-05 · in 4 days · new")
        self.assertEqual(lines[2], "  - [ ] book table")
        self.assertIn("⚠ date needed — **Open** (`open`, annual, lead 0d)", lines[3])
        self.assertIn("1 stale item(s)", lines[4])
        again = lg.due(ledger, "2027-01-01")
        self.assertFalse(again["marked"])
        self.assertEqual(len(again["items"]), 2)
        self.assertEqual(lg.due(ledger, "2027-01-01", only_new=True)["items"], [])

    def test_an_item_surfaces_on_its_surface_date_not_the_day_after(self):
        ledger = {"rules": [rule("x", "2027-01-08", lead=7)], "instances": []}
        lg.expand(ledger, "2027-01-01")
        self.assertEqual([i["rule"]["id"] for i in lg.due(ledger, "2027-01-01")["items"]], ["x"])
        self.assertEqual(lg.due({"rules": ledger["rules"], "instances": [dict(ledger["instances"][0])]},
                                "2026-12-31")["items"], [])

    def test_done_and_skipped_never_show(self):
        ledger = {"rules": [rule("x", "2027-01-02")],
                  "instances": [{"rule_id": "x", "occurs_on": "2027-01-02", "surface_from": "2027-01-01",
                                 "status": "done"}]}
        self.assertEqual(lg.render_due(lg.due(ledger, "2027-01-01")), ["- Nothing on the radar."])


class Files(RamCase):
    def test_a_missing_ledger_reads_empty_and_seeds_nothing(self):
        self.assertEqual(lg.load(), {"rules": [], "instances": []})
        code, out, _ = self.cli(lg.main, "init")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(self.read("data", "ledger.json")), {"rules": [], "instances": []})
        code, out, _ = self.cli(lg.main, "init")
        self.assertIn("left untouched", out)

    def test_a_corrupt_ledger_is_refused_not_overwritten(self):
        self.write("data/ledger.json", "{not json")
        code, _, err = self.cli(lg.main, "due", "--as-of", "2027-01-01")
        self.assertEqual(code, 1)
        self.assertIn("Refusing to overwrite", err)
        self.assertEqual(self.read("data", "ledger.json"), "{not json")

    def test_malformed_entries_are_dropped_on_read(self):
        self.write("data/ledger.json", {"rules": [{"id": "a", "lead_days": "9", "recurrence": "weekly"}, {"name": "x"}],
                                        "instances": [{"rule_id": "a", "occurs_on": "2027-02-30"},
                                                      {"rule_id": "ghost", "occurs_on": "2027-01-01"},
                                                      {"rule_id": "a", "occurs_on": "2027-01-01", "status": "odd"}]})
        ledger = lg.load()
        self.assertEqual(ledger["rules"], [rule("a", None, "once", name="a")])
        self.assertEqual(ledger["instances"], [{"rule_id": "a", "occurs_on": "2027-01-01",
                                                "surface_from": "2027-01-01", "status": "pending"}])

    def test_save_is_sorted_and_refuses_a_broken_ledger(self):
        lg.save({"rules": [rule("b", None), rule("a", None)], "instances": []})
        self.assertEqual([r["id"] for r in json.loads(self.read("data", "ledger.json"))["rules"]], ["a", "b"])
        with self.assertRaises(c.RamError):
            lg.save({"rules": [rule("a", None), rule("a", None)], "instances": []})
        with self.assertRaises(c.RamError):
            lg.save({"rules": [rule("a", None)], "instances": [{"rule_id": "a", "occurs_on": "2027-01-01",
                                                                "surface_from": "2027-01-01", "status": "lost"}]})
        self.assertEqual(os.listdir(self.data), ["ledger.json"])  # no temp files left behind


class Cli(RamCase):
    def test_add_set_date_due_done_round_trip(self):
        code, out, _ = self.cli(lg.main, "add", "--id", "gift", "--name", "Buy a gift", "--recurrence", "annual",
                                "--lead", "7", "--prep", "pick it, wrap it")
        self.assertEqual(code, 0)
        self.assertIn("UNCONFIRMED", out)
        self.assertIn("already present and identical", self.cli(
            lg.main, "add", "--id", "gift", "--name", "Buy a gift", "--recurrence", "annual", "--lead", "7",
            "--prep", "pick it, wrap it")[1])
        self.assertEqual(self.cli(lg.main, "add", "--id", "gift", "--name", "Other")[0], 1)
        code, out, _ = self.cli(lg.main, "set-date", "--id", "gift", "--date", "2026-01-12", "--as-of", "2027-01-01")
        self.assertIn("UNCONFIRMED -> 01-12", out)
        self.assertIn("+ gift -> 2027-01-12 (surfaces 2027-01-05)", out)
        code, out, _ = self.cli(lg.main, "due", "--as-of", "2027-01-06")
        self.assertIn("- **Buy a gift** — 2027-01-12 · in 6 days · new", out)
        self.assertIn("  - [ ] wrap it", out)
        code, out, _ = self.cli(lg.main, "due", "--as-of", "2027-01-06", "--json")
        self.assertFalse(json.loads(out)["items"][0]["newly_surfaced"])
        self.assertEqual(self.cli(lg.main, "done", "--rule", "gift", "--occurs", "2027-01-12")[1],
                         "gift @ 2027-01-12: surfaced -> done\n")
        self.assertIn("already done", self.cli(lg.main, "done", "--rule", "gift", "--occurs", "2027-01-12")[1])
        self.assertIn("Nothing on the radar", self.cli(lg.main, "due", "--as-of", "2027-01-06")[1])

    def test_no_mark_leaves_the_file_alone(self):
        lg.save({"rules": [rule("a", "2027-01-02")], "instances": [
            {"rule_id": "a", "occurs_on": "2027-01-02", "surface_from": "2027-01-01", "status": "pending"}]})
        before = self.read("data", "ledger.json")
        self.cli(lg.main, "due", "--as-of", "2027-01-01", "--no-mark")
        self.assertEqual(self.read("data", "ledger.json"), before)

    def test_bad_input_names_the_fix(self):
        cases = [(("add", "--id", "bad id", "--name", "x"), "--id must be"),
                 (("add", "--id", "a", "--name", "x", "--date", "01-02"), "one-shot, so --date must be YYYY-MM-DD"),
                 (("add", "--id", "a", "--name", "x", "--recurrence", "weekly"), "--recurrence must be one of"),
                 (("set-date", "--id", "nope", "--date", "2027-01-01"), "no rule with id"),
                 (("due", "--as-of", "2027-02-30"), "--as-of must be YYYY-MM-DD"),
                 (("expand", "--horizon-days", "many"), "--horizon-days must be a number"),
                 (("skip", "--rule", "a", "--occurs", "soon"), "--occurs must be YYYY-MM-DD"),
                 (("fly",), 'unknown verb "fly"')]
        for argv, message in cases:
            code, _, err = self.cli(lg.main, *argv)
            self.assertEqual(code, 1, argv)
            self.assertIn(message, err, argv)

    def test_help_and_list(self):
        self.assertIn("ram ledger init", self.cli(lg.main)[1])
        out = self.cli(lg.main, "list", "--as-of", "2027-01-01")[1]
        self.assertIn("RULES (0)", out)
        self.assertIn("not created yet", out)
