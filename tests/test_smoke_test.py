"""scripts/smoke_test.py, ci_results.py and make_catalog.py --only: what the build workflow needs so that one server's
failure, or an upstream service's rate limit, does not keep the others out of the catalog.

smoke_test.py runs against a stand-in container engine (its run line, the environment through --env-file=/dev/fd/N)
that starts a small stdlib MCP server, or a real server of this repository when its requirements are installed."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke = load("smoke_test")
sign = load("sign_catalog")
ci_results = load("ci_results")

# A DuckDuckGo-like server: refuses region "--help"; its real call answers as DuckDuckGo does when it rate-limits
# (HTTP 202), FAKE_LIMITED times, then with results. FAKE_DOWN: the service not reachable at all.
FAKE_SERVER = textwrap.dedent("""
    import json, os, sys
    limited = int(os.environ.get("FAKE_LIMITED", "0"))
    calls = 0
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method = message["method"]
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake"}}
        elif method == "tools/list":
            result = {"tools": [{"name": name, "inputSchema": {"type": "object"}}
                                for name in os.environ.get("FAKE_TOOLS", "web_search").split(",")]}
        else:
            arguments = message["params"]["arguments"]
            if arguments.get("region") == "--help":
                answer = {"error": "region: wt-wt or a code like de-de"}
            elif os.environ.get("FAKE_DOWN"):
                answer = {"error": "DuckDuckGo not reachable: ConnectError"}
            else:
                calls += 1
                answer = ({"error": "DuckDuckGo answered HTTP 202 (rate limited? retry later)"} if calls <= limited
                          else {"results": [{"title": "Example Domain"}]})
            result = {"content": [{"type": "text", "text": json.dumps(answer)}]}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\\n")
        sys.stdout.flush()
""")

# The engine: takes podman's/docker's run line, reads the environment from --env-file, starts the server of the
# image: "fake" the server above, "local/sandbox-ai-mcp-NAME" this repository's server NAME.
FAKE_ENGINE = textwrap.dedent("""
    import os, sys
    args = sys.argv[1:]
    assert args[0] == "run", args
    env = dict(os.environ)
    image = None
    for arg in args[1:]:
        if arg.startswith("--env-file="):
            with open(arg.split("=", 1)[1]) as handle:
                for line in handle.read().splitlines():
                    key, value = line.split("=", 1)
                    env[key] = value
        elif not arg.startswith("-") and image is None:
            image = arg
    if image == "fake":
        program = [sys.executable, "-I", "-c", os.environ["FAKE_SERVER"]]
    else:
        name = image.split("sandbox-ai-mcp-", 1)[1].split(":")[0]
        program = [sys.executable, "-I", "-u", os.path.join(os.environ["HUB_ROOT"], "servers", name, "src/server.py")]
    with open(os.environ["ENGINE_LOG"], "a") as log:
        log.write(" ".join(sorted(k for k in env if k.startswith(("BRAVE", "FAKE")))) + "\\n")
    os.execve(program[0], program, env)
