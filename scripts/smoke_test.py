#!/usr/bin/env python3
"""Start a hub image exactly the way axross starts a catalog server and talk MCP to it.

The container gets axross's run line (core/mcp_install.py, ``RUN_FLAGS`` and
``run_command``): ``--rm -i --init --pull=never --log-driver=none --cap-drop=ALL
--security-opt=no-new-privileges --read-only --tmpfs=/tmp:rw,nosuid,nodev,noexec,size=64m,notmpcopyup
--pids-limit=128 --memory=512m``, the environment through a pipe (``--env-file=/dev/fd/N``),
``--network=none``, the full network, or axross's allowlist network (pasta bound to the
host's loopback, its only way out axross's CONNECT proxy, ``core.mcp_egress``; that needs
``--axross DIR`` to run the very proxy axross runs), and folders as
``--volume=HOST:TARGET:ro|rw`` with ``--user=0:0``. The spec's ``env`` (and, for the
allowlist, the proxy variables axross sets) go through the pipe as axross sends them.

Then: ``initialize``, ``notifications/initialized``, ``tools/list`` and every call of
the spec (``servers/<name>/smoke.json``), each checked for an expected text. With
``--tools-file servers/<name>/tools.json`` the offered tools must be exactly the recorded
ones, so a changed tool list fails.

    scripts/smoke_test.py --image IMAGE --spec servers/radare2/smoke.json --var FIXTURES=/abs/dir

``${NAME}`` in the spec is replaced by ``--var NAME=VALUE`` (with ``--list-only`` a variable not
given is empty: the server must start and list its tools without its secrets). Exit status 0 when
every check passed. Standard library only.

A mount may be ``{"target": "/data", "fresh": true, "writable": true}`` instead of naming a host folder: the run then
gets a new empty folder of its own (removed afterwards), for a server that keeps its data in a folder the user mounts
writable (a note, a memory) and must write, search and read it back in its smoke run without touching anything else.
Its ``"seed"`` puts things into it first: ``{"path": "notes/a.md", "text": "..."}`` a file,
``{"path": "escape", "symlink": "/etc"}`` a symbolic link (for a server that must refuse to follow it); paths are
relative, without ``..``. A seeded fresh mount may leave out ``"writable"``: it is then mounted read-only, for a server
that only reads its folder (code-search) and must never be given it writable, not even in its smoke run.

A call with ``"expect_ok": true`` also fails on a tool error (the result's isError), for an answer without text to
look for (an image, a file as a resource). Every tool of tools.json is called by the spec or named in its
``"not_smoked"`` ({tool: why}: it needs an account or a key, changes something outside, needs a device; this script
ignores it, tests/test_analysis_servers.py holds every spec to it).

A spec may raise the limits for a server that needs more (``"memory": "2g"``, ``"pids": 512``, ``"cpus": 2``,
``"tmp": "768m"`` - the size of its /tmp, a tmpfs, so at most the memory): the run line then has these instead of
512m, 128 and a 64m /tmp (and ``--cpus``), and the sandbox-ai runners put them into the definition, as ``mcp add``
does with the limits the catalog recommends (scripts/make_catalog.py writes them into rootfs.json's ``"limits"``
from these very fields). A sandbox-ai checkout that does not know a key yet (``cpus``, ``tmp``: before 0.1.94) is
given the others.

A call may name the answers of an upstream service that refuses for its own reasons, a rate limit
(``"upstream_limited": ["DuckDuckGo answered HTTP 202", ...]``, texts the server only writes when the
service did answer, with that status). Such a call is retried ``--upstream-retries`` times with
exponential backoff (``--upstream-backoff`` seconds, doubled each time); still limited, the check is
marked ``"skipped": "upstream rate-limited"`` and does not fail the run: the server started, offered
its recorded tools, reached the service through the sandbox's network and turned its refusal into
the documented error. Every other check (the refused calls) must still pass, and a call with
``expect_error`` cannot be skipped. On GitHub Actions a failure is an error annotation and a skipped
call a warning, which the API returns without the job log.

``--runner sandbox-ai-podman`` and ``--runner sandbox-ai-bwrap`` (with ``--sandbox-ai DIR``, a
checkout) start the server the way sandbox-ai does instead: the run line of its network plan (``mcp.server_network``,
then ``mcp.connection_command``: a server with network behind ``mcp_egress.py``'s guard, which gives it its DNS and its
way out; ``mcp.image_command`` of the plan or, before network plans, of the definition for an older checkout) for
the image, or its ``mcp_rootfs`` for the rootfs archive (``--rootfs FILE --rootfs-meta FILE``:
checked against the SHA-256, unpacked, run per connection with bwrap), with what of the catalog entry their run
line takes (server_options: ``"pid1": "server"`` of the ``server.json`` beside the spec, so exec runs as PID 1 there
as under ``mcp add``: Podman without ``--init``, ``bwrap --as-pid-1``). ``--runner sandbox-ai-podman-no-host-init``
is sandbox-ai's Podman run line on a host without Podman's init binary (catatonit; SANDBOX_AI_INIT_BINARY=none for
sandbox-ai's hostinit): the image must be started without ``--init``, on the init it brings itself (its ENTRYPOINT:
tini), or as its own PID 1 ("pid1": "server"); a run line with ``--init``, or sandbox-ai refusing to start it, fails.
The Podman reports say whether the run line had ``--init`` ("podman_init"). A server with network is run as sandbox-ai
runs it for an agent whose defaults say ``mcp_egress_default: internet`` (a smoke run has no session; a defaults file of
its own, below XDG_CONFIG_HOME, says so) and keeps out of your network: ``--allow-private ADDRESS`` (repeatable) opens
an address of this machine, as ``mcp add --allow-private ADDRESS/32`` does, for a server whose target runs there. ``--report FILE`` keeps the report;
scripts/sign_catalog.py signs a catalog only when the three reports of every server passed (Bubblewrap's where it
has a rootfs).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import selectors
import shutil
import subprocess
import sys
import tempfile
import time

#: Mirrors axross core/mcp_install.py RUN_FLAGS (checked against it when axross is at hand).
RUN_FLAGS = (
    "--rm", "-i", "--init", "--pull=never", "--log-driver=none",
    "--cap-drop=ALL", "--security-opt=no-new-privileges", "--read-only",
    "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=64m,notmpcopyup", "--pids-limit=128", "--memory=512m",
)
#: Mirrors axross core/mcp_install.py ALLOWLIST_NETWORK (the token is the proxy's port).
ALLOWLIST_NETWORK = ("--network=pasta:--no-map-gw,--no-udp,--no-icmp,--ipv4-only,"
                     "-o,127.0.0.1,-T,AXROSS_EGRESS_PORT")
PROTOCOL_VERSION = "2025-06-18"
#: sandbox-ai's own patterns for a definition's limits (sandbox/mcp.py validated_image).
MEMORY = re.compile(r"^[1-9][0-9]{0,5}[mg]$")


def run_command(name: str, image: str, *, network: str = "none", mounts=(), args=(),
                program: str = "podman", env_fd: int | str = "AXROSS_ENV_FD",
                run_id: str = "AXROSS_RUN_ID", egress_port: int | str = "AXROSS_EGRESS_PORT",
                memory: str | None = None, pids: int | None = None, cpus=None, tmp: str | None = None) -> list[str]:
    """The ``podman run`` line axross builds for a container server (*memory*, *pids* and *tmp*, the size of its
    /tmp, replace its limits; *cpus* adds ``--cpus``)."""
    flags = tuple(f"--memory={memory}" if memory and f.startswith("--memory=") else
                  f"--pids-limit={pids}" if pids and f.startswith("--pids-limit=") else
                  f.replace(",size=64m,", f",size={tmp},") if tmp and f.startswith("--tmpfs=/tmp:") else f
                  for f in RUN_FLAGS) + ((f"--cpus={cpus}",) if cpus else ())
    if os.path.basename(program) == "docker":
        # notmpcopyup is podman's: docker refuses it ("invalid tmpfs option"),
        # and its tmpfs never copies the image's /tmp up anyway - same /tmp.
        flags = tuple(f.replace(",notmpcopyup", "") for f in flags)
    argv = [program, "run", *flags, f"--name=sandbox-ai-mcp-{name}-{run_id}",
            f"--label=io.axross.mcp={name}", f"--env-file=/dev/fd/{env_fd}"]
    if network == "none":
        argv.append("--network=none")
    elif network == "allowlist":
        argv.append(ALLOWLIST_NETWORK.replace("AXROSS_EGRESS_PORT", str(egress_port)))
    elif network != "full":
        raise ValueError("network: none, allowlist or full")
    if mounts:
        argv.append("--user=0:0")
        for host, target, writable in mounts:
            argv.append(f"--volume={host}:{target}:{'rw' if writable else 'ro'}")
    return [*argv, image, *args]


def env_file(env: dict, proxy_port: int | None) -> bytes:
    """The ``NAME=value`` lines axross writes to the pipe (core/mcp_client.py _env_file)."""
    values = dict(env)
    if proxy_port is not None:
        proxy = f"http://127.0.0.1:{proxy_port}"
        for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
            values[name] = proxy
        values["NO_PROXY"] = values["no_proxy"] = ""
    for name, value in values.items():
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$", name) or any(c in value for c in "\n\r\x00"):
            raise ValueError(f"env: {name!r} is not a single-line variable")
    return "".join(f"{k}={v}\n" for k, v in values.items()).encode()


def start_proxy(hosts: list[str], axross_dir: str):
    """axross's own CONNECT proxy for *hosts* (core.mcp_egress.EgressProxy)."""
    sys.path.insert(0, axross_dir)
    from core.mcp_egress import EgressProxy  # axross

    proxy = EgressProxy(hosts)
    proxy.start()
    return proxy


