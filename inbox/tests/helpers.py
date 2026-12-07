"""Shared setup for the inbox tests: a throwaway inbox, config and memory folder, a fixed clock, and the CLI.

Captures are written by capture/server.py's own render_note, so a change to the capture format breaks these tests
instead of breaking triage in silence. Every capture is invented; the user's real ~/jetos-inbox is never read. Phone
numbers are 555-01xx placeholders only, the range reserved for fiction.
"""
import datetime as dt
import importlib.util
import io
import json
import os
import secrets
import sys
import tempfile
import unittest
from unittest import mock

INBOX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
REPO = os.path.dirname(os.path.abspath(INBOX))
sys.path.insert(0, INBOX)
sys.path.insert(0, os.path.join(REPO, "hooks"))
import jetos_inbox as ji  # noqa: E402
import phone_guard  # noqa: E402

_spec = importlib.util.spec_from_file_location("capture_server_for_inbox_tests",
                                               os.path.join(REPO, "capture", "server.py"))
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)

# Monday 2027-01-04, 14:05 UTC.
FIXED_NOW = dt.datetime(2027, 1, 4, 14, 5, tzinfo=dt.timezone.utc)
PROTECTED = "5035550123"  # stands in for the protected number, registered like hooks/tests/test_phone_guard.py


class InboxCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.inbox = os.path.join(self.tmp.name, "inbox")
        self.config = os.path.join(self.tmp.name, "config")
        self.memory = os.path.join(self.tmp.name, "memory")
        os.makedirs(self.inbox)
        self.env = mock.patch.dict(os.environ, {"JETOS_INBOX_DIR": self.inbox, "JETOS_CONFIG_DIR": self.config,
                                                "JETOS_MEMORY_DIR": self.memory})
        self.env.start()
        self.clock = mock.patch.object(ji, "now", return_value=FIXED_NOW)
        self.clock.start()
        self.protect(PROTECTED)

    def tearDown(self):
        self.clock.stop()
        self.env.stop()
        self.tmp.cleanup()

    def protect(self, digits):
        """Arm the phone guard for this test's config folder, the way hooks/tests/test_phone_guard.py does."""
        os.makedirs(self.config, exist_ok=True)
        salt = secrets.token_bytes(16)
        with open(os.path.join(self.config, "protected-numbers"), "a", encoding="utf-8") as f:
            f.write(f"# test fixture\n{salt.hex()}:{phone_guard.digest(salt, digits)}\n")

    def capture(self, hours_ago=2.0, suffix="a1b2c3", text="Look into a kite kit for the shop", title=None,
                tags=None, base=None):
        """A capture written exactly as the connector writes it, hours_ago before base (FIXED_NOW unless a test
        runs a real process on the real clock). Returns its receipt."""
        at = (base or FIXED_NOW).replace(microsecond=0) - dt.timedelta(hours=hours_ago)
        receipt = f"cap-{at:%Y%m%d-%H%M%S}-{suffix}"
        args = {"text": text}
        if title is not None:
            args["title"] = title
        if tags is not None:
            args["tags"] = tags
        path = os.path.join(self.inbox, f"{at:%Y}", f"{at:%m}", f"{at:%d}", f"{receipt}.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(server.render_note(receipt, at.strftime("%Y-%m-%dT%H:%M:%SZ"), args))
        return receipt

    def ledger_path(self):
        return os.path.join(self.config, "inbox", "ledger.jsonl")

    def ledger(self):
        if not os.path.exists(self.ledger_path()):
            return []
        with open(self.ledger_path(), encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def write_ledger(self, *rows):
        os.makedirs(os.path.dirname(self.ledger_path()), exist_ok=True)
        with open(self.ledger_path(), "a", encoding="utf-8") as f:
            for row in rows:
                f.write((row if isinstance(row, str) else json.dumps(row)) + "\n")

    def memory_files(self):
        found = []
        for dirpath, _, filenames in os.walk(self.memory):
            found += [os.path.relpath(os.path.join(dirpath, f), self.memory) for f in filenames]
        return sorted(found)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = ji.main(list(argv), out=out, err=err)
        return code, out.getvalue(), err.getvalue()