""")

try:
    import mcp  # noqa: F401 - the servers' own dependency
except ImportError:
    mcp = None


class SmokeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.engine = self.tmp / "engine"
        self.engine.write_text(f"#!{sys.executable}\n{FAKE_ENGINE}")
        self.engine.chmod(0o755)
        self.log = self.tmp / "engine.log"
        patcher = mock.patch.dict(os.environ, {"FAKE_SERVER": FAKE_SERVER, "HUB_ROOT": str(ROOT),
                                               "ENGINE_LOG": str(self.log)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("GITHUB_ACTIONS", None)

    def spec(self, limited=0, **changes):
        spec = json.loads((ROOT / "servers/duckduckgo/smoke.json").read_text())
        spec["env"] = {"FAKE_LIMITED": str(limited)}
        spec.update(changes)
        path = self.tmp / "smoke.json"
        path.write_text(json.dumps(spec))
        return path

    def run_smoke(self, spec, *extra, image="fake"):
        report = self.tmp / "report.json"
        status = smoke.main(["--engine", str(self.engine), "--image", image, "--spec", str(spec),
                             "--report", str(report), "--upstream-backoff", "0", *extra])
        return status, json.loads(report.read_text())

    def test_the_sandbox_ai_runners_take_pid1_from_the_server_json_beside_the_spec(self):
        """exec runs as PID 1 under sandbox-ai ("pid1": "server" in its catalog entry): its smoke runs with sandbox-ai's
        run lines must start it so too (Podman without --init, bwrap --as-pid-1), not as every other server."""
        self.assertEqual(smoke.server_options(str(ROOT / "servers/exec/smoke.json")), {"pid1": "server"})
        self.assertEqual(smoke.server_options(str(ROOT / "servers/duckduckgo/smoke.json")), {})
        self.assertEqual(smoke.server_options(str(self.spec())), {})  # no server.json beside it
        bad = self.tmp / "bad"
        bad.mkdir()
        (bad / "server.json").write_text(json.dumps({"pid1": "catatonit"}))
        with self.assertRaises(ValueError):
            smoke.server_options(str(bad / "smoke.json"))

    def test_the_sandbox_ai_runners_take_tmp_exec_from_the_server_json_beside_the_spec(self):
        """smali's /tmp may run programs ("tmp_exec": true, for apktool's aapt2): its smoke runs with sandbox-ai's
        Podman run line must mount /tmp so, as mcp add takes it from the entry; anything but true is refused."""
        self.assertEqual(smoke.server_options(str(ROOT / "servers/smali/smoke.json")), {"tmp_exec": True})
        self.assertNotIn("tmp_exec", smoke.server_options(str(ROOT / "servers/exec/smoke.json")))
        bad = self.tmp / "bad-tmp"
        bad.mkdir()
        (bad / "server.json").write_text(json.dumps({"tmp_exec": "yes"}))
        with self.assertRaises(ValueError):
            smoke.server_options(str(bad / "smoke.json"))

    def test_a_spec_raises_the_limits_of_the_run_line(self):
        argv = smoke.run_command("x", "image", memory="2g", pids=512)
        self.assertIn("--memory=2g", argv)
        self.assertIn("--pids-limit=512", argv)
        self.assertNotIn("--memory=512m", argv)
        self.assertNotIn("--pids-limit=128", argv)
        self.assertEqual([f for f in argv if f.startswith("--tmpfs=")], [f for f in smoke.RUN_FLAGS if f.startswith("--tmpfs=")])
        docker = smoke.run_command("x", "image", program="docker", memory="2g", pids=512)
        self.assertIn("--memory=2g", docker)
        self.assertFalse(any("notmpcopyup" in f for f in docker))
        self.assertEqual(smoke.run_command("x", "image"), smoke.run_command("x", "image", memory=None, pids=None))
        self.assertIn("--memory=512m", smoke.run_command("x", "image"))

    def test_limits_sandbox_ai_would_refuse_are_refused(self):
        self.assertEqual(smoke.limits({}), {})
        self.assertEqual(smoke.limits({"memory": "2g", "pids": 512}), {"memory": "2g", "pids": 512})
        for bad in ({"memory": "2G"}, {"memory": "0m"}, {"memory": 2048}, {"pids": 8}, {"pids": 5000},
                    {"pids": True}, {"pids": "512"}):
            with self.subTest(spec=bad), self.assertRaises(ValueError):
                smoke.limits(bad)

    def test_cpus_and_the_tmp_size_are_limits_too(self):
        """Playwright's Chromium crashed in a 64m /tmp: a spec raises it (never above its memory: a tmpfs is memory)
        and may give CPUs; the run line has them, and so has sandbox-ai's definition."""
        self.assertEqual(smoke.limits({"memory": "2g", "tmp": "768m", "cpus": 2}),
                         {"memory": "2g", "tmp": "768m", "cpus": 2})
        for bad in ({"tmp": "1G"}, {"tmp": "1g"}, {"memory": "1g", "tmp": "2g"}, {"cpus": 0}, {"cpus": "2"},
                    {"cpus": 1.234}, {"cpus": True}):
            with self.subTest(spec=bad), self.assertRaises(ValueError):
                smoke.limits(bad)
        argv = smoke.run_command("x", "image", memory="2g", tmp="768m", cpus=2)
        self.assertIn("--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=768m,notmpcopyup", argv)
        self.assertIn("--cpus=2", argv)
        self.assertIn("--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=64m,notmpcopyup", smoke.run_command("x", "image"))

    def test_the_limits_reach_the_engine_and_the_report(self):
        status, report = self.run_smoke(self.spec(memory="2g", pids=512), "--print-argv")
        self.assertEqual(status, 0, report)
        self.assertEqual((report["memory"], report["pids"]), ("2g", 512))

    def test_the_duckduckgo_spec_names_its_rate_limit(self):
        call = json.loads((ROOT / "servers/duckduckgo/smoke.json").read_text())["calls"][0]
        self.assertFalse(call.get("expect_error"))
        self.assertIn("DuckDuckGo answered HTTP 202", call["upstream_limited"])
        server = (ROOT / "servers/duckduckgo/src/server.py").read_text()
        self.assertIn('f"DuckDuckGo answered HTTP {response.status_code} (rate limited? retry later)"', server)

    def test_the_osint_asn_lookup_names_ripes_timeout(self):
        # CI run 49499098281 (2026-12-15): stat.ripe.net did not answer in the server's time: "timed out talking to
        # stat.ripe.net, try again" - an upstream that is busy, retried like its 429 (as domain_whois does for rdap)
        call = next(c for c in json.loads((ROOT / "servers/osint-mcp/smoke.json").read_text())["calls"]
                    if c["tool"] == "asn_lookup")
        self.assertIn("timed out talking to stat.ripe.net", call["upstream_limited"])

    def test_a_rate_limit_that_ends_is_retried_and_passes(self):
        status, report = self.run_smoke(self.spec(limited=2))
        self.assertEqual(status, 0, report)
        real = report["checks"][1]
        self.assertEqual((real["ok"], real["attempts"], real.get("skipped")), (True, 3, None))
        self.assertEqual(report["skipped"], [])

    def test_a_rate_limit_that_stays_skips_the_real_call_only(self):
        status, report = self.run_smoke(self.spec(limited=99), "--upstream-retries", "2")
        self.assertEqual(status, 0, report)
        real, refused = report["checks"][1], report["checks"][2]
        self.assertEqual((real["ok"], real["attempts"], real["skipped"]), (True, 3, "upstream rate-limited"))
        self.assertTrue(refused["ok"])
        self.assertEqual(report["skipped"], ["tools/call web_search"])

    def test_a_rate_limit_does_not_excuse_a_failed_refusal(self):
        spec = self.spec(limited=99)
        data = json.loads(spec.read_text())
        data["calls"][1]["expect"] = "something the server does not say"
        spec.write_text(json.dumps(data))
        status, report = self.run_smoke(spec, "--upstream-retries", "0")
        self.assertEqual(status, 1)
        self.assertFalse(report["ok"])

    def test_an_unreachable_service_is_not_a_rate_limit(self):
        with mock.patch.dict(os.environ, {"FAKE_DOWN": "1"}):
            status, report = self.run_smoke(self.spec())
        self.assertEqual(status, 1)
        self.assertEqual(report["checks"][1]["attempts"], 1)
        self.assertNotIn("skipped", report["checks"][1])

    def test_a_refused_call_cannot_be_upstream_limited(self):
        spec = self.spec()
        data = json.loads(spec.read_text())
        data["calls"][1]["upstream_limited"] = ["region"]
        spec.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            self.run_smoke(spec)

    def test_a_call_for_some_runners_is_skipped_by_the_others_saying_why(self):
        """smali's apktool_build needs a /tmp that runs programs, which only sandbox-ai's run lines give (its entry's
        tmp_exec): under the axross runner it is skipped with its reason, never failed and never silently dropped."""
        spec = self.spec()
        data = json.loads(spec.read_text())
        data["calls"][0]["runners"] = ["sandbox-ai-podman", "sandbox-ai-bwrap"]
        data["calls"][0]["runners_why"] = "needs tmp_exec"
        spec.write_text(json.dumps(data))
        status, report = self.run_smoke(spec)
        self.assertEqual(status, 0, report)
        first = report["checks"][1]  # (after tools/list)
        self.assertEqual(first["skipped"], "not for runner axross: needs tmp_exec")
        self.assertIn(first["check"], report["skipped"])
        self.assertNotIn("arguments", first, "it was not called")
        for bad, why in ((["podman"], None), ([], "x"), (["sandbox-ai-bwrap"], None), ("axross", "x")):
            with self.subTest(runners=bad, why=why):
                data["calls"][0]["runners"] = bad
                data["calls"][0]["runners_why"] = why
                spec.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    self.run_smoke(spec)

    def test_smalis_build_and_signing_run_only_with_sandbox_ais_run_lines(self):
        spec = json.loads((ROOT / "servers/smali/smoke.json").read_text())
        limited = [(c["tool"], c["runners"]) for c in spec["calls"] if "runners" in c]
        sandbox_ai = ["sandbox-ai-podman", "sandbox-ai-bwrap", "sandbox-ai-podman-no-host-init"]
        self.assertEqual(limited, [("apktool_build", sandbox_ai), ("sign_apk", sandbox_ai)])
        smoke.call_runners(spec)

    def test_expect_ok_fails_a_tool_error_without_text_to_look_for(self):
        """A call whose answer has no text (filesystem's read_media_file: an image) says "expect_ok": a tool error
        (isError) fails it, though "" is in any text."""
        ok = {"result": {"content": [{"type": "image", "data": "PHN2Zy8+", "mimeType": "image/svg+xml"}]}}
        failed = {"result": {"isError": True, "content": [{"type": "text", "text": "ENOENT: no such file"}]}}
        rpc = {"error": {"code": -32602, "message": "Tool x not found"}}
        call = {"tool": "read_media_file", "expect": "", "expect_ok": True}
        self.assertTrue(smoke.call_passed(call, ok, smoke.result_text(ok), ""))
        self.assertFalse(smoke.call_passed(call, failed, smoke.result_text(failed), ""))
        self.assertFalse(smoke.call_passed(call, rpc, smoke.result_text(rpc), ""))
        self.assertTrue(smoke.call_passed({"expect": ""}, failed, smoke.result_text(failed), ""), "as before")
        self.assertTrue(smoke.call_passed({"expect": "ENOENT", "expect_error": True}, failed, "ENOENT: no such", "ENOENT"))
        with self.assertRaises(ValueError):
            smoke.call_flags({"calls": [{"tool": "x", "expect_ok": True, "expect_error": True}]})
        for name in sorted(p.parent.name for p in (ROOT / "servers").glob("*/smoke.json")):
            smoke.call_flags(json.loads((ROOT / "servers" / name / "smoke.json").read_text()))

    def test_annotations_on_github_actions(self):
        import contextlib
        import io
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), contextlib.redirect_stdout(out):
            self.run_smoke(self.spec(limited=99), "--upstream-retries", "1")
        self.assertIn("::warning title=smoke duckduckgo (axross) upstream rate-limited::tools/call web_search: skipped",
                      out.getvalue())
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "FAKE_DOWN": "1"}), contextlib.redirect_stdout(out):
            self.run_smoke(self.spec())
        self.assertIn("::error title=smoke duckduckgo (axross)::", out.getvalue())
        self.assertIn("%0Afailed: tools/call web_search expected", out.getvalue())

    def test_list_only_starts_without_the_secrets(self):
        """The CI's start step passes no --var: a ${VAR} of the spec is empty there, not a crash."""
        spec = ROOT / "servers/brave-search/smoke.json"
        with self.assertRaises(KeyError):  # the real calls still need every variable given
            smoke.main(["--engine", str(self.engine), "--image", "fake", "--spec", str(spec)])
        tools = self.tmp / "tools.json"
        tools.write_text(json.dumps({"tools": ["news_search", "web_search"]}))
        with mock.patch.dict(os.environ, {"FAKE_TOOLS": "news_search,web_search"}):
            status, report = self.run_smoke(spec, "--list-only", "--tools-file", str(tools))
        self.assertEqual(status, 0, report)
        self.assertIn("BRAVE_API_KEY", self.log.read_text(), "passed, empty")

    @unittest.skipIf(mcp is None, "the servers' requirements are not installed")
    def test_brave_search_starts_without_its_key(self):
        """The CI step "Start with the hardened run line" for brave-search, with the real server."""
        status, report = self.run_smoke(ROOT / "servers/brave-search/smoke.json", "--list-only", "--tools-file",
                                        str(ROOT / "servers/brave-search/tools.json"),
                                        image="local/sandbox-ai-mcp-brave-search:ci")
        self.assertEqual(status, 0, report)
        self.assertEqual(sorted(report["tools"]), ["news_search", "web_search"])

    def test_a_fresh_mount_is_an_empty_writable_folder_of_its_own(self):
        """A server that keeps its data in a mounted folder (a note, a memory) writes into a new empty folder in its
        smoke run, never into the repository's fixtures; the folder is gone afterwards."""
        import contextlib
        import io
        import re
        spec = self.spec(mounts=[{"target": "/data", "fresh": True, "writable": True}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status, report = self.run_smoke(spec, "--print-argv")
        self.assertEqual(status, 0, report)
        argv = json.loads(re.search(r"^argv: (.*)$", out.getvalue(), re.M).group(1))
        volumes = [a for a in argv if a.startswith("--volume=")]
        self.assertEqual(len(volumes), 1, argv)
        host, target, mode = volumes[0].removeprefix("--volume=").rsplit(":", 2)
        self.assertEqual((target, mode), ("/data", "rw"))
        self.assertIn("--user=0:0", argv)
        self.assertTrue(os.path.basename(host).startswith("smoke-duckduckgo-"), host)
        self.assertFalse(os.path.exists(host), "the fresh folder is removed after the run")
        for bad in ({"target": "/data", "fresh": True},  # never read-only: it starts empty
                    {"target": "/data", "fresh": True, "writable": True, "host": "/srv"}, {"target": "/data"}):
            with self.subTest(mount=bad), self.assertRaises(ValueError):
                smoke.spec_mounts({"name": "x", "mounts": [bad]}, {}, [])
        fresh = []
        self.assertEqual(smoke.spec_mounts({"name": "x", "mounts": [{"target": "/work", "host": "${FIXTURES}"}]},
                                           {"FIXTURES": "/f"}, fresh), [("/f", "/work", False)])
        self.assertEqual(fresh, [])

    def test_a_fresh_mount_can_be_seeded_with_files_and_links(self):
        fresh = []
        mounts = smoke.spec_mounts({"name": "x", "mounts": [{
            "target": "/work", "fresh": True, "writable": True,
            "seed": [{"path": "docs/a.md", "text": "# A\n"}, {"path": "escape", "symlink": "/etc"}]}]}, {}, fresh)
        self.addCleanup(lambda: [__import__("shutil").rmtree(f, True) for f in fresh])
        host = mounts[0][0]
        self.assertEqual(Path(host, "docs/a.md").read_text(), "# A\n")
        self.assertEqual(os.readlink(os.path.join(host, "escape")), "/etc")
        # Folders a seed makes are writable by the container's user, whatever the umask (0755 left a server under
        # Docker, another user, unable to move a seeded file: files' smoke failed at delete with EACCES).
        self.assertEqual(os.stat(os.path.join(host, "docs")).st_mode & 0o777, 0o777)
        for bad in ([{"path": "../x", "text": ""}], [{"path": "/x", "text": ""}], [{"path": "x"}],
                    [{"path": "x", "text": "", "symlink": "/"}], {"path": "x"}, [{"path": "a//b", "text": ""}]):
            with self.subTest(seed=bad), self.assertRaises(ValueError):
                smoke.spec_mounts({"name": "x", "mounts": [{"target": "/w", "fresh": True, "writable": True,
                                                            "seed": bad}]}, {}, fresh)

    def test_a_seeded_fresh_mount_may_be_read_only(self):
        fresh = []
        self.addCleanup(lambda: [__import__("shutil").rmtree(f, True) for f in fresh])
        mounts = smoke.spec_mounts({"name": "x", "mounts": [{
            "target": "/work", "fresh": True, "seed": [{"path": "src/a.py", "text": "def a(): pass\n"}]}]}, {}, fresh)
        self.assertEqual(mounts, [(fresh[0], "/work", False)])
        self.assertEqual(Path(fresh[0], "src/a.py").read_text(), "def a(): pass\n")
        argv = smoke.run_command("x", "img", mounts=mounts)
        self.assertIn(f"--volume={fresh[0]}:/work:ro", argv)
        with self.assertRaises(ValueError):  # an empty folder read-only is of no use
            smoke.spec_mounts({"name": "x", "mounts": [{"target": "/work", "fresh": True, "seed": []}]}, {}, fresh)

    def test_list_only_mounts_no_fresh_folder(self):
        spec = self.spec(mounts=[{"target": "/data", "fresh": True, "writable": True}])
        before = set(Path(tempfile.gettempdir()).glob("smoke-duckduckgo-*"))
        status, report = self.run_smoke(spec, "--list-only")
        self.assertEqual(status, 0, report)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("smoke-duckduckgo-*")), before)

    def test_the_bwrap_usage_is_explained(self):
        hint = smoke.failure_hint("sandbox-ai-bwrap", "usage: bwrap [OPTIONS...] [--] COMMAND [ARGS...]\n")
        self.assertIn("--args", hint)
        self.assertIsNone(smoke.failure_hint("sandbox-ai-podman", "usage: bwrap"))


