#!/usr/bin/env python3
"""Which toolchain's upstream has a newer release than its recipe pins - and the recipe of that release.

    scripts/toolchain_watch.py               each watched recipe: its pin, the newest release old enough to be pinned
    scripts/toolchain_watch.py --check       the same; exit status 1 when a recipe is behind, 2 when a source could
                                             not be read (a scheduled job or the release flow runs this)
    scripts/toolchain_watch.py --json        the rows as JSON
    scripts/toolchain_watch.py --write NAME  pin NAME's newest release: its version, the SHA-256 of each download
                                             from the release's checksum file ("sums"), the day it was released

A recipe is watched when it says where (its "watch", scripts/toolchain.py): {"github": "OWNER/REPO"[, "sums": ASSET]}
- the repository's releases, drafts never, pre-releases only for a pin that is one - or {"pypi": "PACKAGE"} - its
releases with the time of their first upload, yanked ones never. Only the newest recipe of a name (NAME, not
NAME@LINE: an older line is re-pinned by hand). "Old enough" is the 14-day rule of toolchain.min_age; a name of
toolchain.AGE_EXEMPT (blood: the user, 2026-12-28) is reported the day its release appears.

--write takes the release's checksum file (a "SHA256SUMS" asset: lines of "HEX  FILE") and sets, in
toolchains/NAME/toolchain.json, "version", the "sha256" of every fetch step - of the file its URL names for each
architecture with the new version - and "released"; the old version in a smoke step's "expect" becomes the new one.
The notes are left as they are (what was checked for the old release stays true of it). Then run
`scripts/toolchain.py check NAME`, build and smoke-test it as for every recipe (docs/TOOLCHAINS.md). A checksum file
that does not list a download refuses the write: nothing is pinned without its hash. Sources: api.github.com,
github.com (the checksum file), pypi.org - plain GET requests, nothing sent but the names. Standard library only.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("toolchain_for_watch", Path(__file__).resolve().parent / "toolchain.py")
tc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tc)

LIMIT = 8 << 20  # bytes of one answer
SUMS_LINE = re.compile(r"([0-9a-f]{64}) [ *]?(\S+)")


def http_get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"Accept": "application/json",
                                                   "User-Agent": "sandbox-ai-mcp-toolchain-watch"})
    with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310 - https only, below
        data = answer.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError(f"{url}: larger than {LIMIT >> 20} MiB")
    return data


def day(text: str) -> datetime.date:
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(datetime.timezone.utc).date()


def prerelease(version: str) -> bool:
    return bool(re.search(r"[0-9](?:a|b|rc|dev|alpha|beta|pre)[0-9.]*$|-", version))


def releases(watch: dict, get=http_get) -> list[dict]:
    """[{"version", "released": date, "tag", "prerelease"}] of the source WATCH names, in no order."""
    found = []
    if "github" in watch:
        for page in range(1, 4):
            url = f"https://api.github.com/repos/{watch['github']}/releases?per_page=100&page={page}"
            items = json.loads(get(url))
            for item in items:
                if item.get("draft") or not item.get("published_at"):
                    continue
                tag = str(item.get("tag_name", ""))
                found.append({"version": tag[1:] if re.fullmatch(r"v[0-9].*", tag) else tag, "tag": tag,
                              "released": day(item["published_at"]), "prerelease": bool(item.get("prerelease")),
                              "assets": {a.get("name"): a.get("browser_download_url") for a in item.get("assets", [])}})
            if len(items) < 100:
                break
    else:
        document = json.loads(get(f"https://pypi.org/pypi/{urllib.parse.quote(watch['pypi'])}/json"))
        for version, files in (document.get("releases") or {}).items():
            files = [f for f in files or [] if not f.get("yanked") and f.get("upload_time_iso_8601")]
            if files:
                found.append({"version": version, "tag": version, "prerelease": prerelease(version),
                              "released": min(day(f["upload_time_iso_8601"]) for f in files)})
    return found


def row(ident: str, today: datetime.date, root: Path = ROOT, get=http_get) -> dict:
    """What the watch says of the recipe IDENT: its pin and the newest release old enough to be pinned."""
    recipe = tc.load(ident, root)
    name, watch = recipe["name"], recipe["watch"]
    age = tc.min_age(name)
    pinned = recipe["version"]
    result = {"name": name, "pinned": pinned, "source": watch.get("github") or f"pypi:{watch['pypi']}",
              "min_age_days": age, "newest": None, "released": None, "behind": False}
    try:
        candidates = [r for r in releases(watch, get) if (today - r["released"]).days >= age and
                      (prerelease(pinned) or not r["prerelease"])]
    except (OSError, ValueError, KeyError) as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:300]
        return result
    if candidates:
        newest = max(candidates, key=lambda r: tc.version_key(r["version"]))
        result.update(newest=newest["version"], released=newest["released"].isoformat(), tag=newest["tag"],
                      behind=tc.version_key(newest["version"]) > tc.version_key(pinned))
    return result


def watched(root: Path = ROOT) -> list[str]:
    """The IDs of the newest recipes that say where to watch."""
    return [ident for ident in tc.recipe_ids(root)
            if "@" not in ident and isinstance(tc.load(ident, root).get("watch"), dict)]


def write(name: str, today: datetime.date, root: Path = ROOT, get=http_get) -> dict:
    """Pin NAME's newest release (row) in its recipe; the row, with "written": the new version, or Refused."""
    recipe_path = tc.recipe_path(name, root)
    recipe = tc.load(name, root)
    watch = recipe.get("watch") or {}
    if "sums" not in watch:
        raise tc.Refused(f"{name}: its watch names no checksum file (\"sums\"): pin it by hand")
    found = row(name, today, root, get)
    if found.get("error"):
        raise tc.Refused(f"{name}: {found['error']}")
    if not found["behind"]:
        return {**found, "written": None}
    release = next(r for r in releases(watch, get) if r["version"] == found["newest"])
    sums_url = release["assets"].get(watch["sums"]) or \
        f"https://github.com/{watch['github']}/releases/download/{release['tag']}/{watch['sums']}"
    if not sums_url.startswith("https://"):
        raise tc.Refused(f"{name}: {sums_url} is not https")
    sums = {}
    for line in get(sums_url).decode("utf-8", "replace").splitlines():
        match = SUMS_LINE.fullmatch(line.strip())
        if match:
            sums[match[2]] = match[1]
    old = recipe["version"]
    updated = json.loads(json.dumps(recipe))
    updated["version"] = found["newest"]
    for index, step in enumerate(updated.get("build", [])):
        if "fetch" not in step or "url" not in step:
            continue
        hashes = {}
        for arch in updated["arches"]:
            url = tc.substituted(str(tc.for_arch(step["url"], arch, f"step {index} url")), updated, arch)
            file = url.rsplit("/", 1)[-1]
            if file not in sums:
                raise tc.Refused(f"{name} {found['newest']}: {watch['sums']} does not list {file}: nothing written")
            hashes[arch] = sums[file]
        if isinstance(step.get("sha256"), dict) or len(set(hashes.values())) > 1:
            step["sha256"] = hashes
        else:
            step["sha256"] = next(iter(hashes.values()))
        step.pop("sha512", None)
        step["released"] = found["released"]
    for step in updated.get("smoke", []):
        if isinstance(step.get("expect"), str):
            step["expect"] = step["expect"].replace(old, found["newest"])
    problems = tc.problems_of(updated, today)
    if problems:
        raise tc.Refused(f"{name} {found['newest']}: {problems[0]}: nothing written")
    recipe_path.write_text(json.dumps(updated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {**found, "written": found["newest"]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="exit status 1 when a recipe is behind")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--write", metavar="NAME", help="pin NAME's newest release in its recipe")
    parser.add_argument("--date", type=datetime.date.fromisoformat, default=datetime.date.today())
    opts = parser.parse_args(argv)
    if opts.write:
        try:
            result = write(opts.write, opts.date)
        except tc.Refused as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        print(f"{opts.write}: {result['pinned']} -> {result['written']} (released {result['released']})"
              if result["written"] else f"{opts.write}: {result['pinned']} is the newest release")
        return 0
    rows = [row(ident, opts.date) for ident in watched()]
    if opts.json:
        print(json.dumps(rows, indent=2))
    else:
        print(f"{'toolchain':<12} {'pinned':<12} {'newest':<12} {'released':<11} {'rule':<8} source")
        for r in rows:
            state = r.get("error") or ("BEHIND" if r["behind"] else "")
            print(f"{r['name']:<12} {r['pinned']:<12} {str(r['newest']):<12} {str(r['released']):<11} "
                  f"{str(r['min_age_days']) + ' days':<8} {r['source']}  {state}".rstrip())
    if any(r.get("error") for r in rows):
        return 2
    return 1 if opts.check and any(r["behind"] for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
