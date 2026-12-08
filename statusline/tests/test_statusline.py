"""Tests for the JetOS statusline (ISA ISC-23): the card's shape, states, pace, missing data, settings and speed."""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import jetos_statusline as sl  # noqa: E402

ANSI = re.compile(r"\x1b\[[0-9;]*m")
NOW = dt.datetime(2026, 12, 6, 15, 0).astimezone().timestamp()
WEATHER = {"fetched_at": NOW, "place": "Lakewood, CO", "temp": 72, "code": 0, "is_day": True,
           "tomorrow": {"hi": 75, "lo": 51, "code": 2}}
GIT = {"branch": "main", "ahead": 2, "dirty": True}


def event(ctx=34, week=41, resets_in_days=4.0, effort="xhigh", cwd=None):
    e = {"model": {"display_name": "Opus 5.5"}, "effort": {"level": effort},
         "workspace": {"current_dir": cwd or os.path.expanduser("~/projects/jetos")}}
    if ctx is not None:
        e["context_window"] = {"used_percentage": ctx}
    if week is not None:
        e["rate_limits"] = {"seven_day": {"used_percentage": week, "resets_at": int(NOW + resets_in_days * 86400)}}
    return e


def card(ev, settings=None, weather=WEATHER, git=GIT, mode="dark"):
    s = {**sl.DEFAULTS, **(settings or {})}
    return sl.render(ev, NOW, s, {"dark": {}, "light": {}}, mode, weather, git)


def plain(lines):
    return [ANSI.sub("", line) for line in lines]


def cells(text):
    """Width in terminal cells: every character is 1, except VS16, which widens the emoji before it to 2."""
    return len(text)


class Shape(unittest.TestCase):
    def test_the_calm_card_matches_the_design(self):
        lines = plain(card(event()))
        self.assertEqual(len(lines), 4)
        self.assertTrue(lines[0].startswith("╭─ ☀️ 72° Lakewood, CO "))
        self.assertTrue(lines[0].endswith(" tomorrow 🌤️ 75°/51° ─╮"))
        self.assertIn("CONTEXT: 34%", lines[1])
        self.assertIn("WEEK: 41%", lines[1])
        self.assertIn("resets ", lines[1])
        self.assertIn("~/projects/jetos", lines[2])
        self.assertIn(" main ↑2 ●", lines[2])
        self.assertIn("Opus 5.5", lines[2])
        self.assertIn("xhigh", lines[2])
        self.assertTrue(lines[3].startswith("╰") and lines[3].endswith("╯"))

    def test_every_line_is_exactly_the_card_width(self):
        cases = [event(), event(ctx=None, week=None), event(cwd="/tmp"),
                 event(cwd=os.path.expanduser("~/projects/some/very/long/path/that/would/not/fit/in/the/card")),
                 event(effort="")]
        for ev in cases:
            for weather in (WEATHER, None):
                for line in plain(card(ev, weather=weather)):
                    self.assertEqual(cells(line), 78, line)
        for line in plain(card(event(), settings={"width": 96})):
            self.assertEqual(cells(line), 96, line)

    def test_a_long_path_is_shortened_to_fit(self):
        long = os.path.expanduser("~/projects/some/very/long/path/that/would/not/fit/in/the/card")
        row = plain(card(event(cwd=long)))[2]
        self.assertIn("…/the/card", row)
        self.assertIn("Opus 5.5", row)

    def test_a_long_branch_fits_when_the_card_fills_the_owners_terminal(self):
        ev = event(cwd=os.path.expanduser("~/projects/example-mobile-client"))
        git = {"branch": "docs/mobile-universal-links-shipped", "ahead": 0, "dirty": True}
        lines = plain(sl.render(ev, NOW, sl.DEFAULTS, {"dark": {}, "light": {}}, "dark", WEATHER, git, columns=106))
        for line in lines:
            self.assertEqual(cells(line), 102, line)
        self.assertIn("docs/mobile-universal-links-shipped", lines[2])
        self.assertIn("Opus 5.5", lines[2])
        self.assertIn("xhigh", lines[2])


