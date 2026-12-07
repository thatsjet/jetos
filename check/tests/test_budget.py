"""Tests for the context budget (ISA ISC-1, check/budget.py). Hooks and plugins are built in temp folders; the
real repo is measured last, so a hook that stops speaking on its fixtures, or a CLAUDE.md that grows, fails here."""
import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, CHECK)
import budget  # noqa: E402
import runner  # noqa: E402

ROOT = os.path.abspath(os.path.join(CHECK, ".."))
sys.path.insert(0, os.path.join(ROOT, "install"))
import pstack  # noqa: E402

NOW = dt.datetime(2026, 12, 6, 18, 30, tzinfo=dt.timezone.utc)


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def context_hook(event, words_expr):
    """A hook script that adds `words_expr` (a Python expression over `event`) as additionalContext."""
    return ("import json, sys\n"
            "event = json.load(sys.stdin)\n"
            f"text = {words_expr}\n"
            "if text:\n"
            f"    print(json.dumps({{'hookSpecificOutput': {{'hookEventName': '{event}', 'additionalContext': text}}}}))\n")


SILENT_HOOK = "import sys\nsys.stdin.read()\n"
CRASHING_HOOK = "import sys\nsys.stdin.read()\nraise SystemExit(3)\n"


class TempRepo(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.manifest = {"SessionStart": [], "UserPromptSubmit": [], "Stop": []}

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def hook(self, event, name, source):
        write(self.root, f"hooks/{name}", source)
        self.manifest[event].append((None, name, 5))

    def measure_hooks(self):
        return budget.measure_jetos_hooks(self.root, self.manifest, runner.clean_env(), NOW)


class Frontmatter(unittest.TestCase):
    def test_quoted_plain_and_continued_values(self):
        meta = budget.frontmatter('---\nname: x\ndescription: "Say \\"hi\\" twice"\nnote: it\'s\n  continued here\n'
                                  "other: 'it''s'\n---\nbody\n")
        self.assertEqual(meta, {"name": "x", "description": 'Say "hi" twice', "note": "it's continued here",
                                "other": "it's"})

    def test_block_scalars(self):
        meta = budget.frontmatter("---\ndescription: >\n  folded over\n  two lines\nlit: |-\n  a\n  b\n---\n")
        self.assertEqual(meta["description"], "folded over two lines")
        self.assertEqual(meta["lit"], "a\nb")

    def test_no_block_or_an_unclosed_one(self):
        self.assertEqual(budget.frontmatter("# just markdown\n"), {})
        self.assertEqual(budget.frontmatter("---\nname: x\n"), {})


class Descriptions(TempRepo):
    def test_names_and_descriptions_count_and_uninvocable_skills_do_not(self):
        write(self.root, "p/skills/a/SKILL.md", "---\nname: a\ndescription: one two three\n---\nbody words here\n")
        write(self.root, "p/skills/b/SKILL.md", "---\nname: b\ndescription: four five\n"
                                                "disable-model-invocation: true\n---\n")
        write(self.root, "p/skills/notes/README.md", "---\nname: notes\ndescription: not a skill\n---\n")
        write(self.root, "p/commands/deep/c.md", "---\ndescription: six seven\n---\n")
        write(self.root, "p/agents/d.md", "---\nname: d\ndescription: eight\nmodel: opus\n---\n")
        self.assertEqual(budget.plugin_descriptions(os.path.join(self.root, "p")),
                         {"skills": 4, "commands": 2, "agents": 2})

    def test_a_missing_plugin_folder_counts_nothing(self):
        self.assertEqual(budget.plugin_descriptions(os.path.join(self.root, "nope")),
                         {"skills": 0, "commands": 0, "agents": 0})


class Injected(unittest.TestCase):
    def test_what_claude_code_adds_to_context(self):
        ctx = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "a b c"}}
        self.assertEqual(budget.injected(json.dumps(ctx)), "a b c")
        self.assertEqual(budget.injected("plain text out\n"), "plain text out")
        self.assertEqual(budget.injected(json.dumps({"decision": "block", "reason": "no"})), "")
        self.assertEqual(budget.injected(json.dumps({"systemMessage": "for the user"})), "")
        self.assertEqual(budget.injected(json.dumps({"hookSpecificOutput": "odd"})), "")
        self.assertEqual(budget.injected("[1, 2]"), "[1, 2]")
        self.assertEqual(budget.injected("  \n"), "")


