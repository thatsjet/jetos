# JetOS hooks

Claude Code hooks for JetOS. Python standard library only. Not registered anywhere yet: they replace LifeOS's hooks at cutover (ISA ISC-15 to ISC-20), and until then LifeOS's own hooks keep running.

## Contract

- A hook is a pure `check(event) -> Decision | None` plus `raise SystemExit(run(check, "<Event>"))` under `__main__`. `jetos_hook.py` holds the plumbing.
- **Fails closed:** if a PreToolUse or UserPromptSubmit hook crashes or gets bad input, the call is blocked. PostToolUse and SessionStart hooks report the failure to Claude instead, and Stop hooks show it to the user without blocking. Hooks that only add context (`format_reminder.py`, `isa_reminder.py`, `memory_recall.py`) catch their own errors and add nothing, so they never block a prompt.
- Every decision is logged to `~/.local/state/jetos/hooks.jsonl` (`$JETOS_STATE_DIR` overrides). Per-machine config lives in `~/.config/jetos/` (`$JETOS_CONFIG_DIR`).
- Every hook has tests in `tests/` with at least one real past case it blocks and one clean case it allows, plus a test that runs the script as Claude Code does (JSON on stdin). Run them from the repo root: `python3 -m unittest discover -s hooks/tests`

## Hooks

| Hook | Event / matcher | What it stops |
|---|---|---|
| `phone_guard.py` | PreToolUse `*` | Any tool call that would write the founder's phone number. Set up once per machine: `python3 hooks/phone_guard.py --add`, check with `--status`. |
| `security_pipeline.py` | PreToolUse Bash, Write, Edit, MultiEdit, Read | Dangerous commands, protected paths, secrets leaving the machine, and inline python, perl, ruby or php code wherever it would run (behind `docker run` or `uv run`, in `find -exec`, in a shell script a heredoc writes). Asks before Write or Edit puts that code in a shell script. |
| `release_gate.py` | PreToolUse Bash, `mcp__.*` | Production releases (tag and main pushes, release creation, workflow dispatches, ceremony scripts) and admin MCP calls without the user's go-ahead. Protects only what `~/.config/jetos/release-gate.json` names; with no file it allows everything, with a broken one it blocks everything. See below. |
| `stale_pr_push_guard.py` | PreToolUse Bash | Pushing to a branch whose PR is already merged or closed. |
| `vuln_pattern.py` | PreToolUse Edit, Write, MultiEdit | Writing known-vulnerable code patterns. |
| `prompt_guard.py` | UserPromptSubmit | Prompt injection and exfiltration attempts in prompts. |
| `content_scanner.py` | PostToolUse `*`, WebFetch, WebSearch | Prompt injection in fetched content. |
| `post_tool_sast.py` | PostToolUse Edit, Write, MultiEdit | Security findings in code just written. |
| `verification_gate.py` | Stop | A reply that claims the tests pass or the code works ("all tests pass", "14 passed", "fixed and tested") when this turn edited code and no test command passed after the last edit. The only Stop hook that blocks: the reason names the claim and says to run the tests and report, or restate it honestly. Reads the transcript's tool calls, never the reply's prose, for evidence. Passes questions, negations, intent, conditionals, others' results and honest downgrades; passes when a sub-agent ran this turn; blocks a claim once a turn; fails open (ISC-34). |

| Hook | Event | What it adds |
|---|---|---|
| `reply_format.py` | Stop | Measures the finished reply against the reply format and records what it broke. Never blocks (ISC-31). |
| `format_reminder.py` | UserPromptSubmit | One line, about 40 words, naming what the last reply broke. Nothing when it was clean. |
| `isa_sync.py` | Stop | Records the code files this turn edited (Edit, Write, MultiEdit, NotebookEdit) whose governing ISA, the nearest `ISA.md` up to the repo root, the turn didn't edit. Never blocks (ISC-34). |
| `isa_reminder.py` | UserPromptSubmit | One line, under 40 words, naming that ISA and the files. Nothing when the last turn owed no ISA. |
| `memory_core.py` | SessionStart (startup, resume, compact) | The user's memory core, `~/.config/jetos/memory/core.md`, at most 300 words (ISC-29). |
| `ram_greeting.py` | SessionStart (startup) | On the first session of the day, outside quiet hours, one line inviting Ram's brief ("hey Ram, let's start the day"). Silent for the rest of the day (ISC-32). |
| `compass_log.py` | UserPromptSubmit | When the whole prompt is Compass shorthand (`E4 M3 W`), logs it to `state.jsonl` and tells Claude to acknowledge it in one line. Every other prompt gets nothing (ISC-38). |
| `memory_recall.py` | UserPromptSubmit | Up to 3 memory-note pointers, only on a strong match: keywords, plus meaning from LM Studio's local embedding model when it answers within about a second. Most prompts get nothing. Tuned by `bin/jetos memory eval`. |

## release_gate.py config

`~/.config/jetos/release-gate.json` (`$JETOS_CONFIG_DIR` overrides the folder). Paths are absolute or start with `~/`.

```json
{"projects": [{"name": "acme",
                "scope_dirs": ["~/projects/acme"],
                "approvals_dir": "~/projects/acme/.prod-approvals",
                "ceremony_scripts": ["beta_release.sh", "prod_release.sh"],
                "markers": ["acme-app"],
                "remote_markers": ["acme-app", "acme-infra"]}],
 "admin_mcp_prefixes": ["mcp__cloud-admin__"]}
```

- `name`, `scope_dirs` and `approvals_dir` are required. A command run from inside a scope dir is gated; so is any command that names the last folder of a scope dir (pick distinctive folder names) or a `markers` entry.
- The user approves a gated action by creating `<approvals_dir>/<tag-or-action>`; the block message prints the exact name. Valid 30 minutes, single use.
- `ceremony_scripts`: script names the agent may not run. `remote_markers`: text in a git remote URL that marks a repo as the project's (used to refuse the "other repo in a project folder" waiver); defaults to the folder names and `markers`.
- `admin_mcp_prefixes`: MCP servers (`mcp__<server>__`) whose every tool except recognised read-only ones is gated, from any cwd. Needs at least one project; its `approvals_dir` (the first project's) holds the go-ahead.
- No file: nothing is protected. A file that is unreadable, not valid JSON, the wrong shape, or has an unknown key (a typo would protect nothing): every Bash and MCP call is blocked until it is fixed.
