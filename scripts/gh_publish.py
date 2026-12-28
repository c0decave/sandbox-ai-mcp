#!/usr/bin/env python3
"""A release named after its hashes, made and its files uploaded with retries (the workflows' only way to publish).

    gh_publish.py TAG --title TITLE --notes NOTES --target SHA [--prerelease] FILE...

CI run 49530082489 (2026-12-15): six image jobs failed with "HTTP 500 (https://api.github.com/repos/.../releases)" -
GitHub's API failing under the ~60 jobs that make releases at once, one of them after the release was made and before
its file was there. Each try looks at what the release has: a release made by a failed try (or by another job) is
taken, only the missing files are uploaded, a release that has them all is left as it is (its bytes are the ones its
name says: published files are never replaced). The tries wait GH_PUBLISH_BACKOFF seconds (default 15), doubled each
time; what gh said last goes into the error."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

TRIES = 6


def gh(*args: str) -> subprocess.CompletedProcess:
    """gh ARGS; one that runs past its time (an upload: GH_PUBLISH_UPLOAD_TIMEOUT, 1800 s; anything else 600 s) is a
    failed try like an HTTP 500, tried again - CI run 52289818421: the 245 MiB music archive's upload ran past 600 s
    and the TimeoutExpired ended the job without a second try."""
    upload = len(args) > 1 and args[1] == "upload"
    limit = float(os.environ.get("GH_PUBLISH_UPLOAD_TIMEOUT", "1800")) if upload else 600
    try:
        return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=limit)  # noqa: S603,S607
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["gh", *args], 124, "", f"gh {' '.join(args[:2])} timed out after {limit:g} s")


def assets(tag: str) -> list[str] | None:
    """The file names of release TAG, None when there is no such release (or it could not be read)."""
    done = gh("release", "view", tag, "--json", "assets", "--jq",
              '.assets[] | select(.state == "uploaded") | .name')  # (an asset of a cut upload is not)
    if done.returncode != 0:
        return None
    return [line.strip() for line in done.stdout.splitlines() if line.strip()]


def publish_once(opts) -> str | None:
    """One try: None when the release has every file, else what failed."""
    have = assets(opts.tag)
    if have is None:
        created = gh("release", "create", opts.tag, "--title", opts.title, "--notes", opts.notes,
                     "--target", opts.target, *(["--prerelease"] if opts.prerelease else []))
        if created.returncode != 0:
            have = assets(opts.tag)  # (made anyway - by this try's failed answer or by another job)
            if have is None:
                return (created.stderr or created.stdout).strip() or "gh release create failed"
        else:
            have = []
    missing = [f for f in opts.files if Path(f).name not in have]
    if missing:
        uploaded = gh("release", "upload", opts.tag, *missing, "--clobber")
        if uploaded.returncode != 0:
            return (uploaded.stderr or uploaded.stdout).strip() or "gh release upload failed"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tag")
    parser.add_argument("--title", required=True)
    parser.add_argument("--notes", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--prerelease", action="store_true")
    parser.add_argument("files", nargs="+")
    opts = parser.parse_args(argv)
    for name in opts.files:
        if not Path(name).is_file():
            print(f"{name}: no such file", file=sys.stderr)
            return 1
    wait = float(os.environ.get("GH_PUBLISH_BACKOFF", "15"))
    problem = None
    for attempt in range(1, TRIES + 1):
        problem = publish_once(opts)
        if problem is None:
            print(f"{opts.tag}: {', '.join(Path(f).name for f in opts.files)} published")
            return 0
        print(f"{opts.tag}: try {attempt} of {TRIES}: {problem.splitlines()[-1][:300]}", file=sys.stderr)
        if attempt < TRIES:
            time.sleep(wait * 2 ** (attempt - 1))
    print(f"{opts.tag}: not published after {TRIES} tries: {problem[-600:]}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
