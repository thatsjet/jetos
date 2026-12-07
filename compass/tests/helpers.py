"""Shared setup for Compass's tests: a throwaway compass folder, a fixed clock, and the CLI. Every fixture is
invented, including the TELOS file; none of it comes from the user's data."""
import datetime as dt
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

COMPASS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, COMPASS)
import jetos_compass as jc  # noqa: E402

# Wednesday 2027-03-10, 08:15 in a fixed UTC-7 offset, so every row's ts is the same on every machine.
FIXED_NOW = dt.datetime(2027, 3, 10, 8, 15, tzinfo=dt.timezone(dt.timedelta(hours=-7)))

VALID = """---
format: jetos-compass-1
---
# Compass

## Mission

Build a quiet workshop that outlasts me.
Teach two apprentices a year.

## Beliefs

- Slow is smooth and smooth is fast.
- Measure twice. · pending

## Goals

- **G1** · active · every 14d · Ship the kite kit by June — measurable: 40 kits sold
- **G2** · paused · every 7d · Learn the cello
- **O1** · active · every 30d · Keep the shop floor clear · pending
## Areas
- **Health** · every 30d · Running three days a week.
- **Craft** · every 10d
- **Home Life** · every 30d · pending
"""


class CompassCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "compass")
        self.env = mock.patch.dict(os.environ, {"JETOS_COMPASS_DIR": self.dir})
        self.env.start()
        self.clock = mock.patch.object(jc, "now", return_value=FIXED_NOW)
        self.clock.start()

    def tearDown(self):
        self.clock.stop()
        self.env.stop()
        self.tmp.cleanup()

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return f.read()

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = jc.main(list(argv), out=out, err=err)
        return code, out.getvalue(), err.getvalue()
