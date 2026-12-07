<h1 align="center"><img src="assets/jetos-banner.svg" alt="JetOS" width="100%"></h1>

A Claude Code harness built deterministic first: hooks, lints and tests over prose. Its spec is `ISA.md`.

## Read it, don't install it

This is my harness, built for how I work. It's public so you can see how it's put together, but you shouldn't
install it. A harness runs on every tool call with your permissions, and its defaults would become your chores.
Take whatever ideas fit your hand, then build your own. The reasoning is in my post
[Build Your Own Lightsaber](https://www.thatsjet.com/blog/build-your-own-lightsaber/).

Everything here is under the BSD Zero Clause License (`LICENSE`): use anything, no attribution needed. The
vendored copy of open-pstack in `vendor/open-pstack` keeps its own licenses.

## What it gives Claude Code

- **Safety hooks:** a phone-number guard, a security pipeline for shell and file tools, a production release gate,
  a stale pull-request push guard, prompt and content scanners, and secure-coding checks on every edit.
- **Memory:** a small always-loaded core plus notes recalled only on a strong match (`bin/jetos memory`).
- **Ram:** a chief of staff for the daily brief and mail triage. It writes drafts and never sends.
- **Compass:** goals, life areas and check-ins. **Inbox:** captures from the phone, each triaged within a day.
- **The work loop:** [open-pstack](https://github.com/ericlitman/open-pstack), vendored and pinned.
- **A slim statusline and spoken replies,** each laid out from a config file the user owns.

## Install

```bash
git clone <this repo> ~/projects/jetos
~/projects/jetos/bin/jetos migrate --role laptop    # if LifeOS is installed: shows the plan; add --apply
~/projects/jetos/bin/jetos install --role laptop    # otherwise; roles: laptop, server, work
~/projects/jetos/bin/jetos doctor                   # read-only health check
```

A `work` machine never pushes to this repo, and personal data is never linked onto it.

## Your data stays yours

The repo holds code, generic defaults and tests, never personal data (`bin/jetos check personal`). Everything
personal lives in `~/.config/jetos/`, which you can keep in a private repo of your own:

| Path | What |
|---|---|
| `memory/` | `core.md` (loaded every session), `notes/`, and `evals/recall.jsonl` |
| `compass/`, `inbox/` | goals and check-ins, and the capture triage ledger |
| `automode.json`, `permissions/rules.json` | your trusted repos and folders, and your own permission rules |
| `release-gate.json`, `voice.toml`, `statusline.toml` | what the release gate protects, pronunciations, the statusline layout |
| `doctor.toml`, `protected-numbers` | this machine's role, and the phone guard's salted hashes. Keep both machine-local. |

## Checks

`bin/jetos check` runs every offline check, and the push gate runs it before every push.
