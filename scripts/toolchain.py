#!/usr/bin/env python3
"""Build a toolchain of toolchains/NAME: the upstream release, pinned and checked, as one read-only tree.

    scripts/toolchain.py build ID --arch x86_64 --out DIR [--downloads DIR] [--date YYYY-MM-DD]
    scripts/toolchain.py check [ID ...] [--date YYYY-MM-DD]
    scripts/toolchain.py ids                    every recipe's ID, one per line
    scripts/toolchain.py requires ID            the IDs of what ID requires, in the order they are built

A toolchain has one recipe per version: toolchains/NAME/toolchain.json is its newest (ID: NAME), and each older
version that is offered too has its own, toolchains/NAME/LINE/toolchain.json (ID: NAME@LINE), where LINE is the start
of its version that `sandbox-ai --toolchain NAME@LINE` picks it by (jdk@17: 17.0.21+9, python@3.12: 3.12.16). A
line selects its own recipe's version and no other of the name; the newest recipe is NAME's; a toolchain another
requires is always its newest (rust@1.98 requires cc: the cc of toolchains/cc/toolchain.json).

`build` runs the steps of the recipe ID ("build") and writes DIR/toolchain-ID-ARCH.tar.xz (the files of the prefix,
which sandbox-ai mounts read-only at /opt/toolchains/NAME) and DIR/toolchain-ID-ARCH.json: the entry of
toolchains.json (scripts/make_toolchains.py) with the archive's URL (the release toolchain-NAME-ARCH-SHA, its asset
toolchain-NAME-ARCH.tar.xz, whatever the version), SHA-256 and sizes, the upstream "sources" (URL and SHA-256 of
every download, the signature that was checked) and "measured": what the tree's ELF files really need. The steps
are data, never a shell:

  {"fetch": FILE, "url": URL, "sha256": HEX | "sha512": HEX, "released": "YYYY-MM-DD"[, "mirrors": [URL, ...]]}
      a download, refused unless it has that hash. "url" and the hashes may be {"x86_64": ..., "aarch64": ...}.
      "mirrors" (https) serve the same file: tried in turn when URL is refused after its attempts (a rate limit).
      Instead of a hash: "listed": {"in": FILE, "as": NAME} - the SHA-256 that the (signed, verified) checksum file
      FILE lists for NAME -, "fingerprint": the OpenPGP fingerprint of the one key FILE holds, or "signed": true -
      a file a later gpg step verifies, or the signature it verifies with.
  {"gpg": FILE, "signature": FILE, "keys": FILE, "fingerprints": [HEX, ...]}
      FILE must carry a good signature of a key of KEYS (a fetched key file or keyring); with "fingerprints" only
      of one of those keys. Nothing of a file is used before the step that verifies it.
  {"unpack": FILE, "to": DIR, "strip": N, "only": [PREFIX, ...], "merge": [DIR, ...]}
      a tar archive (any compression), zip (a Python wheel too) or 7z into the prefix, without trusting it: no path
      that leaves it, no device, no set-user-ID bit, no link target outside. "strip" drops leading path parts,
      "only" takes the members below these paths (after strip), "merge" lifts the content of these folders into
      "to" (Rust's components). A 7z archive (Qt's) is read by bsdtar (libarchive), which only turns it into a tar
      stream: every file is written by this script, with the same checks.
  {"copy": FILE, "to": PATH, "mode": "644"}       a fetched, verified file as it is (a license text)
  {"replace": PATH, "line": START, "with": TEXT}  every line of the text file PATH that begins with START becomes
      TEXT (a setting of a configuration file); refused when no line does
  {"write": PATH, "text": TEXT, "mode": "755"}    a small file of ours (a wrapper script)
  {"link": PATH, "to": TARGET}                    a relative symbolic link inside the prefix
  {"move": PATH, "to": PATH}, {"remove": [GLOB, ...]}, {"chmod": PATH, "mode": "755"}

Any step may say "arches": [ARCH, ...] - it runs for these architectures only (the toolchain music: LilyPond publishes
its Linux build for x86_64 alone; for aarch64 a step writes the command that says so).

In every text of a step "{prefix}" is /opt/toolchains/NAME, "{arch}" the architecture and "{KEY}" a value of
"vars" (per architecture: {"goarch": {"x86_64": "amd64", "aarch64": "arm64"}}).

Then the checks. Every command of the manifest is a file of the tree. Every ELF program and library of this
architecture is read: its NEEDED libraries must be in the tree, glibc's own, or named in "needs.libraries"; the
newest GLIBC_x.y version it asks for must not be above "needs.glibc" (null: none at all). Both may be a map by
architecture (upstream builds aarch64 on a newer system than x86_64): the entry of each holds its own. Files matching "optional"
(GUI parts, test data) are measured but only noted. A release younger than 14 days on DATE is refused (AGE_EXEMPT: the
names the user exempted, blood - their newest release is pinned at once).

`check` validates every toolchain.json without downloading: the keys, the pins of each architecture, the release
dates, and the versions of each name (its lines, its newest). Standard library only (gpg for a "gpg" step, xz for the archive when it is there).

A recipe with "local": true is never built here: its tools may not be passed on (the Android SDK: section 3.4 of the
Android Software Development Kit License Agreement forbids copying and redistributing it), so there is no archive
of ours. The catalog publishes the recipe itself - toolchains.json "recipes": the manifest and "recipe": {"terms",
"vars", "steps"} - and sandbox-ai runs it on the user's machine after they accepted the license ("terms":
`sandbox-ai toolchain add NAME [--accept-android-sdk-license]`; sandbox-ai's sandbox/toolchain_recipes.py). Its steps
are fetch (https, with "size", "sha256" - and "sha1" where the publisher lists one - and "released"), unpack (zip:
"to", "strip"), write, link and chmod, nothing else; "vars" are plain texts; "unpacked" says how large the tree gets
(nothing here measures it). `check` holds it to that; `build` refuses it; `ids --built` lists the others.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import email.utils
import fnmatch
import hashlib
import http.client
import json
import lzma
import os
import random
import re
import shutil
import ssl
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
RELEASES = "https://github.com/c0decave/sandbox-ai-mcp/releases/download"
MOUNT = "/opt/toolchains"
ARCHES = ("x86_64", "aarch64")
MIN_AGE_DAYS = 14
# Named exceptions to the 14-day rule, each with who decided it and why: such a name's newest release is pinned at once
# (scripts/toolchain_watch.py reports it the day it appears).
AGE_EXEMPT = {"blood": "the user, 2026-12-28: Blood is pre-alpha (0.0.x, a release almost every day) - its newest "
                       "release is pinned at once, as the browsers are"}
DOWNLOAD_LIMIT = 2 << 30
NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
LINE = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,2}")  # the start of a version an older recipe is picked by
MANIFEST_KEYS = ("name", "version", "title", "description", "license", "homepage", "commands", "env", "caches",
                 "hosts", "allow", "needs", "requires")
# "smoke_apt": Debian packages the smoke test's image and machine get beyond the agent images' base (a compiler of
# the image variant a preset names: the toolchain itself does not bring it).
# "watch": where scripts/toolchain_watch.py looks for a newer release - {"github": "OWNER/REPO"[, "sums": ASSET]} (its
# releases; "sums" the checksum file of each release, which lets --write pin the next one) or {"pypi": "PACKAGE"}.
KEYS = frozenset({*MANIFEST_KEYS, "arches", "vars", "build", "optional", "smoke", "smoke_apt", "notes", "local",
                  "terms", "unpacked", "watch"})
WATCH = {"github": re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}"), "pypi": re.compile(r"[A-Za-z0-9._-]{1,100}"),
         "sums": re.compile(r"[A-Za-z0-9._+-]{1,100}")}
VERBS = ("fetch", "gpg", "unpack", "copy", "write", "link", "move", "remove", "chmod", "replace")
LOCAL_VERBS = ("fetch", "unpack", "write", "link", "chmod")  # what sandbox-ai runs on the user's machine
LOCAL_STEP_KEYS = {"fetch": {"fetch", "url", "size", "sha256", "sha1", "released"}, "unpack": {"unpack", "to", "strip"},
                   "write": {"write", "text", "mode"}, "link": {"link", "to"}, "chmod": {"chmod", "mode"}}
TERMS = ("android-sdk-license",)  # the licenses sandbox-ai knows how to ask for (its toolchain_recipes.TERMS)
SEVEN_ZIP = b"7z\xbc\xaf\x27\x1c"
APT_PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,99}")
GLIBC_LIBRARIES = frozenset({"libc.so.6", "libm.so.6", "libdl.so.2", "libpthread.so.0", "librt.so.1", "libutil.so.1",
                             "libresolv.so.2", "libanl.so.1", "libmvec.so.1", "ld-linux-x86-64.so.2",
                             "ld-linux-aarch64.so.1", "linux-vdso.so.1"})
ELF_MACHINES = {"x86_64": 62, "aarch64": 183}


class Refused(ValueError):
    pass


# --- the recipe ------------------------------------------------------------------------------------------------


def split_id(ident: str) -> tuple[str, str | None]:
    """(name, line or None) of a recipe's ID, NAME or NAME@LINE."""
    name, at, line = str(ident).partition("@")
    if not NAME.fullmatch(name) or name == "bin":
        raise Refused(f"{name!r}: a toolchain's name is a lower-case letter, then lower-case letters, digits or '-'")
    if at and not LINE.fullmatch(line):
        raise Refused(f"{ident!r}: an older version's recipe is NAME@LINE, LINE the start of its version (17, 3.12)")
    return name, (line if at else None)


