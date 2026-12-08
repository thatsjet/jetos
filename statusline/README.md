# JetOS statusline

The "Card" design the user picked on 2026-12-06 (ISA ISC-23, D10). `jetos_statusline.py` renders it, and `option-card.sh` is the designer's original. The other `option-*.sh` files are the designs that weren't picked, and `preview.sh` shows them all.

    bin/jetos statusline            render (Claude Code pipes its statusline JSON in)
    bin/jetos statusline refresh    fetch location and weather now (normally runs in the background every 30 minutes)

Model, effort, context and weekly usage come from Claude Code itself. Location is looked up from your IP address (ipinfo.io), and weather comes from Open-Meteo. Both are cached in `~/.cache/jetos/weather.json`, so a render never waits on the network.

## Settings: `~/.config/jetos/statusline.toml`

Every key is optional; leave one out to keep the default.

```toml
width = "auto"        # auto fills the terminal (its width less 4 columns); a number fixes the width
appearance = "auto"   # auto (follows macOS light/dark), light or dark
weather = true        # the weather in the top edge
tomorrow = true       # tomorrow's forecast on the right of the top edge
context = true        # the CONTEXT gauge
week = true           # the WEEK gauge
git = true            # branch, unpushed commits, uncommitted marker
model = true
effort = true
units = "fahrenheit"  # or "celsius"
warn_at = 50          # amber from here
alarm_at = 80         # red from here, and the frame turns red
pace_warn = 10        # WEEK this many points ahead of an even burn: "out by <day>" in amber
pace_alarm = 25       # ...and in red
pace_min_used = 20    # pace is judged only after this much of the week is used

[colors.dark]         # override any role, in either mode
calm = "#a6e3a1"
```

Roles: `frame text second quiet track calm warn alarm branch ahead dirty effort`.

## Trying it

`~/projects/jetos/.claude/settings.local.json` (not in git) turns it on for Claude Code sessions started in `~/projects/jetos`. LifeOS's statusline stays everywhere else until cutover. Delete that file to turn it off.