DIGEST = "sha256:" + "ab" * 32
SHA = "cd" * 32


class BubblewrapEgress(unittest.TestCase):
    """sandbox-ai's mcp_rootfs refuses a server with network whose definition has no egress rules ("a server with
    network has no egress rules: it would reach your network"): every Bubblewrap smoke of a server with network failed
    so (CI run 44944513147, 2026-11-21, sandbox-ai 0.1.188). The smoke runner writes the definition as sandbox-ai's
    mcp start does: with the egress of the server's network plan (mcp.server_network)."""

    def fake_checkout(self, plans):
        written = {}

        class Rootfs:
            @staticmethod
            def install(archive, sha256):
                return "/tree"

            @staticmethod
            def bwrap_command(path, definition):
                written.update(json.loads(Path(path).read_text()))
                return ["bwrap", path]

        class Mcp:
            IMAGE_KEYS = None

            @staticmethod
            def validated_image(definition, where):
                return definition

            @staticmethod
            def rootfs_module():
                return Rootfs

            @staticmethod
            def server_network(name, definition):
                plans.append(definition)
                reaches = definition["network"] != "none"
                return {"egress": {"kind": "internet", "hosts": [], "allow_private": [], "allow_tcp": []}
                        if reaches else None}

        return Mcp, written

    def run_bwrap(self, network):
        plans = []
        mcp, written = self.fake_checkout(plans)
        meta = {"sha256": "a" * 64, "entrypoint": ["/srv"], "user": 10001}
        with mock.patch.object(smoke, "load_module", return_value=mcp), \
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": tempfile.mkdtemp()}):
            smoke.sandbox_ai_argv("sandbox-ai-bwrap", "/checkout", "image", network, [], {}, "rootfs.tar.gz", meta)
        return plans, written

    def test_a_server_with_network_gets_the_egress_of_its_plan(self):
        plans, written = self.run_bwrap("allowlist")
        self.assertEqual(written["egress"], {"kind": "internet", "hosts": [], "allow_private": [], "allow_tcp": []})
        self.assertEqual(plans[0]["network"], "full")
        self.assertIn("rootfs", plans[0], "the plan of the definition that runs")

    def test_a_server_without_network_gets_none(self):
        _, written = self.run_bwrap("none")
        self.assertIsNone(written.get("egress"))

    @unittest.skipUnless(os.environ.get("SANDBOX_AI_CHECKOUT"), "needs SANDBOX_AI_CHECKOUT (a sandbox-ai checkout)")
    def test_sandbox_ai_s_own_plan_has_egress_rules_for_a_rootfs_server(self):
        mcp = smoke.load_module(os.path.join(os.environ["SANDBOX_AI_CHECKOUT"], "sandbox", "mcp.py"), "mcp_for_egress")
        if not hasattr(mcp, "server_network"):
            self.skipTest("a sandbox-ai before network plans")
        definition = {"network": "full", "env": [], "mounts": [], "rootfs": {
            "path": "/tree", "sha256": "a" * 64, "entrypoint": ["/srv"], "user": 10001, "workdir": "/tmp", "env": {}}}
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": smoke.internet_defaults(tempfile.mkdtemp())}):
            egress = mcp.server_network("smoke", definition).get("egress")
        if egress is None and not hasattr(mcp, "egress_of"):
            self.skipTest("a sandbox-ai before egress rules")
        # (egress-all: the session's, or - where the defaults say internet, as the smoke's do - the internet, as the
        # guard reads them for each connection)
        self.assertEqual(egress["kind"], "session")
        guard = smoke.load_module(os.path.join(os.environ["SANDBOX_AI_CHECKOUT"], "sandbox", "mcp_egress.py"),
                                  "mcp_egress_for_egress")
        self.assertEqual(guard.resolved(egress)["kind"], "internet")