def recipe_path(ident: str, root: Path = ROOT) -> Path:
    name, line = split_id(ident)
    folder = root / "toolchains" / name
    return (folder / line if line else folder) / "toolchain.json"


def selects(line: str, version: str) -> bool:
    """Whether LINE picks VERSION as sandbox-ai's NAME@LINE does: the version itself, or its start up to a '.', '+',
    '-' or '_' (17 picks 17.0.21+9, 3.12 picks 3.12.16, 1.2 does not pick 1.26.0)."""
    return version == line or (version.startswith(line) and version[len(line)] in ".+-_")


def version_key(version: str):
    """VERSION for ordering as sandbox-ai orders them: its numbers first (1.25.4 before 1.9), then its text."""
    return [int(part) for part in re.findall(r"[0-9]+", version)][:8], version


def load(ident: str, root: Path = ROOT) -> dict:
    name, line = split_id(ident)
    path = recipe_path(ident, root)
    try:
        recipe = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refused(f"{path}: {exc}") from None
    if not isinstance(recipe, dict) or recipe.get("name") != name:
        raise Refused(f"{path}: its name must be {name}")
    unknown = sorted(set(recipe) - KEYS)
    if unknown:
        raise Refused(f"{path}: unknown key {unknown[0]!r}")
    if line and not (isinstance(recipe.get("version"), str) and selects(line, recipe["version"])):
        raise Refused(f"{path}: its version {recipe.get('version')!r} does not start with {line} (its folder)")
    return recipe


def recipe_ids(root: Path = ROOT) -> list[str]:
    """Every recipe's ID: each name's newest (NAME), then its older versions (NAME@LINE), newest first."""
    ids = []
    for path in sorted((root / "toolchains").glob("*/toolchain.json")):
        name = path.parent.name
        lines = [older.parent.name for older in (root / "toolchains" / name).glob("*/toolchain.json")]
        ids += [name, *(f"{name}@{line}" for line in sorted(lines, key=version_key, reverse=True))]
    return ids


def id_of(name: str, version: str, root: Path = ROOT) -> str:
    """The ID of the recipe of NAME VERSION, or Refused."""
    for ident in recipe_ids(root):
        if split_id(ident)[0] == name:
            try:
                if load(ident, root).get("version") == version:
                    return ident
            except Refused:
                continue
    raise Refused(f"no recipe of {name} {version} (toolchains/{name}/)")


def versions_problems(root: Path = ROOT) -> list[str]:
    """What is wrong with the versions of each name: an older recipe without the newest one, a version twice, a newest
    recipe that is not the newest version, a line that picks another recipe's version too."""
    found, recipes = [], {}
    for path in sorted((root / "toolchains").glob("*/*/toolchain.json")):
        if not (path.parent.parent / "toolchain.json").is_file():
            found.append(f"{path.parent.parent.name}: {path.parent.name}/toolchain.json without the newest "
                         "version's toolchain.json")
    for ident in recipe_ids(root):
        try:
            recipes[ident] = load(ident, root)
        except Refused as exc:
            found.append(str(exc))
    for name in dict.fromkeys(split_id(ident)[0] for ident in recipes):
        mine = {ident: str(recipe.get("version")) for ident, recipe in recipes.items() if split_id(ident)[0] == name}
        versions = list(mine.values())
        for version in sorted({v for v in versions if versions.count(v) > 1}):
            found.append(f"{name}: {version} has more than one recipe")
        if name in mine and max(versions, key=version_key) != mine[name]:
            found.append(f"{name}: toolchains/{name}/toolchain.json is {mine[name]}, but "
                         f"{max(versions, key=version_key)} is newer: the newest version is the name's own recipe")
        for ident, version in mine.items():
            line = split_id(ident)[1]
            others = [v for other, v in mine.items() if other != ident and line and selects(line, v)]
            if others:
                found.append(f"{ident}: {line} picks {', '.join(others)} too, not only {version}")
    return found


def is_local(recipe: dict) -> bool:
    """RECIPE is built on the user's machine (its tools may not be passed on): published as a recipe, no archive."""
    return recipe.get("local") is True


def built_ids(root: Path = ROOT) -> list[str]:
    """The IDs of the recipes this repository builds and publishes as archives: all but the local ones."""
    return [ident for ident in recipe_ids(root) if not is_local(load(ident, root))]


def local_problems(recipe: dict, today: datetime.date) -> list[str]:
    """What is wrong with a recipe that is built on the user's machine, without a download."""
    found = []
    arches = recipe.get("arches") if isinstance(recipe.get("arches"), list) else []
    if recipe.get("terms") is not None and recipe["terms"] not in TERMS:
        found.append(f"terms {recipe.get('terms')!r} is no license sandbox-ai knows ({', '.join(TERMS)})")
    unpacked = recipe.get("unpacked")
    if isinstance(unpacked, bool) or not isinstance(unpacked, int) or unpacked <= 0:
        found.append("unpacked must say how many bytes its tree takes (nothing here measures it)")
    variables = recipe.get("vars", {})
    if not isinstance(variables, dict) or not all(isinstance(key, str) and isinstance(value, str)
                                                  for key, value in variables.items()):
        found.append("vars of a local recipe are plain texts")
        variables = {}
    for key in ("optional", "smoke"):
        if key in recipe:
            found.append(f"{key} is for a recipe that is built and run here")
    steps = recipe.get("build")
    if not isinstance(steps, list) or not steps:
        return found + ["build must be a list of steps"]
    downloads = sum(1 for step in steps if isinstance(step, dict) and "fetch" in step)
    if downloads > ENTRY_SOURCES:  # each is one of the entry's "sources"; sandbox-ai leaves such an entry out
        found.append(f"{downloads} downloads: sandbox-ai takes at most {ENTRY_SOURCES} sources an entry")
    fetched, unpacked_files = set(), set()
    for index, step in enumerate(steps, 1):
        verbs = [verb for verb in VERBS if isinstance(step, dict) and verb in step]
        if len(verbs) != 1 or verbs[0] not in LOCAL_VERBS:
            found.append(f"step {index}: exactly one of {', '.join(LOCAL_VERBS)} (what sandbox-ai runs)")
            continue
        verb = verbs[0]
        unknown = sorted(set(step) - LOCAL_STEP_KEYS[verb])
        if unknown:
            found.append(f"step {index}: {verb} has no key {unknown[0]!r}")
        for arch in arches:
            for key in ("url", "to", "text", verb):
                if isinstance(step.get(key), str):
                    try:
                        substituted(step[key], {**recipe, "vars": variables}, arch)
                    except Refused as exc:
                        found.append(f"step {index}: {exc}")
        if verb == "fetch":
            name = step["fetch"]
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", name) or \
                    name in fetched:
                found.append(f"step {index}: fetch names a file, each once")
            fetched.add(name)
            if not str(step.get("url", "")).startswith("https://"):
                found.append(f"step {index}: {step.get('url')} is not https")
            size = step.get("size")
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                found.append(f"step {index}: {name} needs its size in bytes")
            if not re.fullmatch(r"[0-9a-f]{64}", str(step.get("sha256"))):
                found.append(f"step {index}: {name} needs its sha256 (of a download somebody made and checked)")
            if "sha1" in step and not re.fullmatch(r"[0-9a-f]{40}", str(step["sha1"])):
                found.append(f"step {index}: sha1 of {name} is not a hash")
            try:
                age = (today - datetime.date.fromisoformat(step.get("released"))).days
                if age < MIN_AGE_DAYS:
                    found.append(f"step {index}: {name} was released {step['released']}, {age} days before {today}: "
                                 f"releases are pinned once they are {MIN_AGE_DAYS} days old")
            except (TypeError, ValueError):
                found.append(f"step {index}: {name} must say when it was released (YYYY-MM-DD)")
        elif verb == "unpack":
            if step["unpack"] not in fetched or step["unpack"] in unpacked_files:
                found.append(f"step {index}: {step['unpack']} is unpacked once, after its fetch")
            unpacked_files.add(step["unpack"])
            strip = step.get("strip", 0)
            if isinstance(strip, bool) or not isinstance(strip, int) or not 0 <= strip <= 8:
                found.append(f"step {index}: strip is 0 to 8")
        elif verb in ("write", "chmod") and step.get("mode", "644") not in ("644", "755"):
            found.append(f"step {index}: mode is 644 or 755")
    unused = sorted(fetched - unpacked_files)
    if unused:
        found.append(f"fetched and never unpacked: {', '.join(unused)}")
    return found


