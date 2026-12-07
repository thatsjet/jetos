"""`bin/jetos ram`: Ram's engines, the user's chief of staff (ISA ISC-32, D5). Python standard library only.

    bin/jetos ram ledger ...    the commitments ledger and its prep radar (ram/ledger.py)
    bin/jetos ram triage ...    the drafts-only mail pre-sort against the doctrine (ram/triage.py)
    bin/jetos ram brief ...     the daily brief from calendar and mail JSON (ram/brief.py)

The engines never touch the network. The sit-down (plugin/skills/ram/SKILL.md) pulls calendar and mail through the
Claude connectors into JSON files, runs these, and talks the result through with the user.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brief  # noqa: E402
import ledger  # noqa: E402
import triage  # noqa: E402

ENGINES = {"ledger": ledger.main, "triage": triage.main, "brief": brief.main}


def main(argv) -> int:
    if not argv or argv[0] not in ENGINES:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    return ENGINES[argv[0]](argv[1:])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
