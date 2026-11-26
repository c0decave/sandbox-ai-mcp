#!/usr/bin/env python3
"""The files an endpoint entry hands out (servers/NAME/server.json "endpoint": {"files": [{"path"}]} - x64dbg's plugin
for x64dbg in your Windows VM), taken out of the server's pushed image, each checked against the SHA-256 file the
image's build wrote beside it (PATH.sha256), and recorded for the catalog: files-NAME.json ({"name", "image",
"digest", "files": {PATH: SHA-256}}), which scripts/make_catalog.py puts into the entry ("endpoint" "files"
"sha256"). With --out-dir the files themselves are copied there too (the workflow publishes them as a release named
after their hashes). The files are data here: read, hashed, copied - never run.

    scripts/endpoint_files.py --server x64dbg --image IMAGE@sha256:... --report files-x64dbg.json [--out-dir DIR]
    scripts/endpoint_files.py --server x64dbg --check-only     (the entry's files: listed, no image needed)

A server without "endpoint" files: nothing to do (exit 0, no report). Standard library only."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
IMAGE_PREFIX = "ghcr.io/c0decave/sandbox-ai-mcp-"
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def entry_files(root: Path, name: str) -> list[str]:
    entry = json.loads((root / "servers" / name / "server.json").read_text(encoding="utf-8"))
    endpoint = entry.get("endpoint") if isinstance(entry.get("endpoint"), dict) else {}
    return [item["path"] for item in endpoint.get("files") or [] if isinstance(item, dict)]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def checked(folder: Path, path: str) -> str:
    """The SHA-256 of FOLDER/basename(PATH), which must match the first word of its .sha256 beside it."""
    local, record = folder / Path(path).name, folder / (Path(path).name + ".sha256")
    words = record.read_text(encoding="utf-8").split()
    wanted = words[0].lower() if words else ""
    found = sha256_of(local)
    if not re.fullmatch(r"[0-9a-f]{64}", wanted) or found != wanted:
        raise ValueError(f"{path}: SHA-256 {found}, its {record.name} says {wanted or 'nothing'}")
    return found


def take(image: str, paths: list[str], folder: Path, engine: str = "docker") -> dict[str, str]:
    """{PATH: SHA-256} of PATHS (and PATH.sha256) copied out of IMAGE into FOLDER (a container created, never
    started)."""
    created = subprocess.run([engine, "create", image], capture_output=True, text=True, check=True, timeout=300)
    container = created.stdout.strip().splitlines()[-1]
    try:
        for path in paths:
            for source in (path, path + ".sha256"):
                subprocess.run([engine, "cp", f"{container}:{source}", str(folder / Path(source).name)],
                               capture_output=True, text=True, check=True, timeout=300)
    finally:
        subprocess.run([engine, "rm", "-f", container], capture_output=True, text=True, check=False, timeout=120)
    return {path: checked(folder, path) for path in paths}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--server", required=True)
    parser.add_argument("--image", help="IMAGE@sha256:DIGEST, the pushed image")
    parser.add_argument("--report", type=Path, help="files-NAME.json")
    parser.add_argument("--out-dir", type=Path, help="copy the files here too")
    parser.add_argument("--engine", default="docker")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    opts = parser.parse_args(argv)
    paths = entry_files(opts.root, opts.server)
    if not paths:
        print(f"{opts.server}: no endpoint files")
        return 0
    if opts.check_only:
        print("\n".join(paths))
        return 0
    image, _, digest = (opts.image or "").partition("@")
    if image != IMAGE_PREFIX + opts.server or not _DIGEST.fullmatch(digest) or not opts.report:
        print(f"--image must be {IMAGE_PREFIX}{opts.server}@sha256:... and --report given", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as scratch:
        try:
            files = take(opts.image, paths, Path(scratch), opts.engine)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"{opts.server}: {exc}", file=sys.stderr)
            return 1
        if opts.out_dir:
            opts.out_dir.mkdir(parents=True, exist_ok=True)
            for path in paths:
                shutil.copyfile(Path(scratch) / Path(path).name, opts.out_dir / Path(path).name)
            (opts.out_dir / "SHA256SUMS").write_text(
                "".join(f"{files[path]}  {Path(path).name}\n" for path in paths), encoding="utf-8")
    opts.report.write_text(json.dumps({"name": opts.server, "image": image, "digest": digest, "files": files},
                                      indent=2) + "\n", encoding="utf-8")
    for path, sha in files.items():
        print(f"{path}  {sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
