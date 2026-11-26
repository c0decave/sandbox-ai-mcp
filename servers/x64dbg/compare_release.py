#!/usr/bin/env python3
"""Upstream's release zip of the pinned tag against our rebuild of that tag (unpatched; ReleaseFast, ReleaseSafe and Debug,
each with Zig 0.14.0 and 0.14.1: the Dockerfile's compare stage), file by file: the SHA-256 of every .dp64 and
.dp32 in the zip beside those of the rebuild, and whether one of them is the same. A report (Markdown on stdout), not
a gate: upstream does not say which Zig built its zip, and our image ships our own patched ReleaseSafe build anyway.
The zip is data: listed and hashed, nothing in it is unpacked to disk or run.

    python3 -I compare_release.py RELEASE.zip REBUILD_DIR

Standard library only."""
import hashlib
from pathlib import Path
import sys
import zipfile


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: compare_release.py RELEASE.zip REBUILD_DIR", file=sys.stderr)
        return 2
    rebuilt = {}
    for path in sorted(Path(argv[1]).rglob("*")):
        if path.suffix in (".dp64", ".dp32") and path.is_file():
            rebuilt[hashlib.sha256(path.read_bytes()).hexdigest()] = str(path.relative_to(argv[1]))
    print("### x64dbg: upstream's release zip against our rebuild of the tag")
    print("| in the zip | SHA-256 | the same as our rebuild |")
    print("|---|---|---|")
    with zipfile.ZipFile(argv[0]) as archive:
        for info in archive.infolist():
            if not info.filename.endswith((".dp64", ".dp32")) or info.file_size > 64 << 20:
                continue
            sha = hashlib.sha256(archive.read(info)).hexdigest()
            print(f"| {info.filename} | `{sha}` | {rebuilt.get(sha, 'no')} |")
    print("")
    print("Our rebuild: " + ", ".join(f"{name} `{sha[:16]}`" for sha, name in rebuilt.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