class ZoneFor(unittest.TestCase):
    def test_every_daypart_is_reachable_from_every_hour(self):
        for utc_hour in range(24):
            now = dt.datetime(2026, 12, 6, utc_hour, 30, tzinfo=dt.timezone.utc)
            for target in budget.DAYPART_HOURS.values():
                self.assertEqual(now.astimezone(ZoneInfo(budget.zone_for(target, now))).hour, target,
                                 (utc_hour, target))


class FixtureEnv(unittest.TestCase):
    def test_scrubs_what_changes_a_hooks_output_and_stays_inside_the_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = {"PATH": "/usr/bin", "CLAUDE_CODE_ENTRYPOINT": "sdk-cli", "CLAUDE_AGENT_TYPE": "Opus",
                    "JETOS_RAM_GREETING_OFF": "1", "JETOS_MEMORY_DIR": "/real/memory", "HOME": "/real/home"}
            env = budget.fixture_env(base, tmp, "Etc/GMT-3")
            for name in ("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_AGENT_TYPE", "JETOS_RAM_GREETING_OFF"):
                self.assertNotIn(name, env)
            for name in ("HOME", "JETOS_CONFIG_DIR", "JETOS_STATE_DIR", "JETOS_MEMORY_DIR", "JETOS_COMPASS_DIR"):
                self.assertTrue(env[name].startswith(tmp), name)
            self.assertEqual(env["JETOS_VOICE_DISABLED"], "1")
            self.assertEqual(env["PATH"], "/usr/bin")
            with open(os.path.join(env["JETOS_MEMORY_DIR"], "core.md")) as f:
                lines = f.read().splitlines()
            self.assertEqual(sum(len(line.split()) for line in lines), budget.CORE_CAP + 100)
            self.assertEqual({len(line.split()) for line in lines}, {10})  # whole lines land exactly on the cap
            with open(os.path.join(env["JETOS_CONFIG_DIR"], "ram", "config.toml")) as f:
                self.assertIn('timezone = "Etc/GMT-3"', f.read())