class EgressRefused(unittest.TestCase):
    """sandbox-ai 0.1.188's mcp_rootfs reads only the first line of bwrap's --info-fd JSON, which bwrap writes over
    several lines, so it refuses the egress of every Bubblewrap server with network ("sandbox-ai mcp: egress: MCP
    server refused: Expecting property name ...") - and the server, never given its network, still answered (CI run
    44946235584): a server whose smoke makes no network call passed. A run sandbox-ai refused is a failed run."""

    LINE = "sandbox-ai mcp: egress: MCP server refused: Expecting property name enclosed in double quotes: line 2"

    def test_a_refusal_of_sandbox_ai_fails_the_run(self):
        stderr = "INFO start\n" + self.LINE + "\nINFO Processing request\n"
        self.assertEqual(smoke.egress_refusal("sandbox-ai-bwrap", stderr), self.LINE)
        self.assertEqual(smoke.egress_refusal("sandbox-ai-podman", stderr), self.LINE)

    def test_nothing_else_is_one(self):
        self.assertIsNone(smoke.egress_refusal("sandbox-ai-bwrap", "INFO Processing request\n"))
        self.assertIsNone(smoke.egress_refusal("axross", self.LINE), "axross has its own egress")
        self.assertIsNone(smoke.egress_refusal("sandbox-ai-bwrap", "a tool said: " + self.LINE))


