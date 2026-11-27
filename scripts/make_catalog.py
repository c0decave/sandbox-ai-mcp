#!/usr/bin/env python3
"""Write catalog.json - an MCP catalog for sandbox-ai and axross - from the servers' metadata and image digests.

Each ``servers/<name>/server.json`` is one catalog entry without its digest. The digests
come from ``digests.json`` (``{"images": {"<name>": "sha256:..." | null}}``), which the
digests of a CI run update (``--ci-digests``: the ``digest-<name>.json`` files the build
workflow uploads, or a folder of them). Image references in the catalog are always
``image`` + ``digest``; an entry whose image has no digest yet is written *without* one,
the catalog says ``"state": "pending-digests"``, and axross refuses that entry
("digest: sha256:<64 hex digits> (an image is pinned)") - no digest is ever invented.

    scripts/make_catalog.py                       # write catalog.json from digests.json
    scripts/make_catalog.py --ci-digests DIR --write-digests   # take a CI run's digests
    scripts/make_catalog.py --ci-digests DIR --only NAME... --write-digests   # only the servers that passed
    scripts/make_catalog.py --check               # catalog.json up to date and pinned?
    scripts/make_catalog.py --check --allow-pending --axross /path/to/axross
    scripts/make_catalog.py --check --allow-pending --sandbox-ai /path/to/sandbox-ai

rootfs.json beside it has the Bubblewrap form of each published server (the ``rootfs-<name>.json``
files the build workflow uploads, kept in digests.json's ``"rootfs"``): the archive's URL and SHA-256,
built from the very image digest the catalog pins, and what runs it; and ``"limits"``: what a server
needs beyond sandbox-ai's defaults (memory, pids, cpus, tmp - the size of its /tmp), taken from the fields of
its ``servers/<name>/smoke.json``, which its smoke runs use, so that ``sandbox-ai mcp add`` applies what CI
tested. A file of its own, since axross takes no keys it does not know; scripts/sign_catalog.py signs both.

Two keys of an entry are sandbox-ai's own (axross reads only the keys it knows and leaves these): ``"tor"``, how
the server fares behind a Tor profile - ``{"support": "yes" | "limited" | "no", "note": TEXT}``, what sandbox-ai's
``tor_support`` reads: "limited" is said when the server is added and when it starts, "no" refuses it behind Tor
with the note as the reason; every ``server.json`` names it, a server without network says "yes" (it reaches
nothing) - and ``"pid1": "server"``, a server that runs as PID 1 of its container (exec: Podman without ``--init``,
``bwrap --as-pid-1``), any other value refused as sandbox-ai refuses it.

``--only NAME...`` (with ``--ci-digests``) takes only these servers of the CI run and makes every other
server pending, without its rootfs: the build workflow's catalog job passes the servers whose image job
passed and whose reports scripts/sign_catalog.py would take (scripts/ci_results.py), so a server that
failed is left out instead of keeping an older digest no report of this run vouches for.

``--check`` exits 1 when catalog.json is not what the metadata and digests give, when an
entry is invalid, or when digests are pending (unless ``--allow-pending``). With
``--axross DIR`` it also loads the catalog with axross's own validator
(``core.mcp_catalog``, run it with axross's Python) and requires every pinned entry to be
accepted unchanged and every pending entry to be refused for its missing digest.
``--sandbox-ai DIR`` does the same with sandbox-ai's own reader (``sandbox/mcp.py``:
``read_catalog``, ``definition_from_entry``, ``validated_image``, and ``mcp_rootfs.validated``
for rootfs.json; its ``tor_support`` for every entry's "tor", and the "pid1" of a pinned entry's definition; its
``checked_own_rules`` for an entry's "rules"),
so an entry this repository writes and an entry ``sandbox-ai mcp add`` accepts are the same thing. Nothing is
pulled or fetched by either check. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "axross-mcp-catalog"
VERSION = 1
IMAGE_PREFIX = "ghcr.io/c0decave/sandbox-ai-mcp-"
TITLE = "sandbox-ai-mcp"
DESCRIPTION = ("Audited, container-packaged MCP servers for sandbox-ai (search, web, analysis), "
               "built by https://github.com/c0decave/sandbox-ai-mcp and pinned by digest. The same "
               "schema as axross-mcp-hub, so sandbox-ai and axross read both catalogs.")
PENDING_NOTE = ("PENDING: these images have no published digest yet. sandbox-ai and axross refuse every "
                "entry without a digest; scripts/make_catalog.py fills them from the first CI run.")

# The same limits and patterns as axross core/mcp_catalog.py.
MAX_DESCRIPTION = 2000
MAX_SHORT = 200
MAX_ARGS = 32
MAX_ENV = 32
MAX_MOUNTS = 8
MAX_TAGS = 16
MAX_HOSTS = 16
NETWORKS = ("none", "allowlist", "full")
_SERVER_NAME = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@:+-]{0,199}$")
_IMAGE = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]{1,5})?"
                    r"(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)+$")
_TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_DIGEST = re.compile(r"^sha256:[a-f0-9]{64}$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
# sandbox-ai's own MOUNT_TARGET (sandbox/mcp.py): a plain absolute path. axross allows a {name}
# placeholder too, but a target with one would be refused by sandbox-ai's validated_image when the
# server is added, so this catalog does not write one.
_TARGET = re.compile(r"^/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}:[0-9]{1,5}$")

ENTRY_KEYS = ("id", "name", "title", "description", "category", "tags", "repository", "page",
              "license", "kind", "image", "tag", "digest", "args", "env", "mounts", "network",
              "hosts", "targets", "notes", "pid1", "tmp_exec", "tor", "endpoint", "rules")
REQUIRED_KEYS = ("id", "name", "title", "description", "category", "repository", "license",
                 "kind", "image", "tag", "network")
#: Keys of a mount and of an environment variable. sandbox-ai reads "target" and "required" of a
#: mount and "name" and "required" of a variable (sandbox/mcp.py definition_from_entry); a key it
#: does not know would be ignored silently, so only these are allowed here.
MOUNT_KEYS = ("target", "description", "required")
ENV_KEYS = ("name", "description", "secret", "required")
#: sandbox-ai's own keys of an entry (axross reads the keys it knows and leaves the others): "pid1" (sandbox/mcp.py
#: checked_pid1: "server", the server runs as PID 1 of its container - Podman without --init, bwrap --as-pid-1) and
#: "tmp_exec" (true: the server's /tmp may run programs - sandbox-ai's Podman run line mounts it without noexec;
#: smali's apktool needs it for aapt2) and "tor" (sandbox/mcp.py tor_support: how the server fares behind a Tor profile, {"support": "yes" | "limited" |
#: "no", "note": TEXT}; "limited" is said when the server is added and when it starts, "no" refuses it behind Tor
#: with the note as the reason). Every server.json names "tor"; sandbox-ai cuts a note at 600 characters.
#: "targets" (sandbox/mcp.py TARGETS_KEY, sandbox-ai 0.2.25): the server's target is the human's own (a device, a
#: Gitea, a cluster) - {"note": how it is released}, only beside "network": "full", which axross and an older
#: sandbox-ai read as before; sandbox-ai 0.2.25 and newer add the server with its network "targets" (only what the human
#: releases) and say the note while nothing is released.
TARGETS_KEYS = ("note", "from")
#: "from": where the target is said - [{"variable": a variable of the entry, "form": "url" (http(s)://HOST[:PORT],
#: 443 or 80 by its scheme) | "host-port" (HOST:PORT) | "host" (with "port", its default, and optionally
#: "port_variable" and "port_by": {"variable", "ports": {VALUE: PORT}})}] - sandbox/mcp.py checked_target_specs; what
#: the human gives there is proposed for release, never a secret's value.
TARGET_FORMS = ("url", "host-port", "host")
TARGET_SPEC_KEYS = ("variable", "form", "port", "port_variable", "port_by")
MAX_TARGETS_NOTE = 600
PID1_VALUES = ("server",)
TOR_SUPPORT = ("yes", "limited", "no")
TOR_KEYS = ("support", "note")
MAX_TOR_NOTE = 600
#: Two more of sandbox-ai's own keys, for an ENDPOINT ENTRY - a server that runs outside sandbox-ai's containers, on a
#: machine of yours, reached by sandbox-ai's relay at its address (x64dbg's plugin in your Windows VM): its image only
#: carries files for that machine. "endpoint": {"where": "loopback" (this host) | "lan" (a private address of a
#: machine of yours), "port", "path", "token_secret" (the sandbox-ai secret the relay sends as a Bearer token),
#: "files": [{"path" (in the image), "for" (where it goes), "sha256" (from CI: digests.json "files", never written by
#: hand)}]}; such an entry has network none, no folders and no variables. "rules": the relay's rules for its tools by
#: default (a sandbox-ai ruleset: version 1, "mcp" and "untrusted", each naming this server), signed with the catalog;
#: sandbox-ai checks them with its own rules reader (--sandbox-ai).
ENDPOINT_KEYS = ("where", "port", "path", "token_secret", "files")
ENDPOINT_FILE_KEYS = ("path", "for", "sha256")
ENDPOINT_WHERE = ("loopback", "lan")
RULES_KEYS = ("version", "description", "mcp", "untrusted")
MAX_RULES = 200
_ENDPOINT_PATH = re.compile(r"^/[A-Za-z0-9._~/-]{0,200}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
#: sandbox-ai refuses a rootfs archive larger than this (sandbox/mcp_rootfs.py ROOTFS_LIMIT).
ROOTFS_LIMIT = 2 << 30


class CatalogProblem(ValueError):
    """What is wrong, as text."""


def _text(entry: dict, key: str, limit: int, where: str, *, required: bool = False) -> None:
    value = entry.get(key)
    if value is None and not required:
        return
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise CatalogProblem(f"{where}: {key} must be a non-empty text of at most {limit} characters")
    if any(ord(c) < 32 and c not in "\n" for c in value):
        raise CatalogProblem(f"{where}: {key} contains control characters")


def _url(entry: dict, key: str, where: str) -> None:
    value = entry.get(key)
    if value is None:
        return
    parts = urlsplit(value) if isinstance(value, str) else None
    if not parts or parts.scheme not in ("http", "https") or not parts.hostname or len(value) > 500:
        raise CatalogProblem(f"{where}: {key} must be an http(s) URL")


def validate_entry(entry, *, where: str = "entry") -> None:
    """CatalogProblem unless *entry* is an entry axross accepts (digest optional)."""
    if not isinstance(entry, dict):
        raise CatalogProblem(f"{where}: not an object")
    unknown = sorted(set(entry) - set(ENTRY_KEYS))
    if unknown:
        raise CatalogProblem(f"{where}: unknown keys {', '.join(unknown)}")
    missing = [k for k in REQUIRED_KEYS if k not in entry]
    if missing:
        raise CatalogProblem(f"{where}: missing {', '.join(missing)}")
    if not isinstance(entry["name"], str) or not _SERVER_NAME.match(entry["name"]):
        raise CatalogProblem(f"{where}: name must be 1-32 letters, digits, '-' or '_'")
    if not isinstance(entry["id"], str) or not _ID.match(entry["id"]):
        raise CatalogProblem(f"{where}: id must be letters, digits and . _ / @ : + -")
    if entry["kind"] != "oci":
        raise CatalogProblem(f"{where}: kind must be oci (this hub publishes images)")
    image = entry["image"]
    if not isinstance(image, str) or not _IMAGE.match(image) or len(image) > 255:
        raise CatalogProblem(f"{where}: image must be registry/path without tag or digest")
    if image != IMAGE_PREFIX + entry["name"]:
        raise CatalogProblem(f"{where}: image must be {IMAGE_PREFIX}{entry['name']}")
    if not isinstance(entry["tag"], str) or not _TAG.match(entry["tag"]):
        raise CatalogProblem(f"{where}: tag must be letters, digits, . _ -")
    if "digest" in entry and (not isinstance(entry["digest"], str)
                              or not _DIGEST.match(entry["digest"])):
        raise CatalogProblem(f"{where}: digest must be sha256:<64 lower-case hex digits>")
    if entry["network"] not in NETWORKS:
        raise CatalogProblem(f"{where}: network must be one of {', '.join(NETWORKS)}")
    _text(entry, "title", MAX_SHORT, where, required=True)
    _text(entry, "description", MAX_DESCRIPTION, where, required=True)
    _text(entry, "category", 60, where, required=True)
    _text(entry, "license", MAX_SHORT, where, required=True)
    _text(entry, "notes", MAX_DESCRIPTION, where)
    _url(entry, "repository", where)
    _url(entry, "page", where)
    tags = entry.get("tags", [])
    if not isinstance(tags, list) or len(tags) > MAX_TAGS or not all(
            isinstance(t, str) and 0 < len(t) <= 40 for t in tags):
        raise CatalogProblem(f"{where}: tags must be at most {MAX_TAGS} texts of up to 40 characters")
    args = entry.get("args", [])
    if not isinstance(args, list) or len(args) > MAX_ARGS or not all(
            isinstance(a, str) and len(a) <= 1000 and not any(c in a for c in "\n\r\x00")
            for a in args):
        raise CatalogProblem(f"{where}: args must be at most {MAX_ARGS} single-line texts")
    env = entry.get("env", [])
    if not isinstance(env, list) or len(env) > MAX_ENV:
        raise CatalogProblem(f"{where}: env must be a list of at most {MAX_ENV} variables")
    for var in env:
        if not isinstance(var, dict) or not _ENV_NAME.match(str(var.get("name") or "")):
            raise CatalogProblem(f"{where}: an env variable needs a name of letters, digits and _")
        unknown = sorted(set(var) - set(ENV_KEYS))
        if unknown:
            raise CatalogProblem(f"{where}: env {var['name']}: unknown keys {', '.join(unknown)} "
                                 f"(a variable is {{{', '.join(ENV_KEYS)}}})")
        _text(var, "description", MAX_SHORT, f"{where}: env {var['name']}")
        for flag in ("secret", "required"):
            if flag in var and not isinstance(var[flag], bool):
                raise CatalogProblem(f"{where}: env {var['name']}: {flag} must be true or false")
    mounts = entry.get("mounts", [])
    if not isinstance(mounts, list) or len(mounts) > MAX_MOUNTS:
        raise CatalogProblem(f"{where}: mounts must be a list of at most {MAX_MOUNTS} folders")
    seen = set()
    for mount in mounts:
        target = mount.get("target") if isinstance(mount, dict) else None
        if (not isinstance(target, str) or len(target) > 200 or not _TARGET.match(target)
                or any(part in (".", "..") for part in target.split("/"))):
            raise CatalogProblem(f"{where}: mount target {target!r} is not an absolute path "
                                 "of letters, digits, . _ -")
        if target in seen:
            raise CatalogProblem(f"{where}: mount target {target} is there twice")
        seen.add(target)
        unknown = sorted(set(mount) - set(MOUNT_KEYS))
        if unknown:
            raise CatalogProblem(f"{where}: mount {target}: unknown keys {', '.join(unknown)} "
                                 f"(a mount is {{{', '.join(MOUNT_KEYS)}}})")
        _text(mount, "description", MAX_SHORT, f"{where}: mount {target}")
        if "required" in mount and not isinstance(mount["required"], bool):
            raise CatalogProblem(f"{where}: mount {target}: required must be true or false")
    hosts = entry.get("hosts", [])
    if not isinstance(hosts, list) or len(hosts) > MAX_HOSTS or not all(
            isinstance(h, str) and _HOST.match(h) for h in hosts):
        raise CatalogProblem(f"{where}: hosts must be at most {MAX_HOSTS} host:port entries")
    if entry["network"] == "allowlist" and not hosts:
        raise CatalogProblem(f"{where}: network allowlist needs hosts")
    if "pid1" in entry and (not isinstance(entry["pid1"], str) or entry["pid1"] not in PID1_VALUES):
        raise CatalogProblem(f'{where}: pid1 must be "server" (the server runs as PID 1 of its container and '
                             f"reaps its children) or left out, not {entry['pid1']!r}")
    if "tmp_exec" in entry and entry["tmp_exec"] is not True:
        raise CatalogProblem(f"{where}: tmp_exec must be true (the server's /tmp may run programs: sandbox-ai mounts it "
                             f"without noexec) or left out, not {entry['tmp_exec']!r}")
    if "tor" in entry:
        _tor(entry, where)
    if "endpoint" in entry:
        _endpoint(entry, where)
    if "rules" in entry:
        _rules(entry, where)
    if "targets" in entry:
        targets = entry["targets"]
        if not isinstance(targets, dict) or set(targets) - set(TARGETS_KEYS) or "note" not in targets:
            raise CatalogProblem(f'{where}: targets must be {{"note": TEXT}} (how the server\'s own target is released)')
        _text(targets, "note", MAX_TARGETS_NOTE, f"{where}: targets", required=True)
        _target_specs(entry, targets.get("from", []), where)
        if entry["network"] != "full":
            raise CatalogProblem(f"{where}: targets goes with network full (what axross and an older sandbox-ai "
                                 "read): sandbox-ai 0.2.25 and newer narrow it to the targets the human releases")


def _endpoint(entry: dict, where: str) -> None:
    """CatalogProblem unless the entry's "endpoint" is what sandbox-ai's endpoint entries read (ENDPOINT_KEYS)."""
    endpoint = entry["endpoint"]
    if not isinstance(endpoint, dict) or set(endpoint) - set(ENDPOINT_KEYS):
        raise CatalogProblem(f"{where}: endpoint must be {{{', '.join(ENDPOINT_KEYS)}}}")
    if endpoint.get("where") not in ENDPOINT_WHERE:
        raise CatalogProblem(f"{where}: endpoint where must be loopback or lan")
    port = endpoint.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
        raise CatalogProblem(f"{where}: endpoint port must be 1-65535")
    if not isinstance(endpoint.get("path", "/"), str) or not _ENDPOINT_PATH.match(endpoint.get("path", "/")) \
            or "/../" in endpoint.get("path", "/") + "/":
        raise CatalogProblem(f"{where}: endpoint path must be a plain absolute path")
    if "token_secret" in endpoint and not _ENV_NAME.match(str(endpoint["token_secret"])):
        raise CatalogProblem(f"{where}: endpoint token_secret must be a secret's name (letters, digits, _)")
    files = endpoint.get("files", [])
    if not isinstance(files, list) or len(files) > 8:
        raise CatalogProblem(f"{where}: endpoint files must be a list of at most 8 files")
    seen = set()
    for item in files:
        if not isinstance(item, dict) or set(item) - set(ENDPOINT_FILE_KEYS) or \
                not isinstance(item.get("path"), str) or not _TARGET.match(item["path"]) or \
                not item["path"].startswith("/opt/") or item["path"] in seen:
            raise CatalogProblem(f"{where}: an endpoint file is {{path (under /opt, once), for, sha256}}")
        seen.add(item["path"])
        _text(item, "for", MAX_SHORT, f"{where}: endpoint file {item['path']}", required=True)
        if "sha256" in item and not (isinstance(item["sha256"], str) and _SHA256.match(item["sha256"])):
            raise CatalogProblem(f"{where}: endpoint file {item['path']}: sha256 must be 64 hex digits")
    if entry["network"] != "none" or entry.get("mounts") or entry.get("env") or entry.get("hosts"):
        raise CatalogProblem(f"{where}: an endpoint entry runs no container: network none, no mounts, env or hosts")


def _rules(entry: dict, where: str) -> None:
    """CatalogProblem unless the entry's "rules" has a ruleset's shape and names only this server (sandbox-ai's own
    reader checks every rule: --sandbox-ai)."""
    rules = entry["rules"]
    if not isinstance(rules, dict) or set(rules) - set(RULES_KEYS) or rules.get("version") != 1:
        raise CatalogProblem(f"{where}: rules must be a ruleset {{version: 1, description, mcp, untrusted}}")
    _text(rules, "description", MAX_DESCRIPTION, f"{where}: rules")
    for section in ("mcp", "untrusted"):
        items = rules.get(section, [])
        if not isinstance(items, list) or len(items) > MAX_RULES or not all(isinstance(i, dict) for i in items):
            raise CatalogProblem(f"{where}: rules {section} must be a list of at most {MAX_RULES} objects")
        for item in items:
            if item.get("server") != entry["name"]:
                raise CatalogProblem(f"{where}: rules {section} {item.get('id')!r} must name the server "
                                     f"{entry['name']} (\"server\"), no other")


def _target_specs(entry: dict, specs, where: str) -> None:
    """CatalogProblem unless SPECS (a "targets" key's "from") is what sandbox-ai's checked_target_specs reads, each
    variable one the entry declares."""
    declared = {var.get("name") for var in entry.get("env", []) if isinstance(var, dict)}
    if not isinstance(specs, list) or len(specs) > 8:
        raise CatalogProblem(f"{where}: targets: from is a list of at most 8 {{variable, form}}")
    for spec in specs:
        if not isinstance(spec, dict) or set(spec) - set(TARGET_SPEC_KEYS) or spec.get("form") not in TARGET_FORMS:
            raise CatalogProblem(f"{where}: targets: each of from is {{variable, form: url | host-port | host}}")
        for key in ("variable", "port_variable"):
            if key in spec and spec[key] not in declared:
                raise CatalogProblem(f"{where}: targets: {spec[key]!r} is not a variable of the entry")
        if spec["form"] != "host" and set(spec) - {"variable", "form"}:
            raise CatalogProblem(f"{where}: targets: port, port_variable and port_by go with the form host")
        if spec["form"] == "host":
            port = spec.get("port")
            if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
                raise CatalogProblem(f"{where}: targets: a host needs its default port (1-65535)")
            by = spec.get("port_by")
            if by is not None and (not isinstance(by, dict) or set(by) != {"variable", "ports"}
                                   or by["variable"] not in declared or not isinstance(by["ports"], dict)
                                   or not all(isinstance(v, int) and not isinstance(v, bool) and 0 < v < 65536
                                              for v in by["ports"].values())):
                raise CatalogProblem(f"{where}: targets: port_by is {{variable (of the entry), ports: {{VALUE: PORT}}}}")


def _tor(entry: dict, where: str) -> None:
    """CatalogProblem unless the entry's "tor" is what sandbox-ai's tor_support reads (TOR_SUPPORT, TOR_KEYS)."""
    tor = entry["tor"]
    if not isinstance(tor, dict):
        raise CatalogProblem(f'{where}: tor must be {{"support": "yes" | "limited" | "no", "note": TEXT}}')
    unknown = sorted(set(tor) - set(TOR_KEYS))
    if unknown:
        raise CatalogProblem(f"{where}: tor: unknown keys {', '.join(unknown)} (it is {{support, note}})")
    if tor.get("support") not in TOR_SUPPORT:
        raise CatalogProblem(f"{where}: tor: support must be yes, limited or no, not {tor.get('support')!r}")
    if "note" in tor or tor["support"] != "yes":
        if tor["support"] != "yes" and (not isinstance(tor.get("note"), str) or not tor["note"].strip()):
            raise CatalogProblem(f"{where}: tor: a note must say what does not work behind Tor "
                                 f"(support {tor['support']})")
        _text(tor, "note", MAX_TOR_NOTE, f"{where}: tor", required=True)
    if entry["network"] == "none" and tor["support"] != "yes":
        raise CatalogProblem(f"{where}: tor: a server with network none reaches nothing, so nothing of it goes "
                             "through Tor: its support is yes")


def load_servers(root: Path = ROOT) -> list[dict]:
    servers = []
    names = set()
    for path in sorted((root / "servers").glob("*/server.json")):
        where = str(path.relative_to(root))
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise CatalogProblem(f"{where}: not valid JSON ({exc})") from None
        if isinstance(entry, dict) and "digest" in entry:
            raise CatalogProblem(f"{where}: a digest belongs in digests.json, not in server.json")
        if isinstance(entry, dict) and isinstance(entry.get("endpoint"), dict) and any(
                isinstance(item, dict) and "sha256" in item for item in entry["endpoint"].get("files") or []):
            raise CatalogProblem(f"{where}: an endpoint file's sha256 comes from CI (digests.json files), not from "
                                 "server.json")
        validate_entry(entry, where=where)
        if "tor" not in entry:
            raise CatalogProblem(f'{where}: {entry["name"]}: tor is missing - how the server fares behind a Tor '
                                 'profile: {"support": "yes" | "limited" | "no", "note": TEXT}')
        if entry["name"] != path.parent.name:
            raise CatalogProblem(f"{where}: name {entry['name']!r} differs from its folder")
        if entry["name"] in names:
            raise CatalogProblem(f"{where}: name {entry['name']} is there twice")
        names.add(entry["name"])
        servers.append(entry)
    if not servers:
        raise CatalogProblem(f"no servers/*/server.json under {root}")
    return servers


def load_digests(path: Path) -> dict[str, str | None]:
    data = json.loads(path.read_text(encoding="utf-8"))
    images = data.get("images") if isinstance(data, dict) else None
    if not isinstance(images, dict):
        raise CatalogProblem(f"{path.name}: needs an object 'images' of name -> digest or null")
    for name, digest in images.items():
        if digest is not None and (not isinstance(digest, str) or not _DIGEST.match(digest)):
            raise CatalogProblem(f"{path.name}: {name}: {digest!r} is not sha256:<64 hex> or null")
    return dict(images)


def read_ci_digests(paths: list[Path]) -> dict[str, str]:
    """``digest-<name>.json`` files of the build workflow (``{"name", "image", "digest"}``),
    given as files or folders."""
    files: list[Path] = []
    for path in paths:
        files.extend(sorted(path.rglob("digest-*.json")) if path.is_dir() else [path])
    if not files:
        raise CatalogProblem("no digest-*.json files in " + ", ".join(map(str, paths)))
    out: dict[str, str] = {}
    for file in files:
        data = json.loads(file.read_text(encoding="utf-8"))
        name, image, digest = (data.get(k) if isinstance(data, dict) else None
                               for k in ("name", "image", "digest"))
        if not isinstance(name, str) or not _SERVER_NAME.match(name):
            raise CatalogProblem(f"{file.name}: no valid name")
        if image != IMAGE_PREFIX + name:
            raise CatalogProblem(f"{file.name}: image {image!r} is not {IMAGE_PREFIX}{name}")
        if not isinstance(digest, str) or not _DIGEST.match(digest):
            raise CatalogProblem(f"{file.name}: {digest!r} is not a sha256 digest")
        if name in out and out[name] != digest:
            raise CatalogProblem(f"{file.name}: two different digests for {name}")
        out[name] = digest
    return out


def read_ci_files(paths: list[Path]) -> dict[str, dict]:
    """``files-<name>.json`` files of the build workflow (scripts/endpoint_files.py: ``{"name", "image", "digest",
    "files": {PATH: SHA-256}}``), given as files or folders: {name: {"digest", "files"}}."""
    found: list[Path] = []
    for path in paths:
        found.extend(sorted(path.rglob("files-*.json")) if path.is_dir() else [])
    out: dict[str, dict] = {}
    for file in found:
        data = json.loads(file.read_text(encoding="utf-8"))
        name = data.get("name") if isinstance(data, dict) else None
        if not isinstance(name, str) or not _SERVER_NAME.match(name) or data.get("image") != IMAGE_PREFIX + name:
            raise CatalogProblem(f"{file.name}: no valid name or image")
        if not isinstance(data.get("digest"), str) or not _DIGEST.match(data["digest"]):
            raise CatalogProblem(f"{file.name}: {data.get('digest')!r} is not a sha256 digest")
        files = data.get("files")
        if not isinstance(files, dict) or not all(isinstance(k, str) and isinstance(v, str) and _SHA256.match(v)
                                                  for k, v in files.items()):
            raise CatalogProblem(f"{file.name}: files must map paths to SHA-256")
        out[name] = {"digest": data["digest"], "files": dict(files)}
    return out


def with_files(entry: dict, digest: str | None, files: dict) -> dict:
    """ENTRY with the SHA-256 of each of its endpoint files (FILES: {name: {"digest", "files"}}) when its image is
    pinned (DIGEST): the hashes CI took out of that very image; a pinned entry without them is a CatalogProblem."""
    endpoint = entry.get("endpoint")
    if not digest or not isinstance(endpoint, dict) or not endpoint.get("files"):
        return entry
    known = files.get(entry["name"]) or {}
    if known.get("digest") != digest:
        raise CatalogProblem(f"{entry['name']}: no SHA-256 of its endpoint files for the image {digest} "
                             f"(files-{entry['name']}.json of the CI run that pushed it)")
    listed = []
    for item in endpoint["files"]:
        sha = known["files"].get(item["path"])
        if not sha:
            raise CatalogProblem(f"{entry['name']}: CI recorded no SHA-256 of {item['path']}")
        listed.append({**item, "sha256": sha})
    return {**entry, "endpoint": {**endpoint, "files": listed}}


RELEASES = "https://github.com/c0decave/sandbox-ai-mcp/releases/download/"
ROOTFS_KEYS = ("url", "sha256", "size", "entrypoint", "user", "workdir", "env")


def validate_rootfs(name: str, meta, digest: str | None) -> dict:
    """The rootfs entry of NAME (from rootfs-NAME.json), checked: built from the image digest the catalog pins."""
    where = f"rootfs {name}"
    if not isinstance(meta, dict):
        raise CatalogProblem(f"{where}: not an object")
    if meta.get("image") not in (None, f"{IMAGE_PREFIX}{name}@{digest}"):
        raise CatalogProblem(f"{where}: built from {meta.get('image')}, not from {IMAGE_PREFIX}{name}@{digest}")
    url = meta.get("url")
    if not isinstance(url, str) or not url.startswith(RELEASES) or not url.endswith(f"/rootfs-{name}.tar.gz"):
        raise CatalogProblem(f"{where}: url must be a release asset of this repository")
    if not isinstance(meta.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", meta["sha256"]):
        raise CatalogProblem(f"{where}: sha256 must be 64 hex digits")
    # The same rules as sandbox-ai's mcp_rootfs.validated and its ROOTFS_LIMIT: a rootfs this
    # catalog pins must be one sandbox-ai can fetch, check and run, not one it refuses later.
    size = meta.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= ROOTFS_LIMIT:
        raise CatalogProblem(f"{where}: size must be the archive's size in bytes, at most "
                             f"{ROOTFS_LIMIT >> 30} GiB (sandbox-ai refuses a larger one)")
    entrypoint = meta.get("entrypoint")
    if not isinstance(entrypoint, list) or not entrypoint or len(entrypoint) > 32 or not all(
            isinstance(v, str) and v and "\0" not in v and len(v) < 4096 for v in entrypoint) \
            or not entrypoint[0].startswith("/"):
        raise CatalogProblem(f"{where}: entrypoint must be an absolute program and its arguments "
                             "(at most 32 non-empty texts)")
    user = meta.get("user")
    if isinstance(user, bool) or not isinstance(user, int) or not 1 <= user <= 65535:
        raise CatalogProblem(f"{where}: user must be a UID other than root")
    workdir = meta.get("workdir", "/tmp")
    if not isinstance(workdir, str) or not workdir.startswith("/") or ".." in workdir.split("/"):
        raise CatalogProblem(f"{where}: workdir must be an absolute path")
    env = meta.get("env", {})
    if not isinstance(env, dict) or len(env) > 32 or not all(
            isinstance(k, str) and _ENV_NAME.match(k) and isinstance(v, str) and "\0" not in v and len(v) < 4096
            for k, v in env.items()):
        raise CatalogProblem(f"{where}: env must map at most 32 variable names to text")
    return {k: meta[k] for k in ROOTFS_KEYS if k in meta}


def read_ci_rootfs(paths: list[Path]) -> dict[str, dict]:
    """``rootfs-<name>.json`` files of the build workflow (scripts/rootfs.py), given as files or folders."""
    files: list[Path] = []
    for path in paths:
        files.extend(sorted(path.rglob("rootfs-*.json")) if path.is_dir() else [])
    out = {}
    for file in files:
        data = json.loads(file.read_text(encoding="utf-8"))
        name = data.get("name") if isinstance(data, dict) else None
        if not isinstance(name, str) or not _SERVER_NAME.match(name):
            raise CatalogProblem(f"{file.name}: no valid name")
        out[name] = data
    return out


LIMIT_KEYS = ("memory", "cpus", "pids", "tmp")


def server_limits(root: Path, name: str) -> dict:
    """The limits of server NAME's smoke runs (servers/NAME/smoke.json: memory, cpus, pids, tmp), checked as
    scripts/smoke_test.py checks them (sandbox-ai's own rules); {} when it sets none."""
    path = root / "servers" / name / "smoke.json"
    if not path.is_file():
        return {}
    spec = json.loads(path.read_text(encoding="utf-8"))
    smoke = _load_module(Path(__file__).resolve().parent / "smoke_test.py", "smoke_test_for_catalog")
    try:
        found = smoke.limits(spec)
    except ValueError as exc:
        raise CatalogProblem(f"servers/{name}/smoke.json: {exc}") from None
    return {key: found[key] for key in LIMIT_KEYS if key in found}


def build_rootfs(servers: list[dict], digests: dict, rootfs: dict, root: Path | None = None) -> dict:
    """rootfs.json: the Bubblewrap form of every server whose image is published and whose rootfs was built, and the
    limits every published server's smoke runs had beyond the defaults (server_limits; ROOT None: none)."""
    known = {s["name"] for s in servers}
    unknown = sorted(set(rootfs) - known)
    if unknown:
        raise CatalogProblem(f"rootfs for servers that do not exist: {', '.join(unknown)}")
    document = {"version": 1, "rootfs": {name: validate_rootfs(name, meta, digests.get(name))
                                         for name, meta in sorted(rootfs.items()) if digests.get(name)}}
    limits = {server["name"]: server_limits(root, server["name"]) for server in sorted(servers, key=lambda s: s["name"])
              if root is not None and digests.get(server["name"])}
    limits = {name: value for name, value in limits.items() if value}
    if limits:
        document["limits"] = limits
    return document


def build_catalog(servers: list[dict], digests: dict[str, str | None], files: dict | None = None) -> dict:
    unknown = sorted(set(digests) - {s["name"] for s in servers})
    if unknown:
        raise CatalogProblem(f"digests for servers that do not exist: {', '.join(unknown)}")
    entries, pending = [], []
    for server in servers:
        digest = digests.get(server["name"])
        source = with_files({**server, "digest": digest} if digest else server, digest, files or {})
        entry = {k: source[k] for k in ENTRY_KEYS if k in source}  # axross's key order
        if not digest:
            pending.append(server["name"])
        validate_entry(entry, where=f"catalog entry {server['name']}")
        entries.append(entry)
    catalog = {
        "schema": SCHEMA,
        "version": VERSION,
        "title": TITLE,
        "description": DESCRIPTION if not pending else f"{DESCRIPTION} {PENDING_NOTE}",
        "state": "pending-digests" if pending else "pinned",
    }
    if pending:
        catalog["pending"] = pending
    catalog["entries"] = entries
    return catalog


def dump(catalog: dict) -> str:
    return json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"


def axross_check(catalog_path: Path, catalog: dict, axross_dir: Path) -> list[str]:
    """Problems found when axross's own validator reads *catalog_path*."""
    sys.path.insert(0, str(axross_dir))
    try:
        from core import mcp_catalog  # axross
    except ImportError as exc:
        return [f"cannot import axross's core.mcp_catalog from {axross_dir}: {exc}"]
    try:
        parsed, warnings = mcp_catalog.load_catalog_file(catalog_path, source="file:hub")
    except mcp_catalog.CatalogError as exc:
        return [f"axross refuses the whole catalog: {exc}"]
    problems = []
    by_id = {e.id: e for e in parsed}
    for entry in catalog["entries"]:
        got = by_id.get(entry["id"])
        if "digest" in entry:
            if got is None:
                problems.append(f"axross refused pinned entry {entry['name']}: "
                                + "; ".join(w for w in warnings if entry["name"] in w))
            elif (got.identifier, got.digest, got.network) != (
                    entry["image"], entry["digest"], entry["network"]):
                problems.append(f"axross read {entry['name']} differently: "
                                f"{got.identifier}@{got.digest} network {got.network}")
            elif [m.target for m in got.mounts] != [m["target"] for m in entry.get("mounts", [])]:
                problems.append(f"axross read the mounts of {entry['name']} differently")
        else:
            if got is not None:
                problems.append(f"axross accepted {entry['name']} although it has no digest")
            elif not any(entry["id"] in w and "digest" in w for w in warnings):
                problems.append(f"axross refused {entry['name']} for another reason: {warnings}")
    print(f"axross validator: {len(parsed)} entries accepted, {len(warnings)} refused")
    for warning in warnings:
        print(f"  refused: {warning}")
    return problems


def _load_module(path: Path, name: str):
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sandbox_ai_check(catalog_path: Path, catalog: dict, rootfs: dict, sandbox_ai_dir: Path) -> list[str]:
    """Problems found when sandbox-ai's own reader takes *catalog_path*: every pinned entry must become a
    definition its `mcp add` accepts (``read_catalog``, ``definition_from_entry``, ``validated_image``),
    every pending entry must be refused for its missing digest, and every rootfs must pass
    ``mcp_rootfs.validated``. Nothing is pulled and nothing is fetched."""
    import tempfile

    try:
        mcp = _load_module(sandbox_ai_dir / "sandbox/mcp.py", "sandbox_ai_mcp_for_catalog")
    except (ImportError, OSError) as exc:
        return [f"cannot load sandbox-ai's sandbox/mcp.py from {sandbox_ai_dir}: {exc}"]
    problems: list[str] = []
    try:
        entries = mcp.read_catalog(str(catalog_path))
    except ValueError as exc:
        return [f"sandbox-ai refuses the whole catalog: {exc}"]
    by_id = {entry.get("id"): entry for entry in entries}
    accepted = 0
    with tempfile.TemporaryDirectory() as folder:
        for entry in catalog["entries"]:
            name = entry["name"]
            got = by_id.get(entry["id"])
            if got is None:
                problems.append(f"sandbox-ai did not read the entry {name} ({entry['id']}) at all")
                continue
            if hasattr(mcp, "tor_support") and "tor" in entry:  # a checkout before 0.1.95 has no Tor field
                wanted = (entry["tor"]["support"], entry["tor"].get("note", ""))
                if tuple(mcp.tor_support(None, got)) != wanted:
                    problems.append(f"sandbox-ai reads how {name} fares behind Tor as {mcp.tor_support(None, got)}, "
                                    f"not {wanted}")
            if "rules" in entry and hasattr(mcp, "checked_own_rules"):  # (a checkout before x64dbg: not read there)
                try:
                    mcp.checked_own_rules(entry["rules"], name)
                except ValueError as exc:
                    problems.append(f"sandbox-ai refuses the rules of {name}: {exc}")
            mounts = [f"{mount['target']}={folder}:ro" for mount in entry.get("mounts", [])]
            env = [var["name"] for var in entry.get("env", [])]
            network = "full" if entry["network"] in ("full", "allowlist") else None
            try:
                definition = mcp.definition_from_entry(got, mounts=mounts, env=env, network=network)
            except ValueError as exc:
                if "digest" in entry:
                    problems.append(f"sandbox-ai refused the pinned entry {name}: {exc}")
                elif "digest" not in str(exc):
                    problems.append(f"sandbox-ai refused {name} for another reason than the missing "
                                    f"digest: {exc}")
                continue
            if "digest" not in entry:
                problems.append(f"sandbox-ai accepted {name} although the catalog has no digest for it")
                continue
            accepted += 1
            if definition["image"] != f"{entry['image']}@{entry['digest']}":
                problems.append(f"sandbox-ai would run {definition['image']} for {name}, not "
                                f"{entry['image']}@{entry['digest']}")
            if [m["target"] for m in definition["mounts"]] != [m["target"] for m in entry.get("mounts", [])]:
                problems.append(f"sandbox-ai read the folders of {name} differently: "
                                f"{[m['target'] for m in definition['mounts']]}")
            # sandbox-ai 0.1.95 keeps an optional variable apart (env_optional: passed where there is one)
            read = [*definition["env"], *definition.get("env_optional", [])]
            if sorted(read) != sorted(env):
                problems.append(f"sandbox-ai read the variables of {name} differently: {read}")
            if hasattr(mcp, "server_is_pid1") and definition.get("pid1") != entry.get("pid1"):
                problems.append(f"sandbox-ai read the pid1 of {name} as {definition.get('pid1')!r}, not "
                                f"{entry.get('pid1')!r}")
            if "tmp_exec" in getattr(mcp, "IMAGE_KEYS", ()) and definition.get("tmp_exec") != entry.get("tmp_exec"):
                problems.append(f"sandbox-ai read the tmp_exec of {name} as {definition.get('tmp_exec')!r}, not "
                                f"{entry.get('tmp_exec')!r}")
            if "targets" in entry and hasattr(mcp, "checked_target_specs"):
                try:  # (sandbox-ai's own reading of where the target is said)
                    mcp.checked_target_specs(entry["targets"].get("from", []))
                except ValueError as exc:
                    problems.append(f"sandbox-ai refuses the targets of {name}: {exc}")
            if "targets" in entry and hasattr(mcp, "own_target_entry"):
                # sandbox-ai 0.2.25 and newer: such an entry is added with the network targets (an older checkout
                # adds it with full, as above).
                try:
                    narrowed = mcp.definition_from_entry(got, mounts=mounts, env=env)
                except ValueError as exc:
                    problems.append(f"sandbox-ai refused the own-target entry {name} without --network: {exc}")
                else:
                    if narrowed["network"] != "targets":
                        problems.append(f"sandbox-ai adds {name} with network {narrowed['network']}, not targets")
            if entry["network"] == "none" and definition["network"] != "none":
                problems.append(f"{name}: the catalog says network none, sandbox-ai would give it "
                                f"{definition['network']}")
        for name, limits in sorted(rootfs.get("limits", {}).items()):
            # The limits mcp add applies, checked by sandbox-ai's own rules (a checkout before 0.1.94: not read there).
            if hasattr(mcp, "checked_limits"):
                try:
                    mcp.checked_limits(limits, name)
                except ValueError as exc:
                    problems.append(f"sandbox-ai refuses the limits of {name}: {exc}")
        module = mcp.rootfs_module()
        for name, meta in sorted(rootfs.get("rootfs", {}).items()):
            try:
                module.validated({"path": str(module.rootfs_dir(meta["sha256"])), "sha256": meta["sha256"],
                                  "entrypoint": meta.get("entrypoint"), "user": meta.get("user", 65534),
                                  "workdir": meta.get("workdir", "/tmp"), "env": meta.get("env", {})}, name)
            except (ValueError, KeyError) as exc:
                problems.append(f"sandbox-ai refuses the rootfs of {name}: {exc}")
    print(f"sandbox-ai reader: {accepted} pinned entries accepted, "
          f"{len(catalog['entries']) - accepted} refused for a missing digest, "
          f"{len(rootfs.get('rootfs', {}))} rootfs checked")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="the hub repository")
    parser.add_argument("--digests", type=Path, help="default: ROOT/digests.json")
    parser.add_argument("--ci-digests", type=Path, nargs="+", default=[],
                        help="digest-<name>.json files (or folders) of a CI run")
    parser.add_argument("--write-digests", action="store_true",
                        help="store the --ci-digests in digests.json")
    parser.add_argument("--only", nargs="+", metavar="NAME",
                        help="with --ci-digests: only these servers of the CI run; every other one becomes pending")
    parser.add_argument("--out", type=Path, help="default: ROOT/catalog.json")
    parser.add_argument("--check", action="store_true",
                        help="do not write; fail unless catalog.json is current (and pinned)")
    parser.add_argument("--allow-pending", action="store_true",
                        help="with --check: entries without digest are not a failure")
    parser.add_argument("--axross", type=Path, help="an axross checkout: also run its validator")
    parser.add_argument("--sandbox-ai", type=Path, dest="sandbox_ai",
                        help="a sandbox-ai checkout: also read the catalog with its own reader")
    opts = parser.parse_args(argv)
    root = opts.root.resolve()
    digests_path = opts.digests or root / "digests.json"
    out = opts.out or root / "catalog.json"
    try:
        servers = load_servers(root)
        digests = load_digests(digests_path)
        stored = json.loads(digests_path.read_text(encoding="utf-8"))
        rootfs = dict(stored.get("rootfs") or {})
        files = dict(stored.get("files") or {})
        if opts.only and not opts.ci_digests:
            raise CatalogProblem("--only needs --ci-digests")
        if opts.ci_digests:
            new = read_ci_digests(opts.ci_digests)
            new_rootfs = read_ci_rootfs(opts.ci_digests)
            new_files = read_ci_files(opts.ci_digests)
            if opts.only:
                only = set(opts.only)
                unknown = sorted(only - {s["name"] for s in servers})
                if unknown:
                    raise CatalogProblem(f"--only: no such server: {', '.join(unknown)}")
                without = sorted(only - set(new))
                if without:
                    raise CatalogProblem(f"--only: the CI run has no digest for {', '.join(without)}")
                new = {name: digest for name, digest in new.items() if name in only}
                new_rootfs = {name: meta for name, meta in new_rootfs.items() if name in only}
                new_files = {name: meta for name, meta in new_files.items() if name in only}
                for server in servers:  # left out: pending, not an older digest this run does not vouch for
                    if server["name"] not in only:
                        digests[server["name"]] = None
                        rootfs.pop(server["name"], None)
                        files.pop(server["name"], None)
            digests.update(new)
            rootfs = {name: meta for name, meta in rootfs.items() if name not in new}  # a new image, a new rootfs
            rootfs.update(new_rootfs)
            files = {name: meta for name, meta in files.items() if name not in new}  # a new image, new files
            files.update({name: meta for name, meta in new_files.items() if new.get(name) == meta["digest"]})
            if opts.write_digests:
                stored["images"] = {s["name"]: digests.get(s["name"]) for s in servers}
                stored["rootfs"] = rootfs
                if files:
                    stored["files"] = files
                digests_path.write_text(json.dumps(stored, indent=2) + "\n", encoding="utf-8")
        for server in servers:
            digests.setdefault(server["name"], None)
        catalog = build_catalog(servers, digests, files)
        rootfs_document = build_rootfs(servers, digests, rootfs, root)
    except (CatalogProblem, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    text = dump(catalog)
    rootfs_text = json.dumps(rootfs_document, indent=2) + "\n"
    rootfs_out = out.with_name("rootfs.json")
    pending = catalog.get("pending", [])
    if not opts.check:
        out.write_text(text, encoding="utf-8")
        rootfs_out.write_text(rootfs_text, encoding="utf-8")
        print(f"wrote {out} - {len(catalog['entries'])} entries, "
              + (f"pending digests: {', '.join(pending)}" if pending else "all pinned"))
        return 0
    problems = []
    current = out.read_text(encoding="utf-8") if out.exists() else ""
    if current != text:
        problems.append(f"{out.name} is not what servers/*/server.json and "
                        f"{digests_path.name} give: run scripts/make_catalog.py")
    if (rootfs_out.read_text(encoding="utf-8") if rootfs_out.exists() else "") != rootfs_text:
        problems.append(f"{rootfs_out.name} is not what {digests_path.name} gives: run scripts/make_catalog.py")
    if pending and not opts.allow_pending:
        problems.append(f"digests pending for: {', '.join(pending)}")
    if opts.axross and out.exists():
        problems.extend(axross_check(out, json.loads(current or text), opts.axross.resolve()))
    if opts.sandbox_ai and out.exists():
        problems.extend(sandbox_ai_check(out, json.loads(current or text), rootfs_document,
                                         opts.sandbox_ai.resolve()))
    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if not problems:
        print(f"OK: {out.name} is current - {len(catalog['entries'])} entries, "
              + (f"pending digests: {', '.join(pending)}" if pending else "all pinned"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