class States(unittest.TestCase):
    def color(self, role, mode="dark"):
        return sl.sgr(sl.PALETTES[mode][role], bold=True)

    def test_context_and_week_move_from_calm_to_warning_to_alarm(self):
        for pct, role in ((34, "calm"), (62, "warn"), (86, "alarm")):
            raw = card(event(ctx=pct, week=pct, resets_in_days=7 * (1 - pct / 100)))[1]
            self.assertIn(f"\x1b[0;{self.color(role)}mCONTEXT: {pct}%", raw)
            self.assertIn(f"\x1b[0;{self.color(role)}mWEEK: {pct}%", raw)

    def test_the_boundaries_are_exact(self):
        for pct, expected in ((49, "calm"), (50, "warn"), (79, "warn"), (80, "alarm")):
            self.assertEqual(sl.level(pct, sl.DEFAULTS), expected, pct)

    def test_the_frame_turns_red_at_80(self):
        red = sl.sgr(sl.PALETTES["dark"]["alarm"])
        self.assertTrue(card(event(ctx=86))[0].startswith(f"\x1b[0;{red}m╭"))
        self.assertFalse(card(event(ctx=40))[0].startswith(f"\x1b[0;{red}m╭"))

    def test_light_mode_uses_the_light_palette(self):
        raw = card(event(), mode="light")[1]
        self.assertIn(sl.sgr(sl.PALETTES["light"]["calm"], bold=True), raw)


class Pace(unittest.TestCase):
    def test_on_pace_shows_the_reset_day(self):
        w = sl.week_state(event(week=41, resets_in_days=4.0), NOW, sl.DEFAULTS)
        self.assertEqual((w["par"], w["pace"]), (43, "ok"))
        reset_day = dt.datetime.fromtimestamp(NOW + 4 * 86400).astimezone().strftime("%a")
        self.assertIn(f"resets {reset_day}", plain(card(event(week=41, resets_in_days=4.0)))[1])

    def test_ten_points_ahead_warns_with_the_day_it_runs_out(self):
        ev = event(week=41, resets_in_days=5.0)  # par 29, 12 ahead
        w = sl.week_state(ev, NOW, sl.DEFAULTS)
        self.assertEqual((w["par"], w["ahead"], w["pace"]), (29, 12, "warn"))
        row = plain(card(ev))[1]
        self.assertIn(f"out by {w['out_label']}", row)
        self.assertNotIn("resets", row)

    def test_twenty_five_ahead_is_an_alarm_and_reddens_the_frame(self):
        ev = event(week=46, resets_in_days=5.6)  # par 20, 26 ahead
        self.assertEqual(sl.week_state(ev, NOW, sl.DEFAULTS)["pace"], "alarm")
        self.assertTrue(card(ev)[0].startswith(f"\x1b[0;{sl.sgr(sl.PALETTES['dark']['alarm'])}m╭"))

    def test_early_small_usage_is_not_judged(self):
        ev = event(week=15, resets_in_days=6.9)  # far ahead of a tiny par, but under 20% used
        self.assertEqual(sl.week_state(ev, NOW, sl.DEFAULTS)["pace"], "ok")

    def test_the_run_out_time_is_an_hour_when_it_is_today(self):
        ev = event(week=95, resets_in_days=1.0)  # 95 used, par 86: out within hours
        w = sl.week_state(ev, NOW, {**sl.DEFAULTS, "pace_warn": 5})
        self.assertRegex(w["out_label"], r"^\d{1,2}(am|pm)$")

    def test_iso_reset_times_are_read_too(self):
        iso = dt.datetime.fromtimestamp(NOW + 4 * 86400, dt.timezone.utc).isoformat()
        w = sl.week_state({"rate_limits": {"seven_day": {"utilization": 41, "resets_at": iso}}}, NOW, sl.DEFAULTS)
        self.assertEqual(w["par"], 43)


