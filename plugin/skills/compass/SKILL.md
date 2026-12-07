---
name: compass
description: "Compass, the user's record of their general state of life: goals, life areas, mission, beliefs and check-ins. Runs check-ins, updates and the trim of the TELOS seed. USE WHEN compass, check in on a goal, update an area, trim the compass."
---

# Compass

The user's file is `~/.config/jetos/compass/compass.md`. `bin/jetos compass show` prints it all. A broken line comes back with its fix: fix that line, never guess.

## Check-in, inside Ram's sit-down

The brief carries at most one Compass item, the most overdue.

1. Read the user the item and its last check-in. Ask one question: how is it going?
2. Record it: `bin/jetos compass checkin ITEM STATUS "NOTE"`, STATUS on-track, at-risk, off-track or done, the note in his words.
3. Move on. One item a day, never the rest.

## Updating a goal or area

When the user says where something stands, edit that one line of `compass.md` (an area's state, a goal's status or text), confirm with `bin/jetos compass show`, then check it in. A finished goal gets status `done`.

## Trim interview

The seed marks every item ` · pending`. Run `bin/jetos compass trim --pending`, then one item at a time:

- Show its text with quick picks: **Keep**, **Drop**, **Reword**.
- Keep: `bin/jetos compass trim ITEM keep`. Drop: `bin/jetos compass trim ITEM drop`. Reword: edit the line, then keep it.
- Re-run `trim --pending` before the next item. Stop when the user wants.

Shorthand like `E4 M3 W` is logged by a hook; just acknowledge it.
