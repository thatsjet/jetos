"""Tests for the pinned open-pstack copy (ISA ISC-26): safe extraction, the lock, and the vendored files."""
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import pstack  # noqa: E402

REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
MARKET = {"name": "open-pstack", "plugins": [{"name": "pstack", "source": "./plugins/pstack", "version": "9.9.9"}]}


def tarball(files=None, links=None, top="open-pstack-9cb9c4a"):
    """A GitHub-style tar.gz: one top folder, then the repo's files."""
    files = files if files is not None else {
        ".claude-plugin/marketplace.json": json.dumps(MARKET),
        "plugins/pstack/skills/tdd/SKILL.md": "---\nname: tdd\n---\n",
        "plugins/pstack/hooks/session-start": "#!/usr/bin/env bash\necho hi\n",
        "LICENSE": "MIT\n",
        ".github/workflows/ci.yml": "on: push\n",
        "scripts/release.sh": "echo release\n",
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"{top}/{rel}")
            info.size = len(data)
            info.mode = 0o755 if rel.endswith("session-start") else 0o644
            tar.addfile(info, io.BytesIO(data))
        for rel, target in (links or {}).items():
            info = tarfile.TarInfo(f"{top}/{rel}")
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buf.getvalue()


class Vendor(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def files(self):
        out = []
        for dirpath, _, names in os.walk(pstack.vendor_dir(self.root)):
            out += [os.path.relpath(os.path.join(dirpath, n), pstack.vendor_dir(self.root)) for n in names]
        return sorted(out)

    def test_only_the_plugin_marketplace_and_licenses_are_kept(self):
        lock = pstack.vendor("v9.9.9", tarball(), self.root)
        self.assertEqual(self.files(), [".claude-plugin/marketplace.json", "LICENSE",
                                        "plugins/pstack/hooks/session-start", "plugins/pstack/skills/tdd/SKILL.md"])
        self.assertEqual((lock["tag"], lock["plugin_version"], lock["marketplace"], lock["files"]),
                         ("v9.9.9", "9.9.9", "open-pstack", 4))
        self.assertTrue(os.access(os.path.join(pstack.vendor_dir(self.root), "plugins/pstack/hooks/session-start"),
                                  os.X_OK))

    def test_status_matches_then_catches_a_local_edit(self):
        pstack.vendor("v9.9.9", tarball(), self.root)
        self.assertTrue(pstack.status(self.root)[0])
        with open(os.path.join(pstack.vendor_dir(self.root), "plugins/pstack/skills/tdd/SKILL.md"), "a") as f:
            f.write("sneaky edit\n")
        ok, line = pstack.status(self.root)
        self.assertFalse(ok)
        self.assertIn("no longer matches v9.9.9", line)

    def test_status_without_a_lock_or_copy(self):
        self.assertIn("no vendor/open-pstack.lock.json", pstack.status(self.root)[1])
        pstack.vendor("v9.9.9", tarball(), self.root)
        shutil.rmtree(pstack.vendor_dir(self.root))
        self.assertIn("vendor/open-pstack is missing", pstack.status(self.root)[1])

    def test_a_link_inside_the_plugin_is_refused_and_nothing_changes(self):
        pstack.vendor("v9.9.9", tarball(), self.root)
        before = pstack.status(self.root)
        with self.assertRaises(ValueError):
            pstack.vendor("v9.9.10", tarball(links={"plugins/pstack/skills/evil": "/etc"}), self.root)
        self.assertEqual(pstack.status(self.root), before)

    def test_a_link_outside_the_kept_paths_is_skipped(self):
        pstack.vendor("v9.9.9", tarball(links={".agents/skills/verify": "../.claude/skills/verify"}), self.root)
        self.assertNotIn(".agents/skills/verify", self.files())

    def test_a_path_escaping_the_folder_is_refused(self):
        with self.assertRaises(ValueError):
            pstack.vendor("v9.9.9", tarball(files={".claude-plugin/marketplace.json": json.dumps(MARKET),
                                                   "plugins/pstack/../../../escape.txt": "x"}), self.root)
        self.assertFalse(os.path.exists(os.path.join(self.root, "escape.txt")))

    def test_a_release_without_a_marketplace_is_refused(self):
        with self.assertRaises(ValueError):
            pstack.vendor("v9.9.9", tarball(files={"plugins/pstack/x.md": "x"}), self.root)


class TheRealPin(unittest.TestCase):
    def test_the_vendored_copy_matches_its_lock(self):
        ok, line = pstack.status(REPO_ROOT)
        self.assertTrue(ok, line)

    def test_the_lock_names_a_release(self):
        with open(pstack.lock_path(REPO_ROOT)) as f:
            lock = json.load(f)
        self.assertRegex(lock["tag"], r"^v\d+\.\d+\.\d+$")
        self.assertEqual((lock["repo"], lock["marketplace"]), ("ericlitman/open-pstack", "open-pstack"))


if __name__ == "__main__":
    unittest.main()