def substitute(value, variables: dict[str, str], missing: str | None = None):
    """*value* with ``${NAME}`` replaced by ``variables[NAME]``; a NAME not given is *missing*, or refused when
    *missing* is None."""
    if isinstance(value, str):
        def one(match):
            key = match.group(1)
            if key not in variables:
                if missing is not None:
                    return missing
                raise KeyError(f"the spec uses ${{{key}}}: pass --var {key}=VALUE")
            return variables[key]
        return re.sub(r"\$\{([A-Z0-9_]+)\}", one, value)
    if isinstance(value, list):
        return [substitute(v, variables, missing) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, variables, missing) for k, v in value.items()}
    return value


def upstream_limits(spec: dict) -> None:
    """ValueError unless every call's ``upstream_limited`` is a list of non-empty texts, on a call that expects a
    result (a refused call proves the server's own checks and is never skipped)."""
    for call in spec.get("calls", []):
        markers = call.get("upstream_limited")
        if markers is None:
            continue
        if not isinstance(markers, list) or not markers or not all(isinstance(m, str) and m.strip() for m in markers):
            raise ValueError(f"{call.get('tool')}: upstream_limited must be a list of texts")
        if call.get("expect_error"):
            raise ValueError(f"{call.get('tool')}: a call with expect_error cannot be upstream_limited")