class JetosHooks(TempRepo):
    def test_each_hooks_worst_fixture_counts_and_hooks_add_up(self):
        self.hook("SessionStart", "start.py", context_hook("SessionStart", "'one two three'"))
        self.hook("UserPromptSubmit", "echo.py", context_hook("UserPromptSubmit", "event['prompt']"))
        self.hook("UserPromptSubmit", "short.py", context_hook("UserPromptSubmit", "'x y' if event['prompt'] == "
                                                                                   "'push' else ''"))
        session, prompt, problems = self.measure_hooks()
        self.assertEqual(problems, [])
        self.assertEqual(session, {"start.py": 3})
        self.assertEqual(prompt, {"echo.py": max(len(p.split()) for p in budget.PROMPTS), "short.py": 2})

    def test_a_hook_that_never_speaks_is_not_measured_and_fails(self):
        self.hook("UserPromptSubmit", "quiet.py", SILENT_HOOK)
        _, prompt, problems = self.measure_hooks()
        self.assertEqual(prompt, {"quiet.py": 0})
        self.assertIn("hooks/quiet.py (UserPromptSubmit) added nothing on any budget fixture", "\n".join(problems))

    def test_a_crashing_hook_fails_once_not_as_silence(self):
        self.hook("SessionStart", "boom.py", CRASHING_HOOK)
        _, _, problems = self.measure_hooks()
        self.assertTrue(problems)
        self.assertTrue(all("hooks/boom.py (SessionStart) exited 3" in p for p in problems), problems)

    def test_a_hook_whose_own_check_failed_is_a_problem_not_a_measurement(self):
        notice = "'JetOS hook x.py failed (KeyError); its check did not run.'"
        self.hook("SessionStart", "x.py", context_hook("SessionStart", notice))
        self.hook("UserPromptSubmit", "y.py", "import json, sys\nsys.stdin.read()\nprint(json.dumps({'decision': "
                                              "'block', 'reason': 'JetOS hook y.py failed (TypeError), so blocked.'}))\n")
        session, prompt, problems = self.measure_hooks()
        self.assertEqual((session, prompt), ({"x.py": 0}, {"y.py": 0}))
        text = "\n".join(problems)
        self.assertIn("hooks/x.py (SessionStart) failed on a budget fixture", text)
        self.assertIn("hooks/y.py (UserPromptSubmit) failed on a budget fixture", text)

    def test_the_format_recorder_runs_before_the_prompts(self):
        self.hook("Stop", budget.FORMAT_RECORDER, "import json, os, sys\nevent = json.load(sys.stdin)\n"
                  "os.makedirs(os.environ['JETOS_STATE_DIR'], exist_ok=True)\n"
                  "open(os.path.join(os.environ['JETOS_STATE_DIR'], 'rec'), 'w').write(event['last_assistant_message'])\n")
        self.hook("UserPromptSubmit", "reminder.py", context_hook(
            "UserPromptSubmit", "open(__import__('os').path.join(__import__('os').environ['JETOS_STATE_DIR'], 'rec'))"
                                ".read()[:20]"))
        _, prompt, problems = self.measure_hooks()
        self.assertEqual(problems, [])
        self.assertGreater(prompt["reminder.py"], 0)

    def test_the_isa_recorder_runs_before_the_prompts_from_its_repo(self):
        self.hook("Stop", budget.ISA_RECORDER, "import json, os, sys\nevent = json.load(sys.stdin)\n"
                  "os.makedirs(os.environ['JETOS_STATE_DIR'], exist_ok=True)\n"
                  "assert os.getcwd() == os.path.realpath(event['cwd'])\n"
                  "open(os.path.join(os.environ['JETOS_STATE_DIR'], 'rec'), 'w').write(event['transcript_path'])\n")
        self.hook("UserPromptSubmit", "reminder.py", context_hook(
            "UserPromptSubmit", "open(__import__('os').path.join(__import__('os').environ['JETOS_STATE_DIR'], 'rec'))"
                                ".read()"))
        _, prompt, problems = self.measure_hooks()
        self.assertEqual(problems, [])
        self.assertEqual(prompt["reminder.py"], 1)

    def test_the_isa_fixture_owes_every_isa_more_files_than_the_reminder_shows(self):
        sys.path.insert(0, os.path.join(ROOT, "hooks"))
        import isa_sync
        from jetos_hook import turn_tool_calls
        with tempfile.TemporaryDirectory() as tmp:
            event = budget.isa_fixture(tmp)
            calls, _ = turn_tool_calls(event["transcript_path"])
            owed = isa_sync.owed(calls, event["cwd"])
        self.assertEqual(len(owed), budget.ISA_FIXTURE_PROJECTS)
        self.assertGreater(len(owed), isa_sync.MAX_ISAS_SHOWN)
        self.assertTrue(all(len(files) == budget.ISA_FIXTURE_FILES > isa_sync.MAX_FILES_SHOWN
                            for files in owed.values()))

    def test_session_hooks_run_at_every_time_of_day(self):
        self.hook("SessionStart", "tz.py", context_hook("SessionStart", "open(__import__('os').path.join(__import__"
                                                                        "('os').environ['JETOS_CONFIG_DIR'], 'ram', "
                                                                        "'config.toml')).read()"))
        seen = []
        real = budget.jetos_hook_words

        def spy(path, event, env, cwd):
            with open(os.path.join(env["JETOS_CONFIG_DIR"], "ram", "config.toml")) as f:
                seen.append(f.read().split('"')[1])
            return real(path, event, env, cwd)

        budget.jetos_hook_words = spy
        try:
            self.measure_hooks()
        finally:
            budget.jetos_hook_words = real
        hours = sorted(NOW.astimezone(ZoneInfo(z)).hour for z in seen)
        self.assertEqual(hours, sorted(budget.DAYPART_HOURS.values()))


PSTACK_SKILL = "---\nname: s\ndescription: a b c\n---\n"


def fake_pstack(root, hooks=None):
    """A vendored pstack with one skill (4 words), one agent (3) and a SessionStart note (4), pinned to v1.0.0."""
    write(root, f"{budget.PSTACK_PLUGIN}/skills/s/SKILL.md", PSTACK_SKILL)
    write(root, f"{budget.PSTACK_PLUGIN}/agents/g.md", "---\nname: g\ndescription: d e\n---\n")
    write(root, f"{budget.PSTACK_PLUGIN}/hooks/note", "#!/bin/sh\ncat >/dev/null\necho you have a stack\n")
    hooks = hooks or {"SessionStart": [{"matcher": "startup", "hooks": [
        {"type": "command", "command": '"${CLAUDE_PLUGIN_ROOT}/hooks/note"'}]}]}
    os.chmod(os.path.join(root, budget.PSTACK_PLUGIN, "hooks", "note"), 0o755)
    write(root, f"{budget.PSTACK_PLUGIN}/hooks/hooks.json", json.dumps({"hooks": hooks}))
    write(root, budget.LOCK, json.dumps({"tag": "v1.0.0"}))