def local_recipe(recipe: dict) -> dict:
    """What sandbox-ai runs of a local RECIPE, in the form its reader checks and hashes (every key written out):
    {"terms": ID or None, "vars": {...}, "steps": [...]} - the fetches without "released" (ours to check, not its)."""
    steps = []
    for step in recipe["build"]:
        if "fetch" in step:
            steps.append({key: step[key] for key in ("fetch", "url", "size", "sha256", "sha1") if key in step})
        elif "unpack" in step:
            steps.append({"unpack": step["unpack"], "to": step.get("to", "."), "strip": step.get("strip", 0)})
        elif "write" in step:
            steps.append({"write": step["write"], "text": step["text"], "mode": step.get("mode", "644")})
        elif "link" in step:
            steps.append({"link": step["link"], "to": step["to"]})
        else:
            steps.append({"chmod": step["chmod"], "mode": step["mode"]})
    return {"terms": recipe.get("terms"), "vars": dict(sorted((recipe.get("vars") or {}).items())), "steps": steps}


def local_digest(name: str, version: str, arch: str, recipe: dict) -> str:
    """The SHA-256 that names the tree of a local recipe in sandbox-ai's store (its toolchain_recipes.digest: the
    same bytes hashed): one changed URL, hash or text is another recipe."""
    document = json.dumps({"name": name, "version": version, "arch": arch, "recipe": recipe}, sort_keys=True,
                          separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(document.encode("ascii")).hexdigest()


def local_entry(ident: str, arch: str, root: Path = ROOT) -> dict:
    """The entry of toolchains.json "recipes" of the local recipe IDENT for ARCH: its manifest, the recipe, the
    SHA-256 that names it, what it downloads ("size") and what its tree takes ("unpacked")."""
    recipe = load(ident, root)
    if not is_local(recipe) or arch not in (recipe.get("arches") or []):
        raise Refused(f"{ident}: no local recipe for {arch}")
    made = local_recipe(recipe)
    return {**manifest(recipe, arch), "sha256": local_digest(recipe["name"], recipe["version"], arch, made),
            "size": sum(step["size"] for step in made["steps"] if "fetch" in step), "unpacked": recipe["unpacked"],
            "sources": [], "recipe": made}


def for_arch(value, arch: str, what: str):
    """VALUE, or its entry for ARCH when it is a map by architecture."""
    if isinstance(value, dict):
        if arch not in value:
            raise Refused(f"{what}: nothing for {arch}")
        return value[arch]
    return value


def substituted(text: str, recipe: dict, arch: str) -> str:
    values = {"prefix": f"{MOUNT}/{recipe['name']}", "arch": arch, "version": str(recipe.get("version", "")),
              **{key: str(for_arch(value, arch, f"vars.{key}")) for key, value in (recipe.get("vars") or {}).items()}}

    def replace(match):
        if match[1] not in values:
            raise Refused(f"{{{match[1]}}} in {text[:80]!r}: no such variable (vars)")
        return values[match[1]]
    return re.sub(r"\{([a-z][a-z0-9_]*)\}", replace, text)


def needs_of(recipe: dict, arch: str) -> dict:
    """RECIPE's "needs" for ARCH: {"glibc": "X.Y" or None, "libraries": [names]}; either may be a map by
    architecture."""
    needs = recipe.get("needs")
    if needs is None:
        return {"glibc": None, "libraries": []}
    if not isinstance(needs, dict) or set(needs) - {"glibc", "libraries"}:
        raise Refused("needs is {glibc, libraries}")
    floor = for_arch(needs.get("glibc"), arch, "needs.glibc")
    libraries = for_arch(needs.get("libraries", []), arch, "needs.libraries")
    if floor is not None and glibc_tuple(floor) is None:
        raise Refused(f"needs.glibc for {arch} must be a version such as 2.28 or null")
    if not isinstance(libraries, list) or not all(isinstance(value, str) and value for value in libraries):
        raise Refused(f"needs.libraries for {arch} must be a list of library names")
    return {"glibc": floor, "libraries": list(libraries)}


def min_age(name) -> int:
    """How many days old a release of the toolchain NAME must be to be pinned: 14, 0 for a name of AGE_EXEMPT."""
    return 0 if name in AGE_EXEMPT else MIN_AGE_DAYS


# What sandbox-ai takes of an entry (its sandbox/toolchains.py: LIMITS["sources"], TEXT_KEYS of at most 1000
# characters): an entry past them is left out of its catalog ("sources must be a list ...", "description must be a
# text").
ENTRY_SOURCES = 64
ENTRY_TEXT = 1000


def problems_of(recipe: dict, today: datetime.date) -> list[str]:
    """What is wrong with a toolchain.json, without a download: keys, pins of each architecture, release dates."""
    found, name = [], recipe.get("name")
    for key in ("version", "title", "description", "license", "homepage"):
        if not isinstance(recipe.get(key), str) or not recipe[key]:
            found.append(f"{key} is missing")
        elif key != "version" and len(recipe[key]) > ENTRY_TEXT:  # sandbox-ai leaves such an entry out
            found.append(f"{key} is longer than sandbox-ai takes ({len(recipe[key])} > {ENTRY_TEXT} characters)")
    watch = recipe.get("watch")
    if watch is not None and not (isinstance(watch, dict) and len(set(watch) & {"github", "pypi"}) == 1 and
                                  set(watch) <= set(WATCH) and ("sums" not in watch or "github" in watch) and
                                  all(isinstance(v, str) and WATCH[k].fullmatch(v) for k, v in watch.items())):
        found.append('watch is {"github": "OWNER/REPO"[, "sums": ASSET]} or {"pypi": "PACKAGE"}')
    arches = recipe.get("arches")
    if not isinstance(arches, list) or not arches or set(arches) - set(ARCHES):
        found.append(f"arches must be a list of {', '.join(ARCHES)}")
        arches = []
    for arch in arches:
        try:
            needs_of(recipe, arch)
        except Refused as exc:
            found.append(str(exc))
    if not isinstance(recipe.get("commands"), dict) or not recipe["commands"]:
        found.append("commands must map command names to files below the prefix")
    if is_local(recipe):  # run by sandbox-ai on the user's machine: its own, smaller set of steps
        return [f"{name}: {problem}" for problem in found + local_problems(recipe, today)]
    for key in ("local", "terms", "unpacked"):
        if key in recipe:
            found.append(f"{key} is for a recipe with \"local\": true")
    steps = recipe.get("build")
    if not isinstance(steps, list) or not steps:
        return found + ["build must be a list of steps"]
    downloads = sum(1 for step in steps if isinstance(step, dict) and "fetch" in step)
    if downloads > ENTRY_SOURCES:  # each is one of the entry's "sources"; sandbox-ai leaves such an entry out
        found.append(f"{downloads} downloads: sandbox-ai takes at most {ENTRY_SOURCES} sources an entry")
    fetched, verified, used = {}, set(), set()
    every_arch = arches
    for index, step in enumerate(steps, 1):
        verbs = [verb for verb in VERBS if isinstance(step, dict) and verb in step]
        if len(verbs) != 1:
            found.append(f"step {index}: exactly one of {', '.join(VERBS)}")
            continue
        verb = verbs[0]
        arches = every_arch
        if "arches" in step:  # a step of some architectures only (LilyPond: upstream builds Linux for x86_64 alone)
            only = step["arches"]
            if not isinstance(only, list) or not only or len(set(only)) != len(only) or \
                    not set(only) <= set(every_arch):
                found.append(f"step {index}: arches must be a list of the recipe's arches ({', '.join(every_arch)})")
                continue
            arches = [arch for arch in every_arch if arch in only]
        if verb == "fetch":
            pins = [key for key in ("sha256", "sha512", "listed", "fingerprint", "signed") if key in step]
            if len(pins) != 1:
                found.append(f"step {index}: fetch {step['fetch']} needs exactly one of sha256, sha512, listed, "
                             "fingerprint, signed")
            fetched[step["fetch"]] = step
            if pins == ["listed"]:
                listing = (step["listed"] or {}).get("in")
                if listing not in verified:
                    found.append(f"step {index}: {step['fetch']} takes its hash from {listing}, which no gpg step "
                                 "verified before")
            if pins and pins[0] in ("sha256", "sha512", "listed"):
                verified.add(step["fetch"])
            mirrors = step.get("mirrors", [])
            if "mirrors" in step and (pins not in (["sha256"], ["sha512"]) or not isinstance(mirrors, list)
                                      or not mirrors):
                found.append(f"step {index}: mirrors of {step['fetch']} are a list, for a fetch pinned by sha256 or "
                             "sha512 (what a mirror serves is held to that hash)")
                mirrors = []
            for arch in arches:
                for mirror in mirrors:
                    try:
                        where = substituted(str(for_arch(mirror, arch, f"step {index} mirror")), recipe, arch)
                    except Refused as exc:
                        found.append(str(exc))
                        continue
                    if not where.startswith("https://"):
                        found.append(f"step {index}: mirror {where} is not https")
            for arch in arches:
                try:
                    url = substituted(str(for_arch(step.get("url"), arch, f"step {index} url")), recipe, arch)
                    if not url.startswith("https://"):
                        found.append(f"step {index}: {url} is not https")
                    for key in ("sha256", "sha512"):
                        if key in step and not re.fullmatch(r"[0-9a-f]{%d}" % (64 if key == "sha256" else 128),
                                                            str(for_arch(step[key], arch, f"step {index} {key}"))):
                            found.append(f"step {index}: {key} for {arch} is not a hash")
                except Refused as exc:
                    found.append(str(exc))
            released = step.get("released")
            if released is not None:
                try:
                    age = (today - datetime.date.fromisoformat(released)).days
                    if min_age(name) and age < min_age(name):  # (an exempt name's release: any day)
                        found.append(f"step {index}: {step['fetch']} was released {released}, {age} days before "
                                     f"{today}: releases are pinned once they are {min_age(name)} days old")
                except (TypeError, ValueError):
                    found.append(f"step {index}: released must be YYYY-MM-DD")
        elif verb == "gpg":
            for key in ("gpg", "signature", "keys"):
                if step.get(key) not in fetched:
                    found.append(f"step {index}: gpg {key} {step.get(key)!r} was not fetched before")
            for key in ("gpg", "signature"):
                if step.get(key) in fetched and "signed" not in fetched[step[key]] and key == "signature":
                    found.append(f"step {index}: the signature {step[key]} is not a fetch marked signed")
            keys = fetched.get(step.get("keys"), {})
            if not ({"sha256", "sha512", "fingerprint"} & set(keys)) and not step.get("fingerprints"):
                found.append(f"step {index}: the keys {step.get('keys')} are pinned neither by a hash nor by "
                             "fingerprints")
            verified.add(step.get("gpg"))
        elif verb in ("unpack", "copy"):
            used.add(step[verb])
            if step[verb] not in verified:
                found.append(f"step {index}: {step[verb]} is used before a hash or a signature vouched for it")
        elif verb == "replace":
            if not all(isinstance(step.get(key), str) and step[key] for key in ("replace", "line")) or \
                    not isinstance(step.get("with"), str) or "\n" in step["line"] + step["with"]:
                found.append(f"step {index}: replace PATH needs \"line\" (how the lines begin) and \"with\" (one line)")
    arches = every_arch
    packages = recipe.get("smoke_apt", [])
    if not isinstance(packages, list) or not all(isinstance(value, str) and APT_PACKAGE.fullmatch(value)
                                                 for value in packages):
        found.append("smoke_apt must be a list of Debian package names")
    if not any(isinstance(step, dict) and step.get("released") for step in steps):
        found.append("no fetch step says when its release was made (released)")
    named = {value for step in steps if isinstance(step, dict)
             for value in (step.get("gpg"), step.get("signature"), step.get("keys"),
                           (step.get("listed") or {}).get("in") if isinstance(step.get("listed"), dict) else None)}
    unused = sorted(set(fetched) - used - named)
    if unused:
        found.append(f"fetched and never used: {', '.join(unused)}")
    unsigned = sorted(name_ for name_, step in fetched.items() if "signed" in step and name_ not in named)
    if unsigned:
        found.append(f"marked signed, but no gpg step verifies: {', '.join(unsigned)}")
    return [f"{name}: {problem}" for problem in found]


# --- downloads and signatures ----------------------------------------------------------------------------------


#: A download is tried this many times in all (CI run 49492720032, 2026-12-15: repo1.maven.org answered the Apache Maven
#: tarball of jdk@17 and jdk@11 with 429 at once: a rate limit of Maven Central for the runners).
DOWNLOAD_ATTEMPTS = 6
#: The first wait without a Retry-After, in seconds; it doubles per attempt (5, 10, 20, 40, 80).
DOWNLOAD_BACKOFF = 5.0
#: No wait is longer: a server that wants more is not waited for (the job's own limit is 90 minutes).
DOWNLOAD_WAIT_MAX = 300.0
#: Up to this much of a wait is added at random, so the many jobs of a matrix that were told the same do not come back
#: in the same second.
DOWNLOAD_JITTER = 0.2
#: The answers of a server that is busy or limiting; any other (404, 403, ...) is final.
RETRY_STATUS = frozenset({408, 429, 500, 502, 503, 504})
USER_AGENT = "sandbox-ai-mcp-toolchains (https://github.com/c0decave/sandbox-ai-mcp)"


def transient(error: BaseException) -> bool:
    """Whether a failed download is worth another try: a busy or limiting server, a dropped or timed out connection, a
    body that stopped half-way. Never a refused certificate, a 404 or a policy refusal of ours."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code in RETRY_STATUS
    if isinstance(error, urllib.error.URLError):
        return transient(error.reason) if isinstance(error.reason, BaseException) else True
    if isinstance(error, ssl.SSLCertVerificationError):
        return False
    return isinstance(error, (TimeoutError, ConnectionError, ssl.SSLError, http.client.HTTPException))


def retry_after(error: BaseException, now) -> float | None:
    """The seconds the server's Retry-After asks for (a number, or a date), None when it asks for none."""
    value = error.headers.get("Retry-After") if isinstance(error, urllib.error.HTTPError) and error.headers else None
    if not value:
        return None
    value = value.strip()
    if re.fullmatch(r"\d+", value):
        return float(value)
    try:
        date = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=datetime.timezone.utc)
    return max((date - now()).total_seconds(), 0.0)


