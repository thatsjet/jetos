"""Tests for the carried permission rules (ISA ISC-33, D13): the repo's generic rules, a user's own migration record
checked against them, and the installer's permissions component. Synthetic rule sets in throwaway folders, plus
tests that the committed files pass."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import permissions as perms  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
DRAFT_ASKS = list(perms.REQUIRED_ASK)
OWN_SEND = "mcp__acme-gmail__send_message"   # a user's own Gmail connector, as their rules.json would name it


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


class Lint(unittest.TestCase):
    """problems(root): the repo's generic jetos.json and drops.json."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.jetos = {"defaultMode": "auto", "allow": ["Bash(ls:*)"], "deny": ["Bash(rm -rf /)"],
                      "ask": DRAFT_ASKS + ["Read(~/.claude/.env)"], "autoMode": {"allow": ["$defaults"]}}
        self.drops = [{"bucket": "allow", "rule": "Agent(Old)", "reason": "a LifeOS persona agent"}]

    def tearDown(self):
        self.tmp.cleanup()

    def run_lint(self):
        write_json(os.path.join(perms.folder(self.root), "jetos.json"), self.jetos)
        write_json(os.path.join(perms.folder(self.root), "drops.json"), self.drops)
        return " ".join(perms.problems(self.root))

    def test_a_consistent_set_passes(self):
        self.assertEqual(self.run_lint(), "")

    def test_a_drop_needs_a_reason(self):
        self.drops[0]["reason"] = "  "
        self.assertIn("has no reason", self.run_lint())

    def test_a_dropped_rule_still_carried_fails(self):
        self.jetos["allow"].append("Agent(Old)")
        self.assertIn("dropped but still in jetos.json", self.run_lint())

    def test_a_duplicate_drop_fails(self):
        self.drops.append(dict(self.drops[0]))
        self.assertIn("both drop", self.run_lint())

    def test_a_drop_needs_a_bucket(self):
        self.drops[0]["bucket"] = "sometimes"
        self.assertIn("needs a bucket", self.run_lint())

    def test_the_drafts_only_asks_cannot_go_missing(self):
        self.jetos["ask"].remove("mcp__claude_ai_Gmail__forward")
        self.assertIn("mcp__claude_ai_Gmail__forward must be ask or deny", self.run_lint())

    def test_no_gmail_connector_may_send_on_allow(self):
        self.jetos["allow"].append(OWN_SEND)
        self.assertIn("sends mail", self.run_lint())

    def test_an_autoMode_naming_a_repo_owner_fails(self):
        self.jetos["autoMode"] = {"environment": ["Source control: github.com/someone"]}
        self.assertIn("names a GitHub owner", self.run_lint())

    def test_a_missing_autoMode_fails(self):
        del self.jetos["autoMode"]
        self.assertIn("no autoMode", self.run_lint())

    def test_unreadable_files_name_the_fix(self):
        self.assertIn("Restore it from git", " ".join(perms.problems(self.root)))


class MailRule(unittest.TestCase):
    def test_which_rules_send_mail(self):
        for rule in ("mcp__claude_ai_Gmail__send_message", OWN_SEND, "mcp__gmail__reply", "mcp__x_GMAIL_y__trash_thread"):
            self.assertTrue(perms.is_mail_send(rule), rule)
        for rule in ("mcp__claude_ai_Gmail__create_draft", "mcp__plugin_slack_slack__send_message", "Bash(ls:*)", None):
            self.assertFalse(perms.is_mail_send(rule), rule)


