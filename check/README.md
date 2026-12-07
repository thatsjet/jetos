# jetos check

One command for every check JetOS can run without a network. Python standard library only.

    bin/jetos check              # everything; exit 0 means all passed
    bin/jetos check isa tests    # some of it

| Check | Fails when | ISA |
|---|---|---|
| `isa` | `ISA.md` breaks its own rules: a criterion with no check, a reused or missing ID, a checked criterion with no dated evidence, a cited decision that doesn't exist. Compared with the last pushed ISA, so an ID can't vanish or come back. | ISC-6 |
| `hooks` | A hook has no test file, doesn't run through `jetos_hook.run()`, or lets a call through when its input is bad. | ISC-3, ISC-4 |
| `skills` | A JetOS skill has no name or description, or neither runs a `bin/jetos` script nor carries an eval. | ISC-5 |
| `budget` | JetOS puts more than 2,000 words in front of Claude before the first prompt (`claude/CLAUDE.md`, its skill descriptions, its SessionStart hooks run on fixtures with the memory core at its 300-word cap), or a UserPromptSubmit hook can add more than 300 to a prompt, or pstack's words grow past `vendor/open-pstack.budget.json`. A hook that adds nothing on any fixture fails too, since it isn't being measured. `bin/jetos budget` breaks it down; `bin/jetos budget rebaseline` records pstack's words after a reviewed upgrade. | ISC-1 |
| `rules` | A rule line in `claude/CLAUDE.md` doesn't end with `(enforced: PATH or bin/jetos check NAME)` or `(judgment)`, a tagged path doesn't exist, or there are more than 5 judgment rules. The user's memory core is linted too, but only reported. | ISC-2 |
| `tests` | Any suite fails or runs no tests, or a test file sits where no suite runs it. Suites are listed in `SUITES` in `runner.py`. | ISC-3 |
| `secrets` | gitleaks finds a secret in any commit, or in the working tree as git would commit it. Needs `brew install gitleaks`. | ISC-9 |
| `pushgate` | This clone doesn't run the checks before a push. | ISC-8 |

## Before every push

`githooks/pre-push` runs `bin/jetos check` and refuses the push on any failure. It only pushes the checked-out commit with a clean working tree, so what was checked is what goes up. Turn it on once per clone:

    git config core.hooksPath githooks

The checker's own tests: `python3 -m unittest discover -s check/tests`.