def pstack_baseline(**words):
    parts = {"skills": 4, "commands": 0, "agents": 3, "session_start": 4, "per_prompt": 0}
    parts.update(words)
    return {"tag": "v1.0.0", "words": parts, "total": sum(parts.values())}


class Pstack(TempRepo):
    def plugin(self, hooks=None):
        fake_pstack(self.root, hooks)

    def baseline(self, **words):
        return pstack_baseline(**words)

    def test_measures_descriptions_and_runs_its_hooks_as_claude_code_does(self):
        self.plugin()
        parts, problems = budget.measure_pstack(self.root, runner.clean_env())
        self.assertEqual(problems, [])
        self.assertEqual(parts, {"skills": 4, "commands": 0, "agents": 3, "session_start": 4, "per_prompt": 0})

    def test_a_hook_that_is_not_a_command_cannot_be_measured(self):
        self.plugin({"UserPromptSubmit": [{"hooks": [{"type": "prompt", "prompt": "judge this"}]}]})
        _, problems = budget.measure_pstack(self.root, runner.clean_env())
        self.assertIn("isn't a command", "\n".join(problems))

    def test_a_failing_hook_or_missing_plugin_is_a_problem(self):
        self.plugin({"SessionStart": [{"hooks": [{"type": "command", "command": "exit 4"}]}]})
        _, problems = budget.measure_pstack(self.root, runner.clean_env())
        self.assertIn("pstack's SessionStart hook exited 4", "\n".join(problems))
        shutil.rmtree(os.path.join(self.root, "vendor"))
        _, problems = budget.measure_pstack(self.root, runner.clean_env())
        self.assertIn("is missing", "\n".join(problems))

    def test_baseline_may_shrink_never_grow(self):
        self.plugin()
        parts, _ = budget.measure_pstack(self.root, runner.clean_env())
        self.assertEqual(budget.baseline_problems(self.root, parts, self.baseline()), [])
        self.assertEqual(budget.baseline_problems(self.root, parts, self.baseline(skills=9)), [])
        grew = budget.baseline_problems(self.root, parts, self.baseline(agents=2))
        self.assertEqual(len(grew), 1)
        self.assertIn("pstack's agents grew from 2 to 3 words", grew[0])
        self.assertIn("bin/jetos budget rebaseline", grew[0])

    def test_no_baseline_or_one_for_another_release_fails(self):
        self.plugin()
        parts, _ = budget.measure_pstack(self.root, runner.clean_env())
        self.assertIn("is missing", budget.baseline_problems(self.root, parts, None)[0])
        old = {**self.baseline(), "tag": "v0.9.0"}
        self.assertIn("pinned to v1.0.0 but its word baseline was recorded at v0.9.0",
                      budget.baseline_problems(self.root, parts, old)[0])

    def test_rebaseline_records_a_pinned_release_and_refuses_an_edited_copy(self):
        self.plugin()
        digest, count = pstack.tree_hash(os.path.join(self.root, "vendor", "open-pstack"))
        write(self.root, budget.LOCK, json.dumps({"tag": "v1.0.0", "plugin_version": "1.0.0", "files": count,
                                                  "tree_sha256": digest}))
        record = budget.rebaseline(self.root, runner.clean_env(), today="2026-12-06")
        with open(os.path.join(self.root, budget.BASELINE)) as f:
            self.assertEqual(json.load(f), record)
        self.assertEqual((record["tag"], record["total"], record["recorded"]), ("v1.0.0", 11, "2026-12-06"))
        write(self.root, f"{budget.PSTACK_PLUGIN}/skills/s/SKILL.md", PSTACK_SKILL + "edited\n")
        with self.assertRaises(budget.BudgetError) as e:
            budget.rebaseline(self.root, runner.clean_env())
        self.assertIn("no longer matches", str(e.exception))