class CatalogOfWhatPassed(unittest.TestCase):
    """The catalog job: ci_results.py picks the servers, make_catalog.py --only writes their entries alone."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "hub"
        shutil.copytree(ROOT, self.root, ignore=shutil.ignore_patterns(".git", "__pycache__", "candidates"))
        self.ci = self.tmp / "ci-digests"
        os.environ.pop("GITHUB_ACTIONS", None)
        os.environ.pop("GITHUB_STEP_SUMMARY", None)

    def artifact(self, name, passed=True, skipped=False, bwrap=True, **report_changes):
        """What the image job of NAME uploads (ci-NAME, merged into one folder); bwrap=False: its Bubblewrap smoke
        failed, so the job left its rootfs out (and passed, for Podman alone)."""
        image = f"ghcr.io/c0decave/sandbox-ai-mcp-{name}"
        pinned = f"{image}@{DIGEST}"
        folder = self.ci / "rootfs-out"
        folder.mkdir(parents=True, exist_ok=True)
        (self.ci / f"digest-{name}.json").write_text(json.dumps({"name": name, "image": image, "digest": DIGEST}))
        rootfs_file = folder / f"rootfs-{name}.json"
        rootfs_file.unlink(missing_ok=True)
        (folder / f"rootfs-{name}.json").write_text(json.dumps({
            "name": name, "image": pinned, "sha256": SHA, "size": 10, "user": 10001, "workdir": "/tmp", "env": {},
            "url": f"https://github.com/c0decave/sandbox-ai-mcp/releases/download/rootfs-{name}-cdcd/rootfs-{name}.tar.gz",
            "entrypoint": ["/opt/venv/bin/python", "-I", "-u", "/opt/mcp/server.py"]}))
        for runner in sign.RUNNERS:
            checks = [{"check": "tools/list", "ok": True}, {"check": "tools.json", "ok": True}]
            if skipped:
                checks.append({"check": "tools/call web_search", "ok": True, "skipped": "upstream rate-limited"})
            checks.append({"check": "tools/call web_search", "ok": True})  # the refused call
            report = {"name": name, "image": pinned, "runner": runner, "network": "full", "ok": True,
                      "checks": checks, **({"rootfs_sha256": SHA} if runner.endswith("bwrap") else {}),
                      **({"host_init": "none", "podman_init": False} if runner == sign.NO_HOST_INIT else {}),
                      **report_changes}
            if runner.endswith("bwrap") and not bwrap:
                report.update(ok=False, exception="RuntimeError: initialize: the server closed stdout (exit 1)")
                rootfs_file.unlink()
            (self.ci / f"smoke-{name}-{runner}.json").write_text(json.dumps(report))
        if passed:
            (self.ci / f"result-{name}.json").write_text(json.dumps({"name": name, "passed": True}))

    def results(self):
        out = self.tmp / "passed.txt"
        status = ci_results.main([str(self.ci), "--root", str(self.root), "--out", str(out)])
        return status, out.read_text().split() if out.exists() else []

    def test_only_the_servers_that_passed(self):
        self.artifact("duckduckgo", skipped=True)
        self.artifact("telegram-user", bwrap=False)                    # Podman only: its Bubblewrap smoke failed
        self.artifact("web-fetch", passed=False)                     # a later step failed
        self.artifact("searxng", ok=False)                             # a smoke report failed
        self.artifact("telegram", image="ghcr.io/c0decave/sandbox-ai-mcp-telegram@sha256:" + "00" * 32)
        status, passed = self.results()
        self.assertEqual((status, passed), (0, ["duckduckgo", "telegram-user"]))  # brave-search etc.: nothing at all

    def test_nothing_passed_no_catalog(self):
        self.artifact("searxng", passed=False)
        self.assertEqual(self.results(), (1, []))
        self.ci.mkdir(exist_ok=True)
        self.assertEqual(ci_results.main([str(self.tmp / "none"), "--root", str(self.root)]), 1)

    def test_make_catalog_only_leaves_the_others_pending(self):
        self.artifact("duckduckgo")
        self.artifact("telegram-user", bwrap=False)
        self.artifact("web-fetch", passed=False)
        digests = json.loads((self.root / "digests.json").read_text())
        digests["images"]["telegram"] = "sha256:" + "11" * 32          # an older digest this run does not vouch for
        (self.root / "digests.json").write_text(json.dumps(digests))
        make = [sys.executable, str(self.root / "scripts/make_catalog.py"), "--root", str(self.root)]
        done = subprocess.run([*make, "--ci-digests", str(self.ci), "--only", "duckduckgo", "telegram-user",
                               "--write-digests"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        catalog = json.loads((self.root / "catalog.json").read_text())
        pinned = {e["name"]: e.get("digest") for e in catalog["entries"]}
        self.assertEqual({n for n, d in pinned.items() if d}, {"duckduckgo", "telegram-user"})
        self.assertEqual(set(json.loads((self.root / "rootfs.json").read_text())["rootfs"]), {"duckduckgo"})
        self.assertEqual(set(catalog["pending"]), set(pinned) - {"duckduckgo", "telegram-user"})
        check = subprocess.run([*make, "--check", "--allow-pending"], capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        for wrong in (["--only", "web-fetch", "nope"], ["--only", "telegram"]):
            done = subprocess.run([*make, "--ci-digests", str(self.ci), *wrong], capture_output=True, text=True)
            self.assertEqual(done.returncode, 1, wrong)
        # What the catalog job hands over is signable with these reports (sign_catalog's check, without a key).
        self.assertEqual(sign.problems_of(self.root, self.ci), [])
        self.assertEqual(sign.skipped_calls(self.ci, ["duckduckgo"]), [])

    def test_sign_catalog_takes_a_skipped_real_call_but_nothing_else_skipped(self):
        self.artifact("duckduckgo", skipped=True)
        pinned = f"ghcr.io/c0decave/sandbox-ai-mcp-duckduckgo@{DIGEST}"
        problems = lambda: sign.server_problems(self.ci, "duckduckgo", pinned, SHA, "allowlist")  # noqa: E731
        self.assertEqual(problems(), [])
        self.assertEqual(len(sign.skipped_calls(self.ci, ["duckduckgo"])), 3)  # one per runner
        self.artifact("duckduckgo", checks=[{"check": "tools/list", "ok": True}, {"check": "tools/call x", "ok": True},
                                            {"check": "tools.json", "ok": True, "skipped": "upstream rate-limited"}])
        self.assertIn("skipped a check other than a tool call", problems()[0])
        self.artifact("duckduckgo", checks=[{"check": "tools.json", "ok": True},
                                            {"check": "tools/call web_search", "ok": False}])  # "ok" of the report lies
        self.assertIn("failed", problems()[0])
        self.artifact("duckduckgo", checks=[{"check": "tools.json", "ok": True},
                                            {"check": "tools/call web_search", "ok": True,
                                             "skipped": "upstream rate-limited"}])
        self.assertIn("made no tool call", problems()[0], "a skipped call is not a call that ran")


class WorkflowCatalogOfWhatPassed(unittest.TestCase):
    def test_the_catalog_job_runs_when_servers_failed(self):
        workflow = (ROOT / ".github/workflows/build.yml").read_text()
        catalog = workflow[workflow.index("\n  catalog:"):]
        self.assertIn("!cancelled() && needs.test.result == 'success'", catalog)
        self.assertIn("scripts/ci_results.py ci-digests --out passed.txt", catalog)
        self.assertIn("--only $(cat passed.txt)", catalog)
        image = workflow[workflow.index("\n  image:"):workflow.index("\n  catalog:")]
        self.assertIn("if: always() && github.event_name != 'pull_request'", image)
        self.assertIn("result-${{ matrix.server }}.json", image.split("- name: Result", 1)[1])
        start = image.split("- name: Start with the hardened run line", 1)[1].split("- name:", 1)[0]
        self.assertIn("--list-only", start)


class FakeMcp:
    """A stand-in for sandbox-ai's mcp.py: what the smoke asks of it is recorded."""

    IMAGE_KEYS = None

    def __init__(self, with_plan=True, with_connection=True):
        self.calls = []
        if with_plan:
            self.server_network = self._server_network
        if with_connection:
            self.connection_command = self._connection_command

    def validated_image(self, definition, where):
        return definition

    def image_command(self, plan_or_definition):
        self.calls.append(("image_command", plan_or_definition))
        return ["podman", "run", "--image-command"]

    def _server_network(self, name, definition):
        self.calls.append(("server_network", name, definition))
        return {"server": name, "definition": definition, "egress": None}

    def _connection_command(self, plan):
        self.calls.append(("connection_command", plan))
        return ["python3", "-I", "mcp_egress.py", "--", "podman", "run", "--connection-command"]