def wait_before(attempt: int, error: BaseException, now) -> float:
    """The seconds to wait after the failed ATTEMPT (1, 2, ...): what the server asked for, else the doubling backoff;
    never more than DOWNLOAD_WAIT_MAX, a little longer at random."""
    asked = retry_after(error, now)
    wait = asked if asked is not None else DOWNLOAD_BACKOFF * 2 ** (attempt - 1)
    return min(max(wait, 1.0) * (1 + DOWNLOAD_JITTER * random.random()), DOWNLOAD_WAIT_MAX)


def download(url: str, target: Path, opener=None, pause=None, now=None) -> None:
    """URL into TARGET. A busy or limiting server (429, 5xx), a dropped connection or a body that stops half-way is
    tried again, DOWNLOAD_ATTEMPTS times in all, after the server's Retry-After or a doubling backoff; the file starts
    over each time and is gone when the last attempt failed. The pinned hash is checked by the caller, as ever."""
    opener = opener or (lambda u: urllib.request.urlopen(  # noqa: S310 - https only (checked)
        urllib.request.Request(u, headers={"User-Agent": USER_AGENT}), timeout=300))
    pause = pause or time.sleep
    now = now or (lambda: datetime.datetime.now(datetime.timezone.utc))
    if not url.startswith("https://"):
        raise Refused(f"{url}: not https")
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            size = 0
            with opener(url) as source, open(target, "wb") as out:
                while True:
                    chunk = source.read(1 << 20)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > DOWNLOAD_LIMIT:
                        raise Refused(f"{url}: larger than {DOWNLOAD_LIMIT >> 30} GiB")
                    out.write(chunk)
            return
        except Exception as error:
            target.unlink(missing_ok=True)
            if not transient(error):
                raise
            what = f"HTTP {error.code} {error.reason}".strip() if isinstance(error, urllib.error.HTTPError) \
                else f"{type(error).__name__}: {error}"
            if attempt == DOWNLOAD_ATTEMPTS:
                raise Refused(f"{url}: {what}, still after {DOWNLOAD_ATTEMPTS} attempts") from None
            wait = wait_before(attempt, error, now)
            print(f"{url}: {what}; attempt {attempt} of {DOWNLOAD_ATTEMPTS}, trying again in {wait:.0f} s",
                  file=sys.stderr, flush=True)
            pause(wait)