class Measure(TempRepo):
    def repo(self, claude_words=10, start_words=10, prompt_words=10):
        write(self.root, budget.CLAUDE_MD, "word " * claude_words)
        write(self.root, "plugin/skills/r/SKILL.md", "---\nname: r\ndescription: runs a script\n---\n")
        self.hook("SessionStart", "s.py", context_hook("SessionStart", f"'w ' * {start_words}"))
        self.hook("UserPromptSubmit", "u.py", context_hook("UserPromptSubmit", f"'w ' * {prompt_words}"))
        fake_pstack(self.root)
        write(self.root, budget.BASELINE, json.dumps(pstack_baseline()))

    def measure(self):
        return budget.measure(self.root, self.manifest, runner.clean_env(), NOW)

    def test_within_budget_passes_and_the_summary_has_every_number(self):
        self.repo()
        b = self.measure()
        self.assertEqual(b.problems, [])
        self.assertEqual((b.claude_md, b.skills, b.session_start, b.jetos, b.per_prompt, b.pstack_total),
                         (10, 4, 10, 24, 10, 11))
        self.assertEqual(budget.summary(b), "JetOS 24 of 2000 words before the first prompt (CLAUDE.md 10, skills 4, "
                                            "SessionStart 10); per prompt 10 of 300; pstack 11 (baseline 11)")

    def test_over_the_session_budget_fails(self):
        self.repo(claude_words=1500, start_words=490)
        b = self.measure()
        self.assertEqual(b.jetos, 1500 + 4 + 490)
        self.assertEqual(b.problems, [])
        self.repo(claude_words=1500, start_words=497)  # one word over
        self.manifest["SessionStart"] = self.manifest["SessionStart"][-1:]
        self.manifest["UserPromptSubmit"] = self.manifest["UserPromptSubmit"][-1:]
        b = self.measure()
        self.assertEqual(b.jetos, 2001)
        self.assertIn("JetOS loads 2001 words before the first prompt, over its 2000", "\n".join(b.problems))

    def test_over_the_prompt_budget_fails(self):
        self.repo(prompt_words=300)
        self.assertEqual(self.measure().problems, [])
        self.manifest["UserPromptSubmit"] = []
        self.repo(prompt_words=301)
        self.manifest["SessionStart"] = self.manifest["SessionStart"][-1:]
        self.assertIn("JetOS can add 301 words to a prompt, over its 300", "\n".join(self.measure().problems))

    def test_a_missing_claude_md_fails(self):
        self.repo()
        os.unlink(os.path.join(self.root, budget.CLAUDE_MD))
        self.assertIn("claude/CLAUDE.md is missing", "\n".join(self.measure().problems))

    def test_report_and_cli(self):
        self.repo()
        out = io.StringIO()
        self.assertEqual(budget.main([], self.root, self.manifest, runner.clean_env(), out=out), 0)
        self.assertIn("JetOS before the first prompt: 24 of 2000 words", out.getvalue())
        self.assertIn("SessionStart hooks/s.py", out.getvalue())
        self.assertEqual(budget.main(["nope"], self.root, self.manifest, runner.clean_env(), out=io.StringIO()), 2)
        out = io.StringIO()
        self.assertEqual(budget.main(["rebaseline"], self.root, self.manifest, runner.clean_env(), out=out), 1)
        self.assertIn("not re-baselined", out.getvalue())


class RealRepo(unittest.TestCase):
    def test_the_real_budget_passes_and_every_hook_is_measured(self):
        b = budget.measure(ROOT, runner.load_manifest(ROOT), runner.clean_env())
        self.assertEqual(b.problems, [])
        manifest = runner.load_manifest(ROOT)
        for event, measured in (("SessionStart", b.session_hooks), ("UserPromptSubmit", b.prompt_hooks)):
            self.assertEqual(sorted(measured), sorted(name for _, name, _ in manifest[event]))
            self.assertTrue(all(n > 0 for n in measured.values()), measured)
        self.assertGreaterEqual(b.session_hooks["memory_core.py"], budget.CORE_CAP)  # the core counts at its cap

    def test_the_check_reports_one_line(self):
        r = runner.check_budget(ROOT)
        self.assertTrue(r.ok, r.details)
        self.assertRegex(r.summary, r"^JetOS \d+ of 2000 words before the first prompt .*; per prompt \d+ of 300; "
                                    r"pstack \d+ \(baseline \d+\)$")


if __name__ == "__main__":
    unittest.main()