RUNNERS = ("axross", "sandbox-ai-podman", "sandbox-ai-bwrap", "sandbox-ai-podman-no-host-init")
#: A host without Podman's init binary (catatonit, which Debian's and Ubuntu's podman do not install): sandbox-ai is
#: told there is none (hostinit's SANDBOX_AI_INIT_BINARY=none) and must start the image without --init, on the init
#: the image brings (its ENTRYPOINT: tini) or with the server as its own PID 1 ("pid1": "server").
NO_HOST_INIT = "sandbox-ai-podman-no-host-init"


def call_flags(spec: dict) -> None:
    """ValueError for a call that both expects an error and expects none ("expect_ok")."""
    for call in spec.get("calls", []):
        if call.get("expect_ok") and call.get("expect_error"):
            raise ValueError(f"{call.get('tool')}: expect_ok and expect_error exclude each other")


def call_runners(spec: dict) -> None:
    """ValueError unless every call's ``runners`` (the runners that make it; the others skip it, saying
    ``runners_why``) is a non-empty list of known runners with a reason - for a call that needs what only some run
    lines give (smali's apktool_build: a /tmp that runs programs, "tmp_exec", which axross's run line has not)."""
    for call in spec.get("calls", []):
        runners = call.get("runners")
        if runners is None:
            continue
        if not isinstance(runners, list) or not runners or not all(r in RUNNERS for r in runners):
            raise ValueError(f"{call.get('tool')}: runners must be a list of {', '.join(RUNNERS)}")
        if not isinstance(call.get("runners_why"), str) or not call["runners_why"].strip():
            raise ValueError(f"{call.get('tool')}: a call with runners says why (runners_why)")


def size_mib(text: str) -> int:
    return int(text[:-1]) * (1024 if text.endswith("g") else 1)


def limits(spec: dict) -> dict:
    """``{"memory", "pids", "cpus", "tmp"}`` of the spec (only those it sets), ValueError unless sandbox-ai would take
    them in a definition (its /tmp at most its memory: a tmpfs is memory)."""
    found = {}
    if "cpus" in spec:
        cpus = spec["cpus"]
        if isinstance(cpus, bool) or not isinstance(cpus, (int, float)) or not 0.01 <= cpus <= 1024 \
                or round(cpus, 2) != cpus:
            raise ValueError("cpus must be a number of CPUs from 0.01 to 1024 (2, 1.5)")
        found["cpus"] = cpus
    if "tmp" in spec:
        if not isinstance(spec["tmp"], str) or not MEMORY.match(spec["tmp"]):
            raise ValueError("tmp must be like 64m or 1g")
        if size_mib(spec["tmp"]) > size_mib(spec.get("memory", "512m") if MEMORY.match(str(spec.get("memory", "512m")))
                                            else "512m"):
            raise ValueError("tmp must not be more than the memory (a tmpfs is memory)")
        found["tmp"] = spec["tmp"]
    if "memory" in spec:
        if not isinstance(spec["memory"], str) or not MEMORY.match(spec["memory"]):
            raise ValueError("memory must be like 512m or 2g")
        found["memory"] = spec["memory"]
    if "pids" in spec:
        pids = spec["pids"]
        if isinstance(pids, bool) or not isinstance(pids, int) or not 16 <= pids <= 4096:
            raise ValueError("pids must be 16-4096")
        found["pids"] = pids
    return found