class RunLineFromThePlan(unittest.TestCase):
    """What sandbox-ai runs for a connection is mcp.connection_command of the server's network plan (mcp.server_network):
    a server with network runs behind mcp_egress.py's guard, which gives it its DNS and its way out (the bare podman
    run line has neither: crt.sh was not resolved in the smoke runs of sandbox-ai 0.2.81's code). An older checkout:
    the run line of the plan (before connection_command), of the definition itself (before network plans)."""

    def test_the_run_line_is_the_connection_command_of_the_plan(self):
        mcp = FakeMcp()
        definition = {"network": "full", "image": "i"}
        self.assertEqual(smoke.image_command(mcp, definition, "duckduckgo")[-1], "--connection-command")
        self.assertEqual([call[0] for call in mcp.calls], ["server_network", "connection_command"])
        self.assertEqual(mcp.calls[0][1:], ("duckduckgo", definition))
        self.assertEqual(mcp.calls[1][1]["server"], "duckduckgo", "the plan, not the definition")

    def test_a_checkout_without_connection_command_gets_the_run_line_of_the_plan(self):
        mcp = FakeMcp(with_connection=False)
        self.assertEqual(smoke.image_command(mcp, {"network": "none"})[-1], "--image-command")
        self.assertEqual([call[0] for call in mcp.calls], ["server_network", "image_command"])
        self.assertEqual(mcp.calls[1][1]["server"], "smoke", "a plan (server_network's)")

    def test_a_checkout_before_network_plans_gets_the_run_line_of_the_definition(self):
        mcp = FakeMcp(with_plan=False, with_connection=False)
        definition = {"network": "none"}
        self.assertEqual(smoke.image_command(mcp, definition)[-1], "--image-command")
        self.assertEqual(mcp.calls, [("image_command", definition)])

    def run_podman(self, network, **options):
        """(the fake mcp, argv, environment, XDG_CONFIG_HOME while it ran) of the Podman runner."""
        mcp = FakeMcp()
        with mock.patch.object(smoke, "load_module", return_value=mcp), \
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": tempfile.mkdtemp()}):
            argv, env, _ = smoke.sandbox_ai_argv("sandbox-ai-podman", "/checkout", "image", network, [], {},
                                                 **options)
            config_home = os.environ.get("XDG_CONFIG_HOME")
        return mcp, argv, env, config_home

    def test_the_podman_runner_starts_the_connection_command(self):
        mcp, argv, _, _ = self.run_podman("full")
        self.assertEqual(argv[-1], "--connection-command")
        self.assertEqual(mcp.calls[0][2]["network"], "full")

    def test_a_server_with_network_goes_to_the_internet(self):
        """sandbox-ai 0.2.81 keeps an MCP server of the network egress-all to its session unless your defaults say
        internet (mcp_egress_default): a smoke run has no session, so crt.sh was not even resolved. The smoke says
        internet in a defaults file of its own (below XDG_CONFIG_HOME, which sandbox-ai reads); no network: none."""
        for network in ("full", "allowlist"):
            with self.subTest(network=network):
                before = os.environ.get("XDG_CONFIG_HOME")
                _, _, env, config_home = self.run_podman(network)
                defaults = Path(env["XDG_CONFIG_HOME"]) / "sandbox-ai" / "defaults.json"
                self.assertEqual(json.loads(defaults.read_text()), {"mcp_egress_default": "internet"})
                self.assertEqual(config_home, env["XDG_CONFIG_HOME"], "set where sandbox-ai reads it")
                self.assertNotEqual(config_home, before)
        before = os.environ.get("XDG_CONFIG_HOME")
        _, _, env, config_home = self.run_podman("none")
        self.assertEqual(config_home, before)
        self.assertEqual(env.get("XDG_CONFIG_HOME"), before)

    def run_bwrap(self, network, **options):
        plans = []
        mcp, written = BubblewrapEgress().fake_checkout(plans)
        meta = {"sha256": "a" * 64, "entrypoint": ["/srv"], "user": 10001}
        with mock.patch.object(smoke, "load_module", return_value=mcp), \
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": tempfile.mkdtemp()}):
            _, env, _ = smoke.sandbox_ai_argv("sandbox-ai-bwrap", "/checkout", "image", network, [], {},
                                              "rootfs.tar.gz", meta, **options)
        return plans, env

    def test_a_bubblewrap_server_with_network_goes_to_the_internet_too(self):
        _, env = self.run_bwrap("full")
        defaults = Path(env["XDG_CONFIG_HOME"]) / "sandbox-ai" / "defaults.json"
        self.assertEqual(json.loads(defaults.read_text()), {"mcp_egress_default": "internet"})

    def test_a_local_target_is_opened_as_a_pentester_opens_it(self):
        """sandbox-ai's egress guard keeps a server with network out of your network: a server whose own target runs on
        this machine gets that address allowed (mcp add --allow-private ADDRESS/32) in its definition."""
        mcp, _, _, _ = self.run_podman("full", allow_private=["172.17.0.1/32"])
        self.assertEqual(mcp.calls[0][2]["allow_private"], ["172.17.0.1/32"])
        mcp, _, _, _ = self.run_podman("full")
        self.assertNotIn("allow_private", mcp.calls[0][2], "no target: nothing of your network")
        mcp, _, _, _ = self.run_podman("none", allow_private=["172.17.0.1/32"])
        self.assertNotIn("allow_private", mcp.calls[0][2], "no network, nothing to allow")

    def test_the_bubblewrap_definition_gets_the_local_target_too(self):
        plans, _ = self.run_bwrap("full", allow_private=["::1/128"])
        self.assertEqual(plans[0]["allow_private"], ["::1/128"])

    def test_the_target_comes_from_the_command_line(self):
        """--allow-private ADDRESS (repeatable) becomes ADDRESS/32 (/128 for an IPv6 address)."""
        seen = {}

        def fake_argv(runner, checkout, image, network, mounts, env, rootfs=None, meta=None, resources=None,
                      allow_private=None):
            seen["allow_private"] = allow_private
            raise ValueError("stop here")

        spec = Path(tempfile.mkdtemp()) / "smoke.json"
        self.addCleanup(shutil.rmtree, spec.parent, True)
        spec.write_text(json.dumps({"name": "x", "network": "full", "calls": []}))
        base = ["--runner", "sandbox-ai-podman", "--sandbox-ai", "/checkout", "--image", "i", "--spec", str(spec)]
        with mock.patch.object(smoke, "sandbox_ai_argv", fake_argv), contextlib.redirect_stdout(io.StringIO()):
            smoke.main(base + ["--allow-private", "10.88.0.1", "--allow-private", "fd00::1"])
            self.assertEqual(seen["allow_private"], ["10.88.0.1/32", "fd00::1/128"])
            smoke.main(base)
            self.assertIsNone(seen["allow_private"])