def digest(path: Path, kind: str = "sha256") -> str:
    found = hashlib.new(kind)
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            found.update(chunk)
    return found.hexdigest()


def listed_hash(listing: Path, name: str) -> str:
    """The SHA-256 a checksum file (lines "HEX  NAME") lists for NAME."""
    for line in listing.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            return parts[0]
    raise Refused(f"{listing.name} lists no SHA-256 for {name}")


def gpg_fingerprints(key_file: Path, run=subprocess.run) -> list[str]:
    """The primary fingerprints of the keys KEY_FILE holds; Refused, with what gpg said, when it lists none. In a
    home of its own, as gpg_verify: never the user's keyring, and no first start of a home (gpg 2.4 makes a new
    ~/.gnupg use keyboxd; CI run 45032125924 listed no key of the Rust release key file there)."""
    with tempfile.TemporaryDirectory() as home:
        os.chmod(home, 0o700)
        result = run(["gpg", "--batch", "--no-options", "--homedir", home, "--show-keys", "--with-colons",
                      str(key_file)], capture_output=True, text=True)
    primary, found = False, []
    for line in result.stdout.splitlines():
        fields = line.split(":")
        if fields[0] == "pub":
            primary = True
        elif fields[0] == "fpr" and primary and len(fields) > 9:
            found.append(fields[9])
            primary = False
    if not found:
        said = " | ".join(line.strip() for line in (result.stderr or "").splitlines()[-4:] if line.strip())
        raise Refused(f"{key_file.name}: gpg lists no key in it (exit {result.returncode}"
                      f"{': ' + said[:300] if said else ''}; {key_file.stat().st_size} bytes, "
                      f"begins {key_file.read_bytes()[:40]!r})")
    return found


def gpg_verify(data: Path, signature: Path, keys: Path, fingerprints=(), run=subprocess.run) -> str:
    """The fingerprint of the key of KEYS whose good signature SIGNATURE is over DATA; Refused otherwise."""
    with tempfile.TemporaryDirectory() as home:
        os.chmod(home, 0o700)
        base = ["gpg", "--batch", "--no-options", "--homedir", home]
        if keys.name.endswith(".kbx"):
            base += ["--no-default-keyring", "--keyring", str(keys)]
        elif run([*base, "--import", str(keys)], capture_output=True).returncode != 0:
            raise Refused(f"gpg could not import {keys.name}")
        result = run([*base, "--status-fd", "1", "--verify", str(signature), str(data)], capture_output=True,
                     text=True)
    valid = [line.split() for line in result.stdout.splitlines() if line.startswith("[GNUPG:] VALIDSIG ")]
    if result.returncode != 0 or not valid:
        raise Refused(f"{data.name}: no good signature in {signature.name} by a key of {keys.name}")
    signer = valid[0][-1]  # the primary key's fingerprint
    wanted = {value.replace(" ", "").upper() for value in fingerprints}
    if wanted and signer.upper() not in wanted:
        raise Refused(f"{data.name}: signed by {signer}, not by one of {', '.join(sorted(wanted))}")
    return signer


# --- unpacking without trusting the archive ---------------------------------------------------------------------


def safe_relative(name: str, strip: int = 0):
    """NAME of an archive member as path parts below the target (after STRIP leading parts), or None: nothing left."""
    parts = [part for part in PurePosixPath(str(name).replace("\\", "/").lstrip("/")).parts if part not in ("", ".")]
    if any(part == ".." or "\0" in part for part in parts):
        raise Refused(f"archive member {name!r} leaves the tree")
    parts = parts[strip:]
    return parts or None


def target_of(top: Path, parts) -> Path:
    """TOP/PARTS with every folder on the way a real folder of TOP (never through a link the archive made)."""
    current = top
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink() or (current.exists() and not current.is_dir()):
            raise Refused(f"archive member {'/'.join(parts)} lies below {current.relative_to(top)}, which is no folder")
        current.mkdir(exist_ok=True)
    return current / parts[-1]


def link_inside(top: Path, path: Path, target: str) -> None:
    """A symbolic link PATH -> TARGET, refused when TARGET is absolute or leads out of TOP."""
    if target.startswith("/"):
        raise Refused(f"{path.relative_to(top)}: an absolute link ({target}) is not taken")
    resolved = os.path.normpath(os.path.join(os.path.dirname(path.relative_to(top).as_posix()), target))
    if resolved == ".." or resolved.startswith("../"):
        raise Refused(f"{path.relative_to(top)}: its link target {target} leaves the tree")
    if path.is_symlink() or path.exists():
        if path.is_dir() and not path.is_symlink():
            raise Refused(f"{path.relative_to(top)}: a link where a folder is")
        path.unlink()
    os.symlink(target, path)


def wanted(parts, only) -> bool:
    joined = "/".join(parts)
    return not only or any(joined == prefix.rstrip("/") or joined.startswith(prefix.rstrip("/") + "/")
                           for prefix in only)


def write_member(path: Path, source, mode: int, name: str = "") -> None:
    if path.is_symlink() or path.is_dir():
        if path.is_dir() and not path.is_symlink():
            raise Refused(f"archive member {name or path.name}: a file where a folder is")
        path.unlink()
    with open(path, "wb") as out:
        shutil.copyfileobj(source, out)
    os.chmod(path, 0o755 if mode & 0o111 else 0o644)  # no set-user-ID, set-group-ID or world-writable bit


