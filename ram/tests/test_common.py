"""Tests for what Ram's engines share (ISA ISC-32): config, paths, dates, flags and the CLI dispatch."""
import datetime as dt
import io
import os
import sys
from unittest import mock

from helpers import RamCase
import common as c
import jetos_ram


class Config(RamCase):
    def test_no_file_means_defaults(self):
        cfg = c.load_config()
        self.assertEqual((cfg["timezone"], cfg["quiet_start"], cfg["quiet_end"], cfg["source"]),
                         ("America/Los_Angeles", "21:30", "06:30", "defaults"))

    def test_the_lifeos_shape_reads_unchanged(self):
        self.write("data/config.toml", '[cos]\ntimezone = "America/Phoenix"\nquiet_hours_start = "22:00"\n'
                                       'quiet_hours_end = "7:00"\nbrief_ready_by = "07:15"\nmode = "drafts-only"\n')
        cfg = c.load_config()
        self.assertEqual((cfg["timezone"], cfg["quiet_start"], cfg["quiet_end"], cfg["brief_ready_by"],
                          cfg["warnings"]), ("America/Phoenix", "22:00", "07:00", "07:15", []))

    def test_other_quiet_hour_shapes(self):
        self.write("data/config.toml", 'quiet = "23:00 – 05:45"\n')
        self.assertEqual(c.load_config()["quiet_start"], "23:00")
        self.write("data/config.toml", '[quiet_hours]\nstart = "20:00"\nend = "06:00"\n')
        self.assertEqual(c.load_config()["quiet_end"], "06:00")

    def test_bad_values_fall_back_with_a_warning(self):
        self.write("data/config.toml", 'timezone = "Mars/Olympus"\nquiet = "late"\nbrief_ready_by = "25:00"\n')
        cfg = c.load_config()
        self.assertEqual((cfg["timezone"], cfg["quiet_start"], cfg["brief_ready_by"]),
                         ("America/Los_Angeles", "21:30", "06:30"))
        self.assertEqual(len(cfg["warnings"]), 3)
        self.write("data/config.toml", "this is = = not toml")
        cfg = c.load_config()
        self.assertEqual(cfg["source"], "defaults")
        self.assertIn("unreadable", cfg["warnings"][0])

    def test_paths_follow_the_environment(self):
        with mock.patch.dict(os.environ, {"JETOS_RAM_DIR": "", "JETOS_CONFIG_DIR": "/cfg", "JETOS_STATE_DIR": "/st"}):
            self.assertEqual((c.ram_dir(), c.state_dir()), ("/cfg/ram", "/st/ram"))


class Dates(RamCase):
    def test_date_checks(self):
        self.assertTrue(c.is_iso_date("2028-02-29"))
        self.assertFalse(c.is_iso_date("2027-02-29"))
        self.assertFalse(c.is_iso_date("2027-1-02"))
        self.assertTrue(c.is_month_day("02-29"))
        self.assertFalse(c.is_month_day("04-31"))
        self.assertEqual(c.relative_days(-1), "yesterday")
        self.assertEqual(c.relative_days(-3), "3 days ago")
        self.assertEqual(c.weekday_of("2027-01-04"), "Monday")

    def test_dayparts_and_the_clock_in_a_zone(self):
        self.assertEqual([c.daypart_of(m) for m in (299, 300, 719, 720, 1019, 1020, 1289, 1290)],
                         ["night", "morning", "morning", "afternoon", "afternoon", "evening", "evening", "night"])
        with mock.patch.object(c, "now_utc", return_value=dt.datetime(2027, 1, 4, 3, 0, tzinfo=dt.timezone.utc)):
            self.assertEqual(c.today_in("America/Los_Angeles"), "2027-01-03")
            self.assertEqual(c.today_in("UTC"), "2027-01-04")
            self.assertEqual(c.now_in("America/Los_Angeles"), "2027-01-03 19:00 PST")

    def test_sorting_ignores_case_first(self):
        self.assertEqual(sorted(["beta", "Alpha", "alpha"], key=c.collate_key), ["alpha", "Alpha", "beta"])


class Flags(RamCase):
    def test_parse(self):
        self.assertEqual(c.parse_args(["due", "--as-of", "2027-01-01", "--json", "--lead=3", "--x", "--y"]),
                         (["due"], {"as-of": "2027-01-01", "json": True, "lead": "3", "x": True, "y": True}))
        self.assertTrue(c.flag_bool({"a": "yes"}, "a"))
        self.assertFalse(c.flag_bool({"a": "0"}, "a"))
        self.assertEqual(c.flag_int({"n": "7.9"}, "n", 0), 7)
        with self.assertRaises(c.RamError):
            c.flag_int({"n": "inf"}, "n", 0)

    def test_atomic_write_replaces_whole_files(self):
        path = os.path.join(self.state, "deep", "f.txt")
        c.atomic_write(path, "one")
        c.atomic_write(path, "two")
        self.assertEqual(self.read("state", "deep", "f.txt"), "two")
        self.assertEqual(os.listdir(os.path.dirname(path)), ["f.txt"])
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)


class Dispatch(RamCase):
    def test_bin_jetos_ram_routes_to_each_engine(self):
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            self.assertEqual(jetos_ram.main([]), 2)
        self.assertIn("ram triage", err.getvalue())
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            self.assertEqual(jetos_ram.main(["ledger", "list", "--as-of", "2027-01-01"]), 0)
        self.assertIn("RULES (0)", out.getvalue())

    def test_the_jetos_command_line_reaches_ram(self):
        import subprocess
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
        p = subprocess.run([sys.executable, os.path.join(root, "bin", "jetos"), "ram", "ledger", "due",
                            "--as-of", "2027-01-01"], capture_output=True, text=True, timeout=30, env={**os.environ})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, "Due as of 2027-01-01\n\n- Nothing on the radar.\n")