class OwnerLint(Lint):
    """owner_problems(root, config): a user's LifeOS export and decisions against the repo's rules."""

    def setUp(self):
        super().setUp()
        self.config = os.path.join(self.root, "cfg")
        self.export = {"allow": ["Bash(ls:*)", "Agent(Old)"], "deny": ["Bash(rm -rf /)"],
                       "ask": DRAFT_ASKS + ["Read(~/.claude/.env)", OWN_SEND], "autoMode": {"allow": ["$defaults"]}}
        self.decisions = (
            [{"bucket": "allow", "rule": "Bash(ls:*)", "decision": "keep", "reason": "harmless"},
             {"bucket": "allow", "rule": "Agent(Old)", "decision": "drop", "reason": "agent removed"},
             {"bucket": "deny", "rule": "Bash(rm -rf /)", "decision": "keep", "reason": "never"},
             {"bucket": "ask", "rule": "Read(~/.claude/.env)", "decision": "keep", "reason": "secrets"},
             {"bucket": "ask", "rule": OWN_SEND, "decision": "personal", "reason": "their own connector"},
             {"bucket": "autoMode", "rule": "prose", "decision": "rewrite", "reason": "template text"}]
            + [{"bucket": "ask", "rule": t, "decision": "keep", "reason": "drafts-only"} for t in DRAFT_ASKS])
        self.mine = {"ask": [OWN_SEND]}

    def run_owner(self):
        self.run_lint()
        base = perms.user_folder(self.config)
        write_json(os.path.join(base, "lifeos-export.json"), self.export)
        write_json(os.path.join(base, "decisions.json"), self.decisions)
        write_json(os.path.join(base, "rules.json"), self.mine)
        return " ".join(perms.owner_problems(self.root, self.config))

    def test_a_consistent_record_passes(self):
        self.assertEqual(self.run_owner(), "")

    def test_no_record_means_nothing_to_check(self):
        self.run_lint()
        self.assertEqual(perms.owner_problems(self.root, self.config), [])

    def test_an_exported_rule_without_a_decision_fails(self):
        self.export["allow"].append("Bash(cat:*)")
        self.assertIn("has no decision", self.run_owner())

    def test_a_kept_rule_missing_from_jetos_fails(self):
        self.jetos["allow"] = []
        self.assertIn("decided keep but missing", self.run_owner())

    def test_a_personal_rule_missing_from_their_rules_fails(self):
        self.mine = {}
        self.assertIn("decided personal but missing", self.run_owner())

    def test_a_dropped_rule_must_be_in_drops_and_not_carried(self):
        self.drops = []
        self.assertIn("decided drop", self.run_owner())
        self.drops = [{"bucket": "allow", "rule": "Agent(Old)", "reason": "persona"}]
        self.mine = {"ask": [OWN_SEND], "allow": ["Agent(Old)"]}
        self.assertIn("decided drop", self.run_owner())

    def test_a_decision_needs_a_reason(self):
        self.decisions[0]["reason"] = "  "
        self.assertIn("has no reason", self.run_owner())

    def test_an_autoMode_rewrite_needs_a_reason(self):
        self.decisions[5]["reason"] = ""
        self.assertIn("(autoMode) has no reason", self.run_owner())

    def test_a_duplicate_decision_fails(self):
        self.decisions.append(dict(self.decisions[0]))
        self.assertIn("both decide", self.run_owner())

    def test_an_unknown_decision_word_fails(self):
        self.decisions[0]["decision"] = "maybe"
        self.assertIn("use keep, drop, new, personal", self.run_owner())

    def test_a_new_rule_needs_a_new_decision(self):
        self.jetos["allow"].append("Bash(uv:*)")
        self.assertIn("wasn't in LifeOS's rules", self.run_owner())
        self.decisions.append({"bucket": "allow", "rule": "Bash(uv:*)", "decision": "new", "reason": "uv runs Python"})
        self.assertEqual(self.run_owner(), "")

    def test_a_rule_lifeos_never_had_cannot_be_marked_keep(self):
        self.jetos["allow"].append("Bash(uv:*)")
        self.decisions.append({"bucket": "allow", "rule": "Bash(uv:*)", "decision": "keep", "reason": "looks kept"})
        self.assertIn("wasn't in LifeOS's rules", self.run_owner())

    def test_their_rules_cannot_allow_sending(self):
        self.mine = {"ask": [OWN_SEND], "allow": ["mcp__acme-gmail__forward"]}
        self.assertIn("sends mail", self.run_owner())

    def test_a_broken_rules_file_is_reported(self):
        self.mine = {"ask": "not a list"}
        self.assertIn("can't read the permissions record", self.run_owner())


