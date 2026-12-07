---
name: isa
description: "Ideal State Articulation: write, refine and check a project's ISA.md, in any repo. Describes the world after the work succeeds, in terms that can fail. USE WHEN ISA, ideal state, what does done look like, start a project, refine the ISA, check the ISA."
---

# Ideal State Articulation

An ISA describes the world after the work succeeds, in terms specific enough to fail. A goal that can't fail can't finish. JetOS's command lives in the JetOS repo, three folders up from this skill's base directory: run it there as `bin/jetos isa ...`, with the target repo's path.

## Starting one

1. Ask the user to say it out loud, in four beats, before anything is typed:
   - **Friction:** what is broken, specifically.
   - **Felt end-state:** what right feels like, and what would delight them.
   - **Verifiable done:** one to three sentences a stranger could judge later.
   - **Must not become:** the failure mode it refuses.
2. `bin/jetos isa new REPO --title "..."` writes the starter. Fill it from their words, keeping their phrasing.

## Writing criteria

- Each is a claim about the world once it works, and names its **Check**: how a stranger would test it.
- Make it hard to vary. If any word could change without changing what's pursued, it's a wish: rewrite it.
- The stranger test: could someone reading only this judge, a year from now, yes or no?
- IDs never change and are never reused; a dropped one goes on `Retired IDs:`.
- Check a criterion off only with `*(verified YYYY-MM-DD: what proved it)*`.

## Refining

An ISA tightens as the work teaches. When reality pushes back, change the sentence and add a changelog line. When code changes what's true, update the ISA in the same change.

## Checking

`bin/jetos isa check REPO` after every edit. It fails on a missing ideal state, nothing under `## Must not become`, leftover template text, a criterion with no check, an unproven checkmark, or a vanished ID. Fix what it names; don't argue with it.