def unpack(archive: Path, top: Path, strip: int = 0, only=()) -> None:
    """ARCHIVE (tar, any compression; or zip) into TOP, without trusting it."""
    top.mkdir(parents=True, exist_ok=True)
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as source:
            for info in source.infolist():
                parts = safe_relative(info.filename, strip)
                if parts is None or not wanted(parts, only):
                    continue
                mode = (info.external_attr >> 16) & 0o7777
                kind = (info.external_attr >> 16) & 0o170000
                path = target_of(top, parts)
                if info.is_dir():
                    path.mkdir(exist_ok=True)
                elif kind == stat.S_IFLNK:
                    link_inside(top, path, source.read(info).decode())
                else:
                    with source.open(info) as stream:
                        write_member(path, stream, mode, info.filename)
        return
    with open(archive, "rb") as stream:
        seven_zip = stream.read(len(SEVEN_ZIP)) == SEVEN_ZIP
    with tar_of(archive, seven_zip) as source:
        for member in source:
            parts = safe_relative(member.name, strip)
            if parts is None or not wanted(parts, only):
                continue
            path = target_of(top, parts)
            if member.isdir():
                if path.is_symlink() or (path.exists() and not path.is_dir()):
                    raise Refused(f"archive member {member.name}: a folder where something else is")
                path.mkdir(exist_ok=True)
            elif member.isfile():
                write_member(path, source.extractfile(member), member.mode, member.name)
            elif member.issym():
                link_inside(top, path, member.linkname)
            elif member.islnk():
                other = safe_relative(member.linkname, strip)
                origin = target_of(top, other) if other else None
                if origin is None or origin.is_symlink() or not origin.is_file():
                    raise Refused(f"archive member {member.name}: a hard link to {member.linkname}, no file of it")
                if path.exists() or path.is_symlink():
                    path.unlink()
                shutil.copyfile(origin, path)
                os.chmod(path, stat.S_IMODE(origin.stat().st_mode))
            # devices, FIFOs and anything else are left out


@contextlib.contextmanager
def tar_of(archive: Path, seven_zip: bool = False, run=subprocess.Popen):
    """ARCHIVE as a tarfile to read member by member. A 7z archive goes through bsdtar (libarchive), which decodes
    it and writes a tar stream to a pipe: it writes no file, and what it decoded is unpacked like any tar."""
    if not seven_zip:
        with tarfile.open(archive, mode="r:*") as source:
            yield source
        return
    bsdtar = shutil.which("bsdtar")
    if not bsdtar:
        raise Refused(f"{archive.name} is a 7z archive: bsdtar (libarchive-tools) is needed to read it")
    process = run([bsdtar, "-c", "-f", "-", "--format", "pax", f"@{archive}"], stdin=subprocess.DEVNULL,
                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        with tarfile.open(fileobj=process.stdout, mode="r|") as source:
            yield source
            for _ in source:  # (to the end of the stream: bsdtar's status then says whether it read everything)
                pass
    except tarfile.TarError as exc:
        process.kill()
        raise Refused(f"{archive.name}: bsdtar could not read it "
                      f"({process.stderr.read().decode('utf-8', 'replace').strip()[-300:] or exc})") from None
    finally:
        process.stdout.close()
        errors = process.stderr.read().decode("utf-8", "replace").strip()
        process.stderr.close()
        status = process.wait()
    if status != 0:
        raise Refused(f"{archive.name}: bsdtar could not read it ({errors[-300:] or status})")


def inside(tree: Path, value: str) -> Path:
    parts = safe_relative(value)
    if parts is None or str(value).startswith("/"):
        raise Refused(f"{value!r} is no path below the prefix")
    return tree.joinpath(*parts)


def merge(source: Path, target: Path) -> None:
    """The content of the folder SOURCE lifted into TARGET (folders joined, files moved), SOURCE removed."""
    for entry in sorted(source.iterdir()):
        to = target / entry.name
        if entry.is_dir() and not entry.is_symlink():
            to.mkdir(exist_ok=True)
            merge(entry, to)
        else:
            if to.exists() or to.is_symlink():
                to.unlink()
            entry.rename(to)
    source.rmdir()


# --- the steps -------------------------------------------------------------------------------------------------


def run_steps(recipe: dict, arch: str, tree: Path, downloads: Path, opener=None, gpg=subprocess.run) -> list[dict]:
    """The build steps of RECIPE for ARCH into TREE; the sources ({url, sha256[, signature]}) of its downloads."""
    sources, verified, files = {}, set(), {}
    tree.mkdir(parents=True, exist_ok=True)
    downloads.mkdir(parents=True, exist_ok=True)

    def text(value):
        return substituted(str(for_arch(value, arch, "a step")), recipe, arch)

    def fetched(name):
        if name not in files:
            raise Refused(f"{name} was not fetched")
        return files[name]

    for index, step in enumerate(recipe["build"], 1):
        if arch not in step.get("arches", [arch]):  # a step of the other architecture only
            continue
        if "fetch" in step:
            name, url, signed_by = step["fetch"], text(step["url"]), None
            if "/" in name or name.startswith("."):
                raise Refused(f"step {index}: {name!r} is no file name")
            path = downloads / name
            pinned = next((kind for kind in ("sha256", "sha512") if kind in step), None)
            if path.is_file() and pinned and digest(path, pinned) != text(step[pinned]):
                path.unlink()  # a kept download of another release (--downloads): fetched again
            if not path.is_file():
                # MIRRORS: the same file elsewhere (a hash-pinned fetch only): tried in turn when URL is refused after
                # its attempts (Maven Central's 429 for the runners); whatever answers is held to the pin below.
                refusals = []
                for where in [url, *(text(mirror) for mirror in step.get("mirrors", ()))]:
                    print(f"fetch {where}", flush=True)
                    try:
                        download(where, path, opener)
                    except Refused as exc:
                        refusals.append(str(exc))
                        continue
                    url = where
                    break
                else:
                    raise Refused("; ".join(refusals))
            files[name] = path
            found = digest(path)
            if "sha256" in step or "sha512" in step:
                kind = "sha256" if "sha256" in step else "sha512"
                if digest(path, kind) != text(step[kind]):
                    raise Refused(f"{url}: {kind} {digest(path, kind)}, pinned is {text(step[kind])}: not used")
                verified.add(name)
            elif "listed" in step:
                listing = step["listed"]["in"]
                if listing not in verified:
                    raise Refused(f"step {index}: {listing} was not verified: its hashes are not taken")
                if found != listed_hash(fetched(listing), text(step["listed"]["as"])):
                    raise Refused(f"{url}: SHA-256 {found} is not the one {listing} lists: not used")
                verified.add(name)
                signed_by = sources[listing].get("signature")  # the listing's signature vouches for this file
            elif "fingerprint" in step:
                have = gpg_fingerprints(path, gpg)
                want = text(step["fingerprint"]).replace(" ", "").upper()
                if [value.upper() for value in have] != [want]:
                    raise Refused(f"{url}: holds the keys {', '.join(have) or 'none'}, pinned is {want}: not used")
            sources[name] = {"url": url, "sha256": found, **({"signature": signed_by} if signed_by else {})}
        elif "gpg" in step:
            signer = gpg_verify(fetched(step["gpg"]), fetched(step["signature"]), fetched(step["keys"]),
                                [text(value) for value in step.get("fingerprints", [])], gpg)
            verified.add(step["gpg"])
            sources[step["gpg"]]["signature"] = f"OpenPGP {signer}"
            print(f"gpg: {step['gpg']} is signed by {signer}", flush=True)
        elif "unpack" in step:
            name = step["unpack"]
            if name not in verified:
                raise Refused(f"step {index}: {name} is unpacked before a hash or a signature vouched for it")
            target = inside(tree, text(step["to"])) if step.get("to", ".") != "." else tree
            if step.get("merge"):
                with tempfile.TemporaryDirectory(dir=tree.parent) as work:
                    unpack(fetched(name), Path(work), int(step.get("strip", 0)))
                    target.mkdir(parents=True, exist_ok=True)
                    for folder in step["merge"]:
                        part = inside(Path(work), text(folder))
                        if not part.is_dir():
                            raise Refused(f"step {index}: {name} has no folder {text(folder)}")
                        merge(part, target)
            else:
                unpack(fetched(name), target, int(step.get("strip", 0)), [text(v) for v in step.get("only", [])])
        elif "copy" in step:
            name = step["copy"]
            if name not in verified:
                raise Refused(f"step {index}: {name} is copied before a hash or a signature vouched for it")
            path = inside(tree, text(step["to"]))
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_symlink() or path.is_dir():
                raise Refused(f"step {index}: {text(step['to'])} is a folder or a link")
            shutil.copyfile(fetched(name), path)
            os.chmod(path, 0o755 if step.get("mode") == "755" else 0o644)
        elif "replace" in step:
            path = inside(tree, text(step["replace"]))
            if path.is_symlink() or not path.is_file():
                raise Refused(f"step {index}: {text(step['replace'])} is no file of the tree")
            start, lines = text(step["line"]), path.read_text(encoding="utf-8").splitlines(keepends=True)
            if not any(line.startswith(start) for line in lines):
                raise Refused(f"step {index}: {text(step['replace'])} has no line that begins with {start!r}")
            path.write_text("".join(text(step["with"]) + "\n" if line.startswith(start) else line for line in lines),
                            encoding="utf-8")
        elif "write" in step:
            path = inside(tree, text(step["write"]))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text(step["text"]), encoding="utf-8")
            os.chmod(path, 0o755 if step.get("mode", "644") == "755" else 0o644)
        elif "link" in step:
            path = inside(tree, text(step["link"]))
            path.parent.mkdir(parents=True, exist_ok=True)
            link_inside(tree, path, text(step["to"]))
        elif "move" in step:
            target = inside(tree, text(step["to"]))
            target.parent.mkdir(parents=True, exist_ok=True)
            inside(tree, text(step["move"])).rename(target)
        elif "remove" in step:
            for pattern in step["remove"]:
                safe_relative(text(pattern))
                for path in sorted(tree.glob(text(pattern)), reverse=True):
                    if path.is_dir() and not path.is_symlink():
                        shutil.rmtree(path)
                    else:
                        path.unlink()
        elif "chmod" in step:
            os.chmod(inside(tree, text(step["chmod"])), 0o755 if step.get("mode") == "755" else 0o644)
        else:
            raise Refused(f"step {index}: none of {', '.join(VERBS)}")
    return [sources[name] for name in sources if name in verified]


