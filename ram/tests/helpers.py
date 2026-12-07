"""Shared setup for Ram's tests: a throwaway data folder and state folder, and a way to run an engine's CLI.
Every fixture is invented (example.com senders, made-up events); none of it comes from the user's data."""
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

RAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, RAM)


class RamCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.data)
        # The brief reads Compass too (ISC-37), so point it at an empty folder: the user's real compass.md must never
        # change what these tests see.
        self.compass = os.path.join(self.tmp.name, "compass")
        # The same for phone captures (ISC-27): an inbox folder that doesn't exist yet, and a config folder for the
        # triage ledger, so the user's real ~/jetos-inbox and ledger are never read.
        self.inbox = os.path.join(self.tmp.name, "inbox")
        self.config = os.path.join(self.tmp.name, "config")
        self.env = mock.patch.dict(os.environ, {"JETOS_RAM_DIR": self.data, "JETOS_STATE_DIR": self.state,
                                                "JETOS_COMPASS_DIR": self.compass, "JETOS_INBOX_DIR": self.inbox,
                                                "JETOS_CONFIG_DIR": self.config})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write(self, name, text):
        path = os.path.join(self.tmp.name, name) if not name.startswith(("data/", "state/")) else \
            os.path.join(self.tmp.name, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text if isinstance(text, str) else json.dumps(text))
        return path

    def read(self, *parts):
        with open(os.path.join(self.tmp.name, *parts), encoding="utf-8") as f:
            return f.read()

    def cli(self, main, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = main(list(argv), out=out, err=err)
        return code, out.getvalue(), err.getvalue()