class MissingData(unittest.TestCase):
    def test_no_weather_yet(self):
        top = plain(card(event(), weather=None))[0]
        self.assertTrue(top.startswith("╭─ weather pending "))

    def test_no_context_or_weekly_numbers_yet(self):
        row = plain(card(event(ctx=None, week=None)))[1]
        self.assertIn("CONTEXT: --%", row)
        self.assertIn("WEEK: --%", row)

    def test_outside_a_repo_shows_just_the_path(self):
        row = plain(card(event(cwd=os.path.expanduser("~")), git=None))[2]
        self.assertIn(sl.ICON_HOME + " ~", row)
        self.assertNotIn(sl.ICON_BRANCH, row)

    def test_night_and_weather_codes_pick_icons(self):
        self.assertEqual(sl.wmo_icon(0, is_day=False), "🌙")
        self.assertEqual(sl.wmo_icon(63), "🌧")
        self.assertEqual(sl.wmo_icon(999), "☁")


class Settings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JETOS_CONFIG_DIR": self.tmp.name, "JETOS_CACHE_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write(self, text):
        with open(os.path.join(self.tmp.name, "statusline.toml"), "w") as f:
            f.write(text)

    def test_turning_parts_off_removes_them(self):
        self.write("weather = false\ngit = false\neffort = false\n")
        s, colors = sl.load_settings()
        lines = plain(sl.render(event(), NOW, s, colors, "dark", WEATHER, GIT))
        self.assertNotIn("Lakewood", lines[0])
        self.assertNotIn("main", lines[2])
        self.assertNotIn("xhigh", lines[2])
        self.assertTrue(all(cells(line) == 78 for line in lines))

    def test_turning_off_both_gauges_drops_their_row(self):
        self.write("context = false\nweek = false\n")
        s, colors = sl.load_settings()
        self.assertEqual(len(sl.render(event(), NOW, s, colors, "dark", WEATHER, GIT)), 3)

    def test_a_palette_override_is_used(self):
        self.write('[colors.dark]\ncalm = "#00ff00"\n')
        s, colors = sl.load_settings()
        raw = sl.render(event(), NOW, s, colors, "dark", WEATHER, GIT)[1]
        self.assertIn("38;2;0;255;0", raw)

    def test_bad_values_and_a_broken_file_fall_back_to_defaults(self):
        self.write('width = "wide"\n[colors.dark]\ncalm = "green"\n')
        self.assertEqual(sl.load_settings(), (sl.DEFAULTS, {"dark": {}, "light": {}}))
        self.write("this is not toml [")
        self.assertEqual(sl.load_settings()[0], sl.DEFAULTS)

    def test_width_is_auto_or_a_number_of_columns(self):
        for text, expected in (('width = "auto"\n', "auto"), ("width = 100\n", 100), ("width = true\n", "auto")):
            self.write(text)
            self.assertEqual(sl.load_settings()[0]["width"], expected, text)


class Cache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JETOS_CACHE_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def save(self, age):
        with open(sl.cache_path(), "w") as f:
            json.dump({**WEATHER, "fetched_at": NOW - age}, f)

    def test_fresh_stale_and_dropped(self):
        self.save(60)
        self.assertEqual(sl.read_cache(NOW)[1], False)
        self.save(sl.STALE_AFTER + 60)
        weather, stale = sl.read_cache(NOW)
        self.assertTrue(weather and stale)
        self.save(sl.DROP_AFTER + 60)
        self.assertEqual(sl.read_cache(NOW), (None, True))

    def test_a_refresh_starts_at_most_once_per_lock_window(self):
        with mock.patch.object(sl.subprocess, "Popen") as popen:
            sl.start_refresh(NOW)
            sl.start_refresh(NOW + 5)
            self.assertEqual(popen.call_count, 1)
            self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_the_cache_record_from_real_answers(self):
        place = {"city": "Lakewood", "region": "Colorado", "country": "US", "loc": "39.70,-105.08"}
        forecast = {"current": {"temperature_2m": 71.6, "weather_code": 1, "is_day": 1},
                    "daily": {"temperature_2m_max": [74.1, 75.4], "temperature_2m_min": [50.2, 51.0],
                              "weather_code": [1, 3]}}
        rec = sl.build_cache(place, forecast, NOW)
        self.assertEqual((rec["place"], rec["temp"], rec["tomorrow"]), ("Lakewood, CO", 72,
                                                                          {"hi": 75, "lo": 51, "code": 3}))
        self.assertEqual(sl.build_cache({**place, "country": "CA", "region": "Ontario", "city": "Ottawa"},
                                        forecast, NOW)["place"], "Ottawa, Ontario")

    def test_a_failed_refresh_keeps_the_old_cache(self):
        self.save(sl.STALE_AFTER + 60)
        with mock.patch.object(sl, "fetch_json", side_effect=OSError("offline")):
            self.assertEqual(sl.refresh(sl.DEFAULTS), 1)
        self.assertEqual(sl.read_cache(NOW)[0]["place"], "Lakewood, CO")


