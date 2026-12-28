"""scripts/gh_publish.py: a release named after its hashes, made and its files uploaded with retries.

CI run 49530082489 (2026-12-15): six image jobs failed in "Publish the rootfs" with "HTTP 500
(https://api.github.com/repos/c0decave/sandbox-ai-mcp/releases)" - GitHub's API failing under ~60 jobs that make
releases at once, one of them after the release was made but before its file was there. A publish is tried again
after a backoff; each try looks at what the release has, so a release made by a failed try (or by another job) is
taken and only missing files are uploaded."""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "gh_publish.py"

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
state_path = os.environ["FAKE_GH_STATE"]
state = json.load(open(state_path))
args = sys.argv[1:]
state["calls"].append(args)
def save():
    json.dump(state, open(state_path, "w"))
verb = args[1] if len(args) > 1 else ""
fail = state["fail"].get(verb, 0)
if fail:
    state["fail"][verb] = fail - 1
    if verb == "create" and state.get("create_then_fail"):
        state["releases"][args[2]] = []
    save()
    print("HTTP 500 (https://api.github.com/repos/o/r/releases)", file=sys.stderr)
    sys.exit(1)
tag = args[2]
if verb == "view":
    save()
    if tag not in state["releases"]:
        print("release not found", file=sys.stderr); sys.exit(1)
    if "--json" in args:
        print("\n".join(state["releases"][tag]))
    sys.exit(0)
if verb == "create":
    if tag in state["releases"]:
        save(); print("a release with the same tag name already exists", file=sys.stderr); sys.exit(1)
    state["releases"][tag] = [os.path.basename(a) for a in args[3:] if not a.startswith("-") and os.path.exists(a)]
    save(); sys.exit(0)
if verb == "upload":
    if state.get("hang_uploads", 0):
        state["hang_uploads"] -= 1
        save()
        import time; time.sleep(30)
    if tag not in state["releases"]:
        save(); print("release not found", file=sys.stderr); sys.exit(1)
    for a in args[3:]:
        if not a.startswith("-"):
            name = os.path.basename(a.split("#")[0])
            if name not in state["releases"][tag]:
                state["releases"][tag].append(name)
    save(); sys.exit(0)
save(); sys.exit(2)
'''


class Publish(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.state = self.dir / "state.json"
        self.file = self.dir / "rootfs-demo.tar.gz"
        self.file.write_bytes(b"bytes")
        self.env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                    "FAKE_GH_STATE": str(self.state), "GH_PUBLISH_BACKOFF": "0"}

    def run_publish(self, releases=None, fail=None, create_then_fail=False, extra=(), hang_uploads=0):
        self.state.write_text(json.dumps({"releases": releases or {}, "fail": fail or {}, "calls": [],
                                          "create_then_fail": create_then_fail, "hang_uploads": hang_uploads}))
        done = subprocess.run([sys.executable, str(SCRIPT), "rootfs-demo-abc", "--title", "rootfs-demo-abc",
                               "--notes", "notes", "--target", "0" * 40, *extra, str(self.file)],
                              env=self.env, capture_output=True, text=True, timeout=60)
        return done, json.loads(self.state.read_text())

    def test_a_release_is_made_and_its_file_uploaded(self):
        done, state = self.run_publish()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(state["releases"]["rootfs-demo-abc"], ["rootfs-demo.tar.gz"])

    def test_a_release_that_has_the_file_is_left_as_it_is(self):
        done, state = self.run_publish(releases={"rootfs-demo-abc": ["rootfs-demo.tar.gz"]})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse([c for c in state["calls"] if c[1] in ("create", "upload")])

    def test_a_500_of_the_create_is_tried_again(self):
        done, state = self.run_publish(fail={"create": 2})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(state["releases"]["rootfs-demo-abc"], ["rootfs-demo.tar.gz"])

    def test_a_create_that_made_the_release_but_failed_is_taken_and_only_the_file_uploaded(self):
        done, state = self.run_publish(fail={"create": 1}, create_then_fail=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(state["releases"]["rootfs-demo-abc"], ["rootfs-demo.tar.gz"])
        self.assertEqual(len([c for c in state["calls"] if c[1] == "create"]), 1)

    def test_a_500_of_the_upload_is_tried_again(self):
        done, state = self.run_publish(fail={"upload": 3})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(state["releases"]["rootfs-demo-abc"], ["rootfs-demo.tar.gz"])

    def test_an_upload_that_runs_past_its_time_is_tried_again(self):
        self.env["GH_PUBLISH_UPLOAD_TIMEOUT"] = "1"
        done, state = self.run_publish(hang_uploads=1)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("timed out after 1 s", done.stderr)
        self.assertEqual(state["releases"]["rootfs-demo-abc"], ["rootfs-demo.tar.gz"])
        self.assertEqual(len([c for c in state["calls"] if c[1] == "upload"]), 2)

    def test_it_gives_up_after_its_tries_and_says_why(self):
        done, _ = self.run_publish(fail={"create": 99})
        self.assertEqual(done.returncode, 1)
        self.assertIn("HTTP 500", done.stdout + done.stderr)
        self.assertRegex(done.stdout + done.stderr, r"after \d+ tries")

    def test_a_prerelease_is_made_as_one(self):
        done, state = self.run_publish(extra=("--prerelease",))
        self.assertEqual(done.returncode, 0, done.stderr)
        create = next(c for c in state["calls"] if c[1] == "create")
        self.assertIn("--prerelease", create)


class Workflows(unittest.TestCase):
    def test_every_release_of_the_workflows_is_made_by_gh_publish(self):
        for name in ("build.yml", "toolchains.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text()
            self.assertNotRegex(text, r"gh release (create|upload)", name)
            self.assertIn("scripts/gh_publish.py", text, name)


if __name__ == "__main__":
    unittest.main()