# --- what the tree needs: its ELF files ---------------------------------------------------------------------------


def elf_facts(data: bytes, machine: int):
    """{"needed": [library names], "glibc": (major, minor) or None, "static": bool} of the ELF program or library
    DATA of MACHINE (64-bit, little-endian); None for anything else (a script, test data of another machine)."""
    if len(data) < 64 or data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        return None
    kind, arch = struct.unpack_from("<HH", data, 16)
    if kind not in (2, 3) or arch != machine:
        return None
    phoff, = struct.unpack_from("<Q", data, 32)
    phentsize, phnum = struct.unpack_from("<HH", data, 54)
    loads, dynamic = [], None
    for index in range(min(phnum, 256)):
        offset = phoff + index * phentsize
        if offset + 56 > len(data):
            return None
        ptype, _, poffset, vaddr, _, filesz = struct.unpack_from("<IIQQQQ", data, offset)
        if ptype == 1:
            loads.append((vaddr, poffset, filesz))
        elif ptype == 2:
            dynamic = (poffset, filesz)
    if dynamic is None:
        return {"needed": [], "glibc": None, "static": True}

    def at(address):
        for vaddr, poffset, filesz in loads:
            if vaddr <= address < vaddr + filesz:
                return poffset + address - vaddr
        return None
    entries = {}
    needed_offsets = []
    for offset in range(dynamic[0], min(dynamic[0] + dynamic[1], len(data) - 15), 16):
        tag, value = struct.unpack_from("<qQ", data, offset)
        if tag == 0:
            break
        if tag == 1:
            needed_offsets.append(value)
        else:
            entries[tag] = value
    strtab = at(entries.get(5, 0)) if 5 in entries else None

    def string(offset):
        if strtab is None or strtab + offset >= len(data):
            return ""
        end = data.find(b"\0", strtab + offset, strtab + offset + 256)
        return data[strtab + offset:end].decode("utf-8", "replace") if end >= 0 else ""
    needed = [string(offset) for offset in needed_offsets]
    newest = None
    position = at(entries[0x6ffffffe]) if 0x6ffffffe in entries else None  # DT_VERNEED
    for _ in range(min(entries.get(0x6fffffff, 0), 64)):  # DT_VERNEEDNUM
        if position is None or position + 16 > len(data):
            break
        _, count, _, aux, following = struct.unpack_from("<HHIII", data, position)
        entry = position + aux
        for _ in range(min(count, 256)):
            if entry + 16 > len(data):
                break
            _, _, _, name, next_aux = struct.unpack_from("<IHHII", data, entry)
            match = re.fullmatch(r"GLIBC_([0-9]+)\.([0-9]+)(?:\.[0-9]+)?", string(name))
            if match:
                newest = max(newest or (0, 0), (int(match[1]), int(match[2])))
            if not next_aux:
                break
            entry += next_aux
        if not following:
            break
        position += following
    return {"needed": [name for name in needed if name], "glibc": newest, "static": False}


def glibc_tuple(value):
    match = re.fullmatch(r"([0-9]{1,2})\.([0-9]{1,3})", value) if isinstance(value, str) else None
    return (int(match[1]), int(match[2])) if match else None


def measured(tree: Path, arch: str, optional=()) -> dict:
    """What the ELF files of TREE need: {"glibc": "2.28" or None, "libraries": [names not in the tree and not
    glibc's], "by": {library or "glibc X.Y": [files]}, "optional": the same of the files matching OPTIONAL}."""
    provided, facts = set(), {}
    for path in sorted(tree.rglob("*")):
        if path.is_symlink() or not path.is_file():
            if path.is_symlink():
                provided.add(path.name)
            continue
        provided.add(path.name)
        relative = path.relative_to(tree).as_posix()
        with open(path, "rb") as stream:
            head = stream.read(4)
            if head != b"\x7fELF":
                continue
            found = elf_facts(head + stream.read(), ELF_MACHINES[arch])
        if found is not None:
            facts[relative] = found
    result = {"glibc": None, "libraries": set(), "by": {}, "optional": {"glibc": None, "libraries": set()}}
    for relative, found in facts.items():
        part = result["optional"] if any(fnmatch.fnmatch(relative, pattern) for pattern in optional) else result
        if found["glibc"] and (part["glibc"] is None or found["glibc"] > part["glibc"]):
            part["glibc"] = found["glibc"]
            if part is result:
                result["by"] = {key: value for key, value in result["by"].items() if not key.startswith("glibc ")}
                result["by"]["glibc %d.%d" % found["glibc"]] = [relative]
        for library in found["needed"]:
            if library.startswith("$ORIGIN/"):  # named by its place beside the program: a file of the tree
                library = os.path.basename(library)
            if library not in provided and library not in GLIBC_LIBRARIES:
                part["libraries"].add(library)
                if part is result:
                    result["by"].setdefault(library, []).append(relative)
    for part in (result, result["optional"]):
        part["glibc"] = "%d.%d" % part["glibc"] if part["glibc"] else None
        part["libraries"] = sorted(part["libraries"])
    result["by"] = {key: value[:5] for key, value in sorted(result["by"].items())}
    return result


def needs_problems(recipe: dict, found: dict, arch: str) -> list[str]:
    """Where the tree of ARCH needs more than its manifest says (needs: glibc floor, libraries)."""
    needs = needs_of(recipe, arch)
    problems = []
    floor, have = glibc_tuple(needs.get("glibc")), glibc_tuple(found["glibc"])
    if have and (floor is None or have > floor):
        files = ", ".join(found["by"].get("glibc " + found["glibc"], []))
        problems.append(f"its programs need glibc {found['glibc']} ({files}), needs.glibc says {needs.get('glibc')}")
    for library in found["libraries"]:
        if library not in (needs.get("libraries") or []):
            problems.append(f"{library} is needed by {', '.join(found['by'].get(library, []))}: neither in the tree "
                            "nor in needs.libraries (or list these files as optional)")
    return problems


# --- the archive -----------------------------------------------------------------------------------------------


