"""Vendor a pinned open-pstack release into vendor/open-pstack (ISA ISC-26, D6, D8).

    bin/jetos pstack vendor TAG     download github.com/ericlitman/open-pstack at TAG and replace the vendored copy
    bin/jetos pstack status         the pinned tag, and whether the vendored files still match the lock

Only the plugin, its marketplace file and the licenses are copied (KEEP). The repo's own tooling, CI and tests
stay out. vendor/open-pstack.lock.json records the tag, the tarball's SHA-256 and a hash of every vendored
file, so an edit to the copy fails `jetos check` and an upgrade is always this command plus a reviewed diff.
Nothing here updates on its own.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import urllib.request

REPO = "ericlitman/open-pstack"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
KEEP = (".claude-plugin/marketplace.json", "plugins/pstack/", "LICENSE", "LICENSE-cursor-team-kit",
        "LICENSE-superpowers", "NOTICE.md", "README.md", "UPSTREAM.md", "CHANGES.md")


def vendor_dir(root: str = ROOT) -> str:
    return os.path.join(root, "vendor", "open-pstack")


def lock_path(root: str = ROOT) -> str:
    return os.path.join(root, "vendor", "open-pstack.lock.json")


def kept(rel: str) -> bool:
    return any(rel == k or (k.endswith("/") and rel.startswith(k)) for k in KEEP)


def tree_hash(folder: str) -> tuple[str, int]:
    """(SHA-256 over every file's path and contents, file count)."""
    h, count = hashlib.sha256(), 0
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames.sort()
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, folder)
            with open(path, "rb") as f:
                h.update(rel.encode() + b"\0" + hashlib.sha256(f.read()).hexdigest().encode() + b"\n")
            count += 1
    return h.hexdigest(), count


def extract(tar_bytes: bytes, dest: str) -> None:
    """Unpack the GitHub tarball's single top folder into dest, keeping only KEEP paths. Refuses links and any
    path that would land outside dest."""
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tar:
        for member in tar.getmembers():
            parts = member.name.split("/", 1)
            if len(parts) < 2 or not parts[1]:
                continue
            rel = parts[1]
            if member.isdir() or not kept(rel):
                continue
            if not member.isfile():
                raise ValueError(f"refusing a link or special file in the release: {rel}")
            target = os.path.realpath(os.path.join(dest, rel))
            if not target.startswith(os.path.realpath(dest) + os.sep):
                raise ValueError(f"refusing a path outside the vendor folder: {rel}")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with tar.extractfile(member) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            os.chmod(target, 0o755 if member.mode & 0o111 else 0o644)


def download(tag: str) -> bytes:
    url = f"https://codeload.github.com/{REPO}/tar.gz/refs/tags/{tag}"
    req = urllib.request.Request(url, headers={"User-Agent": "jetos-pstack-vendor/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def vendor(tag: str, tar_bytes: bytes, root: str = ROOT) -> dict:
    """Replace the vendored copy with tag's release and write the lock. Returns the lock."""
    staging = tempfile.mkdtemp(prefix="jetos-pstack-")
    try:
        extract(tar_bytes, staging)
        if not os.path.isfile(os.path.join(staging, ".claude-plugin", "marketplace.json")):
            raise ValueError("the release has no .claude-plugin/marketplace.json")
        with open(os.path.join(staging, ".claude-plugin", "marketplace.json"), encoding="utf-8") as f:
            market = json.load(f)
        version = next((p.get("version") for p in market.get("plugins", []) if p.get("name") == "pstack"), None)
        digest, count = tree_hash(staging)
        lock = {"repo": REPO, "tag": tag, "plugin_version": version, "marketplace": market.get("name"),
                "tarball_sha256": hashlib.sha256(tar_bytes).hexdigest(), "files": count, "tree_sha256": digest}
        dest = vendor_dir(root)
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copytree(staging, dest)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    with open(lock_path(root), "w", encoding="utf-8") as f:
        json.dump(lock, f, indent=2)
        f.write("\n")
    return lock


def status(root: str = ROOT) -> tuple[bool, str]:
    """(vendored files match the lock, a one-line description)."""
    try:
        with open(lock_path(root), encoding="utf-8") as f:
            lock = json.load(f)
    except (OSError, ValueError):
        return False, "no vendor/open-pstack.lock.json: run bin/jetos pstack vendor TAG"
    if not os.path.isdir(vendor_dir(root)):
        return False, f"pinned to {lock['tag']} but vendor/open-pstack is missing: run bin/jetos pstack vendor {lock['tag']}"
    digest, count = tree_hash(vendor_dir(root))
    if digest != lock["tree_sha256"]:
        return False, (f"vendor/open-pstack no longer matches {lock['tag']} ({count} files, lock says "
                       f"{lock['files']}). Upgrades go through bin/jetos pstack vendor TAG; undo local edits.")
    return True, f"open-pstack {lock['tag']} (plugin {lock['plugin_version']}), {count} files, matches the lock"


def main(argv) -> int:
    if argv[:1] == ["status"]:
        ok, line = status()
        print(line)
        return 0 if ok else 1
    if argv[:1] == ["vendor"] and len(argv) == 2:
        lock = vendor(argv[1], download(argv[1]))
        print(f"vendored {REPO} {lock['tag']} (plugin {lock['plugin_version']}): {lock['files']} files. "
              "Review with git diff, then commit.")
        return 0
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2