class Installer(unittest.TestCase):
    """The installer's "permissions" component, run on the real install/permissions files."""

    @classmethod
    def setUpClass(cls):
        import jetos_install as ji  # install/, already on sys.path
        cls.ji = ji
        cls.jetos = perms.load(REPO, "jetos.json")
        cls.dropped = [d["rule"] for d in perms.load(REPO, "drops.json")]

    def setUp(self):
        self.config = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.config, ignore_errors=True)

    def install(self, settings, config=None):
        return self.ji.with_jetos(settings, REPO, ["permissions"], config)

    def write_mine(self, data, name="permissions/rules.json"):
        write_json(os.path.join(self.config, name), data)

    def test_a_fresh_machine_gets_exactly_the_carried_rules(self):
        out = self.install({})
        for bucket in perms.BUCKETS:
            self.assertEqual(out["permissions"][bucket], self.jetos[bucket])
        self.assertEqual(out["permissions"]["defaultMode"], self.jetos["defaultMode"])
        self.assertEqual(out["autoMode"]["hard_deny"], self.jetos["autoMode"]["hard_deny"])
        text = json.dumps(out["autoMode"])
        self.assertNotIn("{jetos_repo}", text)
        self.assertIn(self.ji.tilde_form(REPO), text)

    def test_the_users_own_rules_come_after_jetos_rules(self):
        self.write_mine({"ask": [OWN_SEND], "allow": ["Bash(mytool:*)"]})
        out = self.install({}, self.config)
        self.assertEqual(out["permissions"]["ask"][-1], OWN_SEND)
        self.assertEqual(out["permissions"]["allow"][-1], "Bash(mytool:*)")
        self.assertEqual(self.install(out, self.config), out)

    def test_their_own_mail_sending_is_never_allowed(self):
        self.write_mine({"allow": [OWN_SEND]})
        out = self.install({"permissions": {"allow": ["mcp__other-gmail__reply"]}}, self.config)
        self.assertFalse(any(perms.is_mail_send(r) for r in out["permissions"]["allow"]))

    def test_a_broken_rules_file_raises_rather_than_dropping_rules(self):
        self.write_mine({"ask": "not a list"})
        with self.assertRaises(ValueError):
            self.install({}, self.config)

    def test_the_users_own_automode_lines_come_after_the_generic_ones(self):
        self.write_mine({"environment": ["Source control: github.com/example-owner"],
                         "allow": ["Editing files under ~/code/ is routine."]}, "automode.json")
        out = self.install({}, self.config)
        self.assertEqual(out["autoMode"]["environment"][-1], "Source control: github.com/example-owner")
        self.assertEqual(out["autoMode"]["environment"][0], "$defaults")
        self.assertEqual(out["autoMode"]["allow"][-1], "Editing files under ~/code/ is routine.")
        self.assertEqual(self.install(out, self.config), out)
        with open(os.path.join(self.config, "automode.json"), "w") as f:
            f.write("{not json")
        self.assertEqual(self.install({}, self.config)["autoMode"], self.install({})["autoMode"])

    def test_dropped_lifeos_rules_go_and_their_own_rules_stay(self):
        lifeos = {"permissions": {"allow": [self.dropped[0], "Bash(mytool:*)"], "ask": [], "deny": []},
                  "autoMode": {"environment": ["Source control: github.com/template-author"]}, "model": "opus"}
        out = self.install(lifeos)
        self.assertNotIn(self.dropped[0], out["permissions"]["allow"])
        self.assertEqual(out["permissions"]["allow"][0], "Bash(mytool:*)")
        self.assertNotIn("template-author", json.dumps(out["autoMode"]))
        self.assertEqual(out["model"], "opus")

    def test_mail_sending_never_stays_in_allow(self):
        out = self.install({"permissions": {"allow": ["mcp__claude_ai_Gmail__send_message"]}})
        self.assertNotIn("mcp__claude_ai_Gmail__send_message", out["permissions"]["allow"])
        self.assertIn("mcp__claude_ai_Gmail__send_message", out["permissions"]["ask"])

    def test_a_second_run_changes_nothing(self):
        once = self.install({"permissions": {"allow": ["Bash(mytool:*)", self.dropped[0]]}})
        self.assertEqual(self.install(once), once)

    def test_uninstall_leaves_permission_rules_alone(self):
        once = self.install({})
        self.assertEqual(self.ji.strip_jetos(once, REPO)["permissions"], once["permissions"])

    def test_the_dry_run_line_counts_the_change(self):
        lifeos = {"permissions": {"allow": [self.dropped[0]]}}
        note = self.ji.permission_changes(lifeos, self.install(lifeos))
        self.assertIn(f"+{sum(len(self.jetos[b]) for b in perms.BUCKETS)} rules", note)
        self.assertIn("-1 rules", note)
        self.assertIn("autoMode replaced", note)
        self.assertEqual(self.ji.permission_changes(lifeos, lifeos), "")

    def test_permissions_are_user_scope_only(self):
        out = io.StringIO()
        code = self.ji.plan_and_apply(["install", "--project", REPO, "--only", "permissions", "--dry-run"],
                                      tempfile.gettempdir(), REPO, out=out)
        self.assertEqual(code, 2)
        self.assertIn("user scope only", out.getvalue())


class RealFiles(unittest.TestCase):
    def test_the_committed_rules_pass(self):
        self.assertEqual(perms.problems(REPO), [])

    def test_the_committed_rules_keep_the_owners_picks(self):
        jetos = perms.load(REPO, "jetos.json")
        self.assertEqual(len(jetos["deny"]), 86)  # decided 2026-12-06: keep all 86
        self.assertIn("Read(~/.claude/.env)", jetos["ask"])  # .env reads ask first
        self.assertIn("mcp__plugin_slack_slack__slack_send_message", jetos["ask"])  # Slack sends ask first
        self.assertFalse(any("LIFEOS" in r or "settings.system" in r for b in ("allow", "ask") for r in jetos[b]))
        self.assertEqual(len(perms.load(REPO, "drops.json")), 23)

    def test_the_repos_automode_trusts_no_one_in_particular(self):
        # D13: repo owners and project folders are the user's own, in ~/.config/jetos/automode.json.
        self.assertNotRegex(json.dumps(perms.load(REPO, "jetos.json")["autoMode"]), r"github\.com/[A-Za-z0-9]")

    def test_only_generic_mcp_servers_are_named(self):
        # A user's own connector rules go in their permissions/rules.json (D13).
        jetos = perms.load(REPO, "jetos.json")
        servers = {r.split("__")[1] for b in perms.BUCKETS for r in jetos[b] if r.startswith("mcp__")}
        self.assertTrue(all(s.startswith(("claude_ai_", "plugin_")) or s == "codegraph" for s in servers), servers)


if __name__ == "__main__":
    unittest.main()