@unittest.skipUnless(os.environ.get("SANDBOX_AI_CHECKOUT"), "needs SANDBOX_AI_CHECKOUT (a sandbox-ai checkout)")
class RunLineOfSandboxAi(unittest.TestCase):
    """The same with sandbox-ai's own code (mcp.py of the checkout): its guard in front of a server with network."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"SANDBOX_AI_INIT_BINARY": "/usr/libexec/podman/catatonit",
                                               "XDG_DATA_HOME": tempfile.mkdtemp()})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.checkout = os.environ["SANDBOX_AI_CHECKOUT"]
        self.image = f"ghcr.io/c0decave/sandbox-ai-mcp-duckduckgo@{DIGEST}"

    @staticmethod
    def guard_config(argv):
        import base64
        return json.loads(base64.urlsafe_b64decode(argv[argv.index("--internal-egress-guard") + 1]))

    def test_a_server_with_network_runs_behind_sandbox_ais_egress_guard(self):
        argv, _, _ = smoke.sandbox_ai_argv("sandbox-ai-podman", self.checkout, self.image, "full", [], {})
        self.assertEqual(argv[1:4], ["-I", str(Path(self.checkout) / "sandbox" / "mcp_egress.py"),
                                     "--internal-egress-guard"], argv[:4])
        self.assertEqual(argv[argv.index("--") + 1:argv.index("--") + 3], ["podman", "run"])
        config = self.guard_config(argv)
        self.assertEqual(json.loads(Path(config["defaults"]).read_text()), {"mcp_egress_default": "internet"})
        egress = smoke.load_module(str(Path(self.checkout) / "sandbox" / "mcp_egress.py"), "mcp_egress_for_smoke")
        self.assertEqual(egress.resolved(config)["kind"], "internet", "as the guard reads it for each connection")
        argv, _, _ = smoke.sandbox_ai_argv("sandbox-ai-podman", self.checkout, self.image, "none", [], {})
        self.assertEqual(argv[:2], ["podman", "run"], "no network: no guard")

    def test_the_local_target_reaches_the_guard(self):
        argv, _, _ = smoke.sandbox_ai_argv("sandbox-ai-podman", self.checkout, self.image, "full", [], {},
                                           allow_private=["172.17.0.1/32"])
        self.assertEqual(self.guard_config(argv)["allow_private"], ["172.17.0.1/32"])
        argv, _, _ = smoke.sandbox_ai_argv("sandbox-ai-podman", self.checkout, self.image, "full", [], {})
        self.assertEqual(self.guard_config(argv)["allow_private"], [], "no target: nothing of your network")


class WorkflowRunner(unittest.TestCase):
    def test_the_runner_has_what_the_run_lines_need(self):
        """catatonit (Podman's --init, from the host), nftables (the egress guard loads rules into a namespace), and no
        Microsoft package source (it answered 403 and broke apt)."""
        workflow = (ROOT / ".github/workflows/build.yml").read_text()
        step = workflow.split("- name: Bubblewrap, slirp4netns, pasta", 1)[1].split("\n      - name:", 1)[0]
        for package in ("bubblewrap", "slirp4netns", "passt", "catatonit", "nftables"):
            self.assertRegex(step, rf"apt-get install [^\n]*\b{package}\b")
        self.assertIn("/etc/apt/sources.list.d/microsoft-prod", step)
        self.assertLess(step.index("microsoft-prod"), step.index("apt-get update"), "removed before apt reads it")

    def test_the_toolchain_runner_leaves_the_microsoft_source_out_too(self):
        workflow = (ROOT / ".github/workflows/toolchains.yml").read_text()
        step = workflow.split("- name: Bubblewrap, xz, gpg", 1)[1].split("\n      - name:", 1)[0]
        self.assertLess(step.index("microsoft-prod"), step.index("apt-get update"))


if __name__ == "__main__":
    unittest.main()