class Git(unittest.TestCase):
    def test_branch_ahead_and_dirty_from_a_real_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            run = lambda *a: subprocess.run(["git", "-C", tmp, *a], capture_output=True, env=env)  # noqa: E731
            run("init", "-q", "-b", "main")
            run("-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "a")
            self.assertEqual(sl.git_state(tmp), {"branch": "main", "ahead": 0, "dirty": False})
            with open(os.path.join(tmp, "f.txt"), "w") as f:
                f.write("x")
            self.assertTrue(sl.git_state(tmp)["dirty"])
        self.assertIsNone(sl.git_state(tempfile.gettempdir() + "/definitely-not-a-repo-xyz"))


class AsClaudeCodeRunsIt(unittest.TestCase):
    def test_renders_fast_with_a_cold_cache_and_never_waits_on_the_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "JETOS_CACHE_DIR": tmp, "JETOS_CONFIG_DIR": tmp}
            with open(os.path.join(tmp, "statusline.toml"), "w") as f:
                f.write('appearance = "dark"\n')
            start = time.monotonic()
            p = subprocess.run([sys.executable, os.path.join(HERE, "..", "jetos_statusline.py")],
                               input=json.dumps(event()), capture_output=True, text=True, timeout=10, env=env)
            elapsed = time.monotonic() - start
            self.assertEqual(p.returncode, 0, p.stderr)
            lines = plain(p.stdout.rstrip("\n").split("\n"))
            self.assertEqual(len(lines), 4)
            self.assertIn("weather pending", lines[0])
            self.assertLess(elapsed, 1.0)

    def widths(self, columns, toml=""):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if k != "COLUMNS"}
            env.update({"JETOS_CACHE_DIR": tmp, "JETOS_CONFIG_DIR": tmp})
            if columns is not None:
                env["COLUMNS"] = str(columns)
            with open(os.path.join(tmp, "statusline.toml"), "w") as f:
                f.write('appearance = "dark"\n' + toml)
            p = subprocess.run([sys.executable, os.path.join(HERE, "..", "jetos_statusline.py")],
                               input=json.dumps(event()), capture_output=True, text=True, timeout=10, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            return [cells(line) for line in plain(p.stdout.rstrip("\n").split("\n"))]

    def test_the_card_fills_the_terminal_less_its_edge_margin(self):
        self.assertEqual(set(self.widths(120)), {116})

    def test_without_a_terminal_width_the_card_is_78(self):
        self.assertEqual(set(self.widths(None)), {78})

    def test_a_width_in_settings_wins_over_the_terminal(self):
        self.assertEqual(set(self.widths(120, "width = 90\n")), {90})

    def test_a_narrow_terminal_still_gets_the_60_column_floor(self):
        widths = self.widths(40)
        self.assertEqual((widths[0], widths[-1]), (60, 60))

    def test_bad_input_still_renders_a_card(self):
        p = subprocess.run([sys.executable, os.path.join(HERE, "..", "jetos_statusline.py")], input="not json",
                           capture_output=True, text=True, timeout=10,
                           env={**os.environ, "JETOS_CACHE_DIR": tempfile.gettempdir() + "/jetos-sl-test"})
        self.assertEqual(p.returncode, 0)
        self.assertEqual(len(p.stdout.rstrip("\n").split("\n")), 4)


if __name__ == "__main__":
    unittest.main()