def python_path_problems(recipe: dict, tree: Path) -> list[str]:
    """What is wrong with the folder a toolchain puts on Python's module path (env PYTHONPATH={prefix}/FOLDER, which
    sandbox-ai takes only so): it must be a folder of the tree, and nothing in it may be named as a module of
    Python's standard library, sitecustomize or usercustomize - every Python process of the sandbox would load it
    instead of its own."""
    value = (recipe.get("env") or {}).get("PYTHONPATH")
    if value is None:
        return []
    if not re.fullmatch(r"\{prefix\}(?:/[A-Za-z0-9_+@-][A-Za-z0-9._+@-]*)+", value):
        return [f"env PYTHONPATH is {value!r}: only one folder of the toolchain's own tree ({{prefix}}/FOLDER)"]
    folder = tree / value[len("{prefix}/"):]
    if folder.is_symlink() or not folder.is_dir():
        return [f"env PYTHONPATH names {value}, which is no folder of the tree"]
    standard = getattr(sys, "stdlib_module_names", frozenset({"os", "sys", "site", "json", "re", "io", "abc", "ssl",
                                                              "types", "typing", "codecs", "encodings",
                                                              "importlib", "collections", "subprocess"}))
    shadows = sorted(entry.name for entry in folder.iterdir()
                     if entry.name.split(".")[0] in standard or entry.name.split(".")[0] in ("sitecustomize",
                                                                                              "usercustomize"))
    return [f"{value} holds {', '.join(shadows[:5])}: a module of that name is Python's own (or runs at every "
            "start of Python)"] if shadows else []


def tree_size(tree: Path) -> int:
    return sum(path.lstat().st_size for path in tree.rglob("*") if path.is_file() and not path.is_symlink())


def pack(tree: Path, archive: Path) -> None:
    """TREE as ARCHIVE (tar.xz): its files by name, without owners or times of this machine, no special bits."""
    def clean(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mtime = 0
        if info.isdir() or (info.isfile() and info.mode & 0o111):
            info.mode = 0o755
        elif info.isfile():
            info.mode = 0o644
        return info
    xz = shutil.which("xz")
    if xz:  # every core (the trees are large); the bytes are pinned by the SHA-256 this build writes
        with open(archive, "wb") as raw:
            process = subprocess.Popen([xz, "-T0", "-6", "-c"], stdin=subprocess.PIPE, stdout=raw)
            with tarfile.open(fileobj=process.stdin, mode="w|") as out:
                for path in sorted(tree.rglob("*")):
                    out.add(path, arcname=path.relative_to(tree).as_posix(), recursive=False, filter=clean)
            process.stdin.close()
            if process.wait() != 0:
                raise Refused("xz failed")
        return
    with lzma.open(archive, "wb", preset=6) as raw, tarfile.open(fileobj=raw, mode="w|") as out:
        for path in sorted(tree.rglob("*")):
            out.add(path, arcname=path.relative_to(tree).as_posix(), recursive=False, filter=clean)


def manifest(recipe: dict, arch: str) -> dict:
    """The catalog entry's own part of RECIPE for ARCH (what sandbox-ai's toolchains.validated reads)."""
    entry = {key: recipe[key] for key in MANIFEST_KEYS if key in recipe}
    entry["arch"] = arch
    # (env keeps its "{prefix}": sandbox-ai puts the mount point in)
    entry["needs"] = needs_of(recipe, arch)
    return entry


def build(ident: str, arch: str, out: Path, downloads: Path | None = None, today: datetime.date | None = None,
          root: Path = ROOT, opener=None, gpg=subprocess.run) -> dict:
    """The recipe IDENT (NAME or NAME@LINE) for ARCH: OUT/toolchain-IDENT-ARCH.tar.xz and .json."""
    recipe = load(ident, root)
    name = recipe["name"]
    if is_local(recipe):
        raise Refused(f"{name} is built on the user's machine (\"local\": its tools may not be passed on): there is "
                      "no archive to build here; toolchains.json publishes its recipe (scripts/make_toolchains.py)")
    today = today or datetime.date.today()
    problems = problems_of(recipe, today)
    if arch not in (recipe.get("arches") or []):
        problems.append(f"{name}: not built for {arch} (arches)")
    if problems:
        raise Refused("; ".join(problems))
    out.mkdir(parents=True, exist_ok=True)
    tree = out / f"tree-{ident}-{arch}"
    if tree.exists():
        shutil.rmtree(tree)
    sources = run_steps(recipe, arch, tree, downloads or out / "downloads", opener, gpg)
    missing = [path for path in recipe["commands"].values() if not (tree / path).is_file()]
    if missing:
        raise Refused(f"{name}: the tree has no {missing[0]}, which the manifest names as a command")
    not_runnable = [path for path in recipe["commands"].values() if not os.access(tree / path, os.X_OK)]
    if not_runnable:
        raise Refused(f"{name}: {not_runnable[0]} is not executable")
    found = measured(tree, arch, recipe.get("optional") or [])
    problems = needs_problems(recipe, found, arch) + python_path_problems(recipe, tree)
    if problems:
        raise Refused(f"{name}: " + "; ".join(problems))
    archive = out / f"toolchain-{ident}-{arch}.tar.xz"
    pack(tree, archive)
    sha = digest(archive)
    # The release is named after the archive's hash, its asset after the name alone: one URL scheme for every version.
    entry = {**manifest(recipe, arch),
             "url": f"{RELEASES}/toolchain-{name}-{arch}-{sha[:12]}/toolchain-{name}-{arch}.tar.xz", "sha256": sha,
             "size": archive.stat().st_size, "unpacked": tree_size(tree), "sources": sources}
    meta = {"entry": entry, "measured": {key: found[key] for key in ("glibc", "libraries", "optional")},
            "smoke": recipe.get("smoke") or [], "smoke_apt": recipe.get("smoke_apt") or []}
    (out / f"toolchain-{ident}-{arch}.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def requires(ident: str, root: Path = ROOT) -> list[str]:
    """The IDs of what the recipe IDENT requires, directly or not, each before what needs it: always their newest."""
    order = []

    def visit(current, seen):
        for other in load(current, root).get("requires", []):
            if other in seen:
                raise Refused(f"{current} and {other} require each other")
            if other not in order:
                visit(other, (*seen, other))
                order.append(other)
    visit(ident, (split_id(ident)[0],))
    return order


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build")
    builder.add_argument("name", metavar="ID")
    builder.add_argument("--arch", choices=ARCHES, required=True)
    builder.add_argument("--out", type=Path, required=True)
    builder.add_argument("--downloads", type=Path)
    builder.add_argument("--date", help="today, for the 14-day rule (default: today)")
    builder.add_argument("--root", type=Path, default=ROOT)
    checker = commands.add_parser("check")
    checker.add_argument("names", nargs="*", metavar="ID")
    checker.add_argument("--date")
    checker.add_argument("--root", type=Path, default=ROOT)
    lister = commands.add_parser("ids")
    lister.add_argument("--root", type=Path, default=ROOT)
    lister.add_argument("--built", action="store_true", help="only those built here (not the local recipes)")
    needer = commands.add_parser("requires")
    needer.add_argument("name", metavar="ID")
    needer.add_argument("--root", type=Path, default=ROOT)
    opts = parser.parse_args(argv)
    today = datetime.date.fromisoformat(opts.date) if getattr(opts, "date", None) else datetime.date.today()
    try:
        if opts.command == "ids":
            print("\n".join(built_ids(opts.root) if opts.built else recipe_ids(opts.root)))
            return 0
        if opts.command == "requires":
            print(" ".join(requires(opts.name, opts.root)))
            return 0
        if opts.command == "build":
            meta = build(opts.name, opts.arch, opts.out, opts.downloads, today, opts.root)
            print(json.dumps({key: meta["entry"][key] for key in ("name", "version", "arch", "sha256", "size",
                                                                  "unpacked")} | {"measured": meta["measured"]},
                             indent=2))
            return 0
        names = opts.names or recipe_ids(opts.root)
        problems = [] if opts.names else versions_problems(opts.root)
        for name in names:
            problems += [problem.replace(f"{split_id(name)[0]}: ", f"{name}: ", 1)
                         for problem in problems_of(load(name, opts.root), today)]
        for problem in problems:
            print(problem, file=sys.stderr)
        print(f"{len(names)} recipes, {len(problems)} problems")
        return 1 if problems else 0
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