def seed(host: str, items, target: str) -> None:
    """Put the files and links of a fresh mount's "seed" into HOST (ValueError for one it does not take)."""
    if not isinstance(items, list):
        raise ValueError(f"mount {target}: seed is a list")
    for item in items:
        path = item.get("path") if isinstance(item, dict) else None
        parts = path.split("/") if isinstance(path, str) else []
        if not parts or path.startswith("/") or any(p in ("", ".", "..") for p in parts) or \
                not isinstance(item, dict) or len(set(item) & {"text", "symlink"}) != 1 or \
                not isinstance(item.get("text", item.get("symlink")), str):
            raise ValueError(f"mount {target}: a seed item is {{\"path\": RELATIVE, \"text\" or \"symlink\": TEXT}}")
        where = os.path.join(host, *parts)
        for depth in range(1, len(parts)):  # each folder writable by the container's user, whatever the umask
            folder = os.path.join(host, *parts[:depth])
            os.makedirs(folder, exist_ok=True)
            os.chmod(folder, 0o777)
        if "symlink" in item:
            os.symlink(item["symlink"], where)
        else:
            with open(where, "x", encoding="utf-8") as handle:
                handle.write(item["text"])
            os.chmod(where, 0o666)  # the container's user may replace it, as in the user's own folder


def spec_mounts(spec: dict, variables: dict[str, str], fresh: list[str]) -> list[tuple[str, str, bool]]:
    """(host, target, writable) of the spec's mounts; a ``"fresh": true`` mount gets a new empty folder, appended to
    *fresh* (the caller removes them). ValueError for a mount that names both or neither."""
    mounts = []
    for mount in spec.get("mounts", []):
        if mount.get("fresh"):
            if "host" in mount or not (mount.get("writable") or mount.get("seed")):
                raise ValueError(f"mount {mount.get('target')}: a fresh folder has no host and is writable (or "
                                 "seeded: then it may be read-only)")
            host = tempfile.mkdtemp(prefix=f"smoke-{spec.get('name', 'server')}-")
            # A throwaway folder: whoever the container's user is (root without CAP_DAC_OVERRIDE under Docker, the
            # image's user, a subordinate ID of rootless Podman) may write it, as the user's own folder is theirs.
            os.chmod(host, 0o777)
            fresh.append(host)
            seed(host, mount.get("seed", []), mount["target"])
        elif "host" in mount:
            host = substitute(mount["host"], variables)
        else:
            raise ValueError(f"mount {mount.get('target')}: give a host folder or fresh: true")
        mounts.append((host, mount["target"], bool(mount.get("writable"))))
    return mounts


def failure_hint(runner: str, stderr: str) -> str | None:
    """What a known failure of the run line means."""
    if runner == "sandbox-ai-bwrap" and "usage: bwrap" in stderr:
        return ("bwrap printed its usage: it got no command. sandbox-ai's mcp_rootfs passes the command after '--' "
                "inside --args FD, where bwrap (every version) does not take it; the command must follow --args on "
                "bwrap's own command line. Point SANDBOX_AI_REF at a sandbox-ai with that fix.")
    return None


def escape_annotation(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def skipped_annotations(report: dict, retries: int) -> list[str]:
    """A GitHub Actions warning for each real call skipped because its upstream service rate-limited it."""
    return [f"::warning title=smoke {report.get('name')} ({report.get('runner')}) upstream rate-limited::"
            + escape_annotation(f"{check}: skipped after {retries} retries (the service answered and refused); "
                                "the other calls and tools/list passed")
            for check in report.get("skipped", [])]


EGRESS_REFUSED = "sandbox-ai mcp: egress: MCP server refused"


def egress_refusal(runner: str, stderr: str) -> str | None:
    """The line in which sandbox-ai refused the server's egress (its mcp_rootfs or connection wrapper), or None: a
    run sandbox-ai refused has failed, even when the server, without its network, still answered."""
    if not runner.startswith("sandbox-ai"):
        return None
    return next((line for line in stderr.splitlines() if line.startswith(EGRESS_REFUSED)), None)


def load_module(path, name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def annotation(report: dict) -> str:
    """A GitHub Actions error annotation for a failed smoke run: the exception, the failed checks and the end of
    stderr, so the reason can be read from the check run without the job log."""
    lines = [f"runner {report.get('runner')}, image {report.get('image')}"]
    if report.get("exception"):
        lines.append(f"exception: {report['exception']}")
    if report.get("hint"):
        lines.append(f"hint: {report['hint']}")
    for check in report.get("checks", []):
        if not check.get("ok"):
            lines.append(f"failed: {check.get('check')} expected {check.get('expect', check.get('missing'))!r}, "
                         f"got {str(check.get('text', ''))[:300]!r}")
    tail = str(report.get("stderr_tail") or "").strip()
    if tail:
        lines.append("stderr: " + tail[-1500:])
    return f"::error title=smoke {report.get('name')} ({report.get('runner')})::{escape_annotation(chr(10).join(lines))}"


def server_options(spec_path: str) -> dict:
    """What of the catalog entry (servers/NAME/server.json beside the spec) sandbox-ai's run line takes besides the
    limits: ``{"pid1": "server"}`` for a server that runs as PID 1 of its container (exec), ``{"tmp_exec": true}`` for
    one whose /tmp may run programs (smali), else ``{}`` (also
    without a server.json beside the spec). The sandbox-ai runners put it into the definition, as ``mcp add`` does
    from the entry; axross has no such field and always starts its init."""
    path = os.path.join(os.path.dirname(os.path.abspath(spec_path)), "server.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        entry = json.load(handle)
    options = {}
    if "pid1" in entry:
        if entry["pid1"] != "server":
            raise ValueError(f'{path}: pid1 must be "server" or left out, not {entry["pid1"]!r}')
        options["pid1"] = "server"
    if "tmp_exec" in entry:  # its /tmp may run programs (smali's apktool and aapt2), as mcp add takes it
        if entry["tmp_exec"] is not True:
            raise ValueError(f"{path}: tmp_exec must be true or left out, not {entry['tmp_exec']!r}")
        options["tmp_exec"] = True
    return options


def image_command(mcp, definition, name="smoke"):
    """What sandbox-ai runs for a connection of DEFINITION: mcp.connection_command of its network plan - the podman
    run line, for a server with network behind mcp_egress.py's guard, which gives it its DNS (127.0.0.1) and its way
    out (the bare run line has neither); for an older checkout its run line from the plan (mcp.server_network, since
    0.1.94) or from the definition itself."""
    if hasattr(mcp, "server_network"):
        plan = mcp.server_network(name, definition)
        if hasattr(mcp, "connection_command"):
            return mcp.connection_command(plan)
        return mcp.image_command(plan)
    return mcp.image_command(definition)


def internet_defaults(state: str) -> str:
    """A XDG_CONFIG_HOME below STATE with sandbox-ai's defaults saying that a server with network reaches the internet
    (mcp_egress_default). sandbox-ai (0.2.81 on) keeps such a server to its session unless they do; a smoke run has no
    session. sandbox-ai reads the file when the network plan is made and keeps its path in the plan."""
    config_home = os.path.join(state, "config")
    os.makedirs(os.path.join(config_home, "sandbox-ai"))
    with open(os.path.join(config_home, "sandbox-ai", "defaults.json"), "w", encoding="utf-8") as handle:
        json.dump({"mcp_egress_default": "internet"}, handle)
    return config_home


def sandbox_ai_argv(runner: str, checkout: str, image: str, network: str, mounts, env: dict,
                    rootfs: str | None = None, meta: dict | None = None,
                    resources: dict | None = None, allow_private: list | None = None
                    ) -> tuple[list[str], dict, dict]:
    """(argv, environment, facts) of a server started as sandbox-ai starts it: the image with sandbox-ai's own
    run line (image_command: for a server with network behind its egress guard), or the rootfs archive checked,
    unpacked and run with bwrap (mcp_rootfs). *allow_private*: addresses of this machine (ADDRESS/32) the server's
    own target is on, opened as ``mcp add --allow-private`` does (the guard keeps a server out of your network)."""
    import tempfile
    state = tempfile.mkdtemp(prefix="smoke-sandbox-ai-")
    if runner == NO_HOST_INIT:
        os.environ["SANDBOX_AI_INIT_BINARY"] = "none"  # hostinit: this host has no init binary for --init
    if runner not in ("sandbox-ai-podman", NO_HOST_INIT):
        # the rootfs store of the bwrap runner lives below XDG_DATA_HOME: a fresh one per smoke run. Never for
        # Podman: rootless podman keeps its images below XDG_DATA_HOME too, and a fresh one would not hold the image
        # the workflow has just pulled ("image not known").
        os.environ.setdefault("XDG_DATA_HOME", os.path.join(state, "data"))
    if network in ("full", "allowlist"):
        os.environ["XDG_CONFIG_HOME"] = internet_defaults(state)
    mcp = load_module(os.path.join(checkout, "sandbox", "mcp.py"), "sandbox_ai_mcp_for_smoke")
    known = getattr(mcp, "IMAGE_KEYS", None)  # a checkout before cpus or tmp were limits: the others
    resources = {key: value for key, value in (resources or {}).items() if known is None or key in known}
    own = {"pid1": resources["pid1"]} if "pid1" in resources else {}  # in the report: how it was started
    definition = {"network": "full" if network in ("full", "allowlist") else "none", "env": sorted(env),
                  "mounts": [{"target": target, "host": host, "mode": "rw" if writable else "ro"}
                             for host, target, writable in mounts], **(resources or {})}
    if allow_private and definition["network"] != "none":
        definition["allow_private"] = list(allow_private)
    environment = {**os.environ, **env}
    if runner in ("sandbox-ai-podman", NO_HOST_INIT):
        definition = mcp.validated_image({**definition, "image": image}, "smoke")
        argv = image_command(mcp, definition)
        # (in the report: whether the run line has Podman's --init, the host's catatonit as PID 1)
        facts = {"image": image, "podman_init": "--init" in argv, **own}
        if runner == NO_HOST_INIT:
            if "--init" in argv:
                raise ValueError("sandbox-ai's run line has --init although this host has no init binary "
                                 "(SANDBOX_AI_INIT_BINARY=none): the image brings no init sandbox-ai recognises")
            facts["host_init"] = "none"
        return argv, environment, facts
    rootfs_module = mcp.rootfs_module()
    meta = meta or {}
    tree = rootfs_module.install(os.path.abspath(rootfs), meta["sha256"])
    definition = mcp.validated_image({**definition, "rootfs": {
        "path": str(tree), "sha256": meta["sha256"], "entrypoint": meta["entrypoint"],
        "user": meta.get("user", 65534), "workdir": meta.get("workdir", "/tmp"), "env": meta.get("env", {})}},
        "smoke")
    checked = os.path.join(state, "definition.json")
    # As sandbox-ai's mcp start writes it: with the egress rules of the server's network plan, which mcp_rootfs loads
    # into each connection's namespace (a sandbox-ai with egress rules refuses a server with network without them).
    if hasattr(mcp, "server_network"):
        definition = {**definition, "egress": mcp.server_network("smoke", definition).get("egress")}
    with open(checked, "w", encoding="utf-8") as handle:
        json.dump(definition, handle)
    return rootfs_module.bwrap_command(checked, definition), environment, {"rootfs_sha256": meta["sha256"], **own}


class Session:
    def __init__(self, argv: list[str], env_fd: int | None, env: dict | None = None) -> None:
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, pass_fds=(env_fd,) if env_fd is not None else (),
                                     env=env)
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.proc.stdout, selectors.EVENT_READ)
        self.buf = b""
        self.next_id = 1

    def send(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps(message).encode() + b"\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict, timeout: float) -> dict:
        ident = self.next_id
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    raise RuntimeError(f"not JSON-RPC on stdout: {line[:200]!r}") from None
                if message.get("id") == ident and ("result" in message or "error" in message):
                    return message
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"{method}: no answer within {timeout:g} s")
            if not self.sel.select(left):
                continue
            chunk = os.read(self.proc.stdout.fileno(), 65536)
            if not chunk:
                raise RuntimeError(f"{method}: the server closed stdout (exit {self.proc.poll()})")
            self.buf += chunk

    def close(self) -> str:
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        return self.proc.stderr.read().decode("utf-8", "replace")


def call_passed(call: dict, answer: dict, text: str, expect: str) -> bool:
    """Whether a tools/call ANSWER (its TEXT) is what CALL expects: EXPECT in the text, and no JSON-RPC error - or,
    with "expect_error", EXPECT in whatever came back. "expect_ok": also no tool error (the result's isError), for a
    call whose answer has no text to look for (an image, a file as a resource)."""
    if call.get("expect_error"):
        return expect in text
    if call.get("expect_ok") and (answer.get("result") or {}).get("isError"):
        return False
    return expect in text and "error" not in answer


def result_text(message: dict) -> str:
    if "error" in message:
        return "JSON-RPC error: " + json.dumps(message["error"])
    content = message.get("result", {}).get("content") or []
    return "\n".join(c.get("text", "") for c in content if isinstance(c, dict))


def check_tools_file(report: dict, names: list[str], path: str) -> bool:
    """Whether tools/list offered exactly the tools of *path* (``{"tools": [...]}``)."""
    with open(path, encoding="utf-8") as handle:
        recorded = json.load(handle)["tools"]
    added = sorted(set(names) - set(recorded))
    gone = sorted(set(recorded) - set(names))
    report["checks"].append({"check": "tools.json", "ok": not added and not gone,
                             "not_recorded": added, "missing": gone})
    return not added and not gone


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--image", required=True, help="image reference or ID")
    parser.add_argument("--spec", required=True, help="servers/<name>/smoke.json")
    parser.add_argument("--var", action="append", default=[], help="NAME=VALUE for ${NAME}")
    parser.add_argument("--engine", default="podman", help="podman (default) or docker")
    parser.add_argument("--list-only", action="store_true",
                        help="initialize and tools/list only (no calls, no folders)")
    parser.add_argument("--print-argv", action="store_true")
    parser.add_argument("--runner", choices=list(RUNNERS), default="axross",
                        help="whose run line starts the server (default: axross's)")
    parser.add_argument("--sandbox-ai", help="a sandbox-ai checkout, for the sandbox-ai runners")
    parser.add_argument("--allow-private", action="append", default=[], metavar="ADDRESS",
                        help="an address of this machine the server's own target is on, opened to a sandbox-ai "
                        "runner's server with network as mcp add --allow-private ADDRESS/32 does (repeatable)")
    parser.add_argument("--rootfs", help="the rootfs archive (sandbox-ai-bwrap)")
    parser.add_argument("--rootfs-meta", help="its rootfs-<name>.json: sha256, entrypoint, user, workdir, env")
    parser.add_argument("--report", help="write the report to this file as well")
    parser.add_argument("--axross", help="an axross checkout: its egress proxy for allowlist specs")
    parser.add_argument("--max-text", type=int, default=1500, help="result text shown per call")
    parser.add_argument("--tools-file", help="servers/<name>/tools.json: tools/list must offer "
                        "exactly these tools (a changed tool list fails)")
    parser.add_argument("--upstream-retries", type=int, default=3,
                        help="retries of a call whose upstream service is rate-limited (default 3)")
    parser.add_argument("--upstream-backoff", type=float, default=15.0,
                        help="seconds before the first retry, doubled for each next one (default 15)")
    opts = parser.parse_args(argv)

    variables = dict(v.split("=", 1) for v in opts.var)
    missing = "" if opts.list_only else None  # tools/list must work without the secrets
    with open(opts.spec, encoding="utf-8") as handle:
        spec = json.load(handle)
    upstream_limits(spec)
    call_runners(spec)
    call_flags(spec)
    resources = limits(spec)
    name = spec["name"]
    network = spec.get("network", "none")
    fresh: list[str] = []  # the empty folders of "fresh" mounts, removed at the end
    mounts = [] if opts.list_only else spec_mounts(spec, variables, fresh)
    if opts.list_only and network == "allowlist":
        network = "none"  # tools/list needs no network (and CI has no axross proxy)
    proxy = None
    if network == "allowlist":
        if opts.axross:
            proxy = start_proxy(spec.get("hosts", []), opts.axross)
        else:
            # Without axross's proxy the allowlist cannot be enforced here: the smoke test then checks
            # the server's behaviour with the full network (CI), not the allowlist itself.
            print("smoke: allowlist spec without --axross: using the full network", file=sys.stderr)
            network = "full"
    facts = {}
    if opts.runner == "axross":
        read_fd, write_fd = os.pipe()
        os.write(write_fd, env_file(substitute(spec.get("env", {}), variables, missing),
                                    proxy.port if proxy else None))
        os.close(write_fd)
        argv = run_command(f"smoke-{name}", opts.image, network=network, mounts=mounts,
                           args=spec.get("args", []), program=opts.engine, env_fd=read_fd,
                           run_id=secrets.token_hex(4), egress_port=proxy.port if proxy else "", **resources)
        environment = None
    else:
        if not opts.sandbox_ai:
            parser.error(f"--runner {opts.runner} needs --sandbox-ai DIR")
        meta = None
        if opts.runner == "sandbox-ai-bwrap":
            if not (opts.rootfs and opts.rootfs_meta):
                parser.error("--runner sandbox-ai-bwrap needs --rootfs and --rootfs-meta")
            with open(opts.rootfs_meta, encoding="utf-8") as handle:
                meta = json.load(handle)
        read_fd = None
        try:
            argv, environment, facts = sandbox_ai_argv(opts.runner, opts.sandbox_ai, opts.image, network, mounts,
                                                       substitute(spec.get("env", {}), variables, missing),
                                                       opts.rootfs, meta, {**resources, **server_options(opts.spec)},
                                                       allow_private=[f"{address}/{128 if ':' in address else 32}"
                                                                      for address in opts.allow_private] or None)
        except ValueError as exc:
            # sandbox-ai refused to start it (no-host-init: an image without an init of its own): a failed report
            report = {"name": name, "image": opts.image, "network": network, "runner": opts.runner, **resources,
                      "checks": [], "skipped": [], "ok": False, "exception": f"ValueError: {exc}"}
            print(json.dumps(report, indent=2))
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print(annotation(report), flush=True)
            if opts.report:
                with open(opts.report, "w", encoding="utf-8") as handle:
                    json.dump(report, handle, indent=2)
            for folder in fresh:
                shutil.rmtree(folder, ignore_errors=True)
            return 1
    if opts.print_argv:
        print("argv:", json.dumps(argv))
    session = Session(argv, read_fd, environment)
    if read_fd is not None:
        os.close(read_fd)
    report = {"name": name, "image": opts.image, "network": network, "runner": opts.runner, **resources, **facts,
              "checks": [], "skipped": []}
    ok = True
    try:
        init = session.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "sandbox-ai-mcp-smoke", "version": "1"}},
            spec.get("start_timeout", 60))
        info = init.get("result", {}).get("serverInfo", {})
        report["server"] = info
        report["protocolVersion"] = init.get("result", {}).get("protocolVersion")
        session.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = session.request("tools/list", {}, 60).get("result", {}).get("tools", [])
        names = [t.get("name") for t in tools]
        report["tools"] = names
        missing = [t for t in spec.get("expect_tools", []) if t not in names]
        report["checks"].append({"check": "tools/list", "ok": not missing, "missing": missing})
        ok &= not missing
        if opts.tools_file:
            ok &= check_tools_file(report, names, opts.tools_file)
        for call in [] if opts.list_only else spec.get("calls", []):
            if call.get("runners") and opts.runner not in call["runners"]:
                why = f"not for runner {opts.runner}: {call['runners_why']}"
                report["checks"].append({"check": f"tools/call {call['tool']}", "ok": True, "skipped": why})
                report["skipped"].append(f"tools/call {call['tool']}")
                continue
            arguments = substitute(call.get("arguments", {}), variables)
            expect = substitute(call.get("expect", ""), variables)
            markers = call.get("upstream_limited") or []
            started = time.monotonic()
            attempt = 0
            while True:
                attempt += 1
                answer = session.request("tools/call", {"name": call["tool"], "arguments": arguments},
                                         call.get("timeout", 120))
                text = result_text(answer)
                passed = call_passed(call, answer, text, expect)
                limited = None if passed or "error" in answer else next((m for m in markers if m in text), None)
                if limited is None or attempt > opts.upstream_retries:
                    break
                wait = opts.upstream_backoff * 2 ** (attempt - 1)
                print(f"smoke: {call['tool']}: upstream rate-limited ({limited}); retry {attempt} of "
                      f"{opts.upstream_retries} in {wait:g} s", file=sys.stderr, flush=True)
                time.sleep(wait)
            check = {"check": f"tools/call {call['tool']}", "arguments": arguments, "ok": passed,
                     "expect": expect, "seconds": round(time.monotonic() - started, 2), "attempts": attempt,
                     "text": text[: opts.max_text]}
            if limited is not None:
                # The service answered and refused (its status in the server's error): not this server's failure.
                check.update(ok=True, skipped="upstream rate-limited", upstream=limited)
                report["skipped"].append(check["check"])
            report["checks"].append(check)
            ok &= check["ok"]
    except Exception as exc:  # noqa: BLE001 - reported, not hidden
        ok = False
        report["exception"] = f"{type(exc).__name__}: {exc}"
    finally:
        stderr = session.close()
        report["stderr_tail"] = stderr[-3000:]
        refusal = egress_refusal(opts.runner, stderr)
        if refusal:
            report["checks"].append({"check": "egress", "ok": False, "text": refusal[:500]})
            ok = False
        if proxy is not None:
            proxy.close()
        for folder in fresh:
            # a root-run container (docker) may leave files the runner cannot remove: CI's runner is thrown away
            shutil.rmtree(folder, ignore_errors=True)
    report["ok"] = bool(ok)
    hint = None if ok else failure_hint(opts.runner, stderr)  # all of it: bwrap's usage is longer than the tail
    if hint:
        report["hint"] = hint
    print(json.dumps(report, indent=2))
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for line in ([] if ok else [annotation(report)]) + skipped_annotations(report, opts.upstream_retries):
            print(line, flush=True)
    if opts.report:
        with open(opts.report, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
