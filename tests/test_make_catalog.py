"""Tests of scripts/make_catalog.py (standard library unittest).

    python3 -m unittest discover -s tests -v
    AXROSS_DIR=/path/to/axross /path/to/axross/.venv/bin/python -m unittest discover -s tests

With AXROSS_DIR the catalogs are also read by axross's own validator.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("make_catalog", HUB / "scripts" / "make_catalog.py")
mc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mc)

D1 = "sha256:" + "1" * 64
D2 = "sha256:" + "ab" * 32


class Hub:
    """A copy of the hub's servers/ in a temporary folder, with a digests.json
    that has no image published yet."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copytree(HUB / "servers", self.root / "servers",
                        ignore=shutil.ignore_patterns("src", "LICENSES", "*.txt", "*.in"))
        self.names = sorted(p.parent.name for p in (self.root / "servers").glob("*/server.json"))
        # Every test starts unpublished, whatever the hub's own digests.json
        # holds by now (it held only nulls when these tests were written).
        digests = json.loads((HUB / "digests.json").read_text())
        digests["images"] = {name: None for name in self.names}
        (self.root / "digests.json").write_text(json.dumps(digests, indent=2) + "\n")

    def run(self, *args: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mc.main(["--root", str(self.root), *args])
        return code, out.getvalue() + err.getvalue()

    def ci_file(self, name: str, digest: str, image: str | None = None) -> Path:
        folder = self.root / "ci"
        folder.mkdir(exist_ok=True)
        path = folder / f"digest-{name}.json"
        path.write_text(json.dumps({"name": name, "image": image or mc.IMAGE_PREFIX + name,
                                    "digest": digest}))
        files = [item["path"] for item in (self.server(name).get("endpoint") or {}).get("files") or []]
        if files and image is None:  # an endpoint entry's image: the job records the files it hands out too
            self.files_file(name, digest, {path: "e" * 64 for path in files})
        return path

    def files_file(self, name: str, digest: str, files: dict) -> Path:
        folder = self.root / "ci"
        folder.mkdir(exist_ok=True)
        path = folder / f"files-{name}.json"
        path.write_text(json.dumps({"name": name, "image": mc.IMAGE_PREFIX + name, "digest": digest,
                                    "files": files}))
        return path

    def server(self, name: str) -> dict:
        return json.loads((self.root / "servers" / name / "server.json").read_text())

    def set_server(self, name: str, data: dict) -> None:
        (self.root / "servers" / name / "server.json").write_text(json.dumps(data))

    def catalog(self) -> dict:
        return json.loads((self.root / "catalog.json").read_text())

    def close(self) -> None:
        self.tmp.cleanup()


class MakeCatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.hub = Hub()
        self.addCleanup(self.hub.close)

    # -- happy path --------------------------------------------------------------------

    def test_the_limits_of_the_smoke_runs_go_into_rootfs_json(self):
        """What a published server's smoke runs had beyond the defaults (servers/NAME/smoke.json) is what sandbox-ai's
        mcp add applies: rootfs.json's "limits"; a pending server's are left out, a server without any too."""
        first, second = self.hub.names[0], self.hub.names[1]
        (self.hub.root / "servers" / first / "smoke.json").write_text(json.dumps(
            {"name": first, "memory": "2g", "pids": 512, "tmp": "768m", "cpus": 2, "calls": []}))
        (self.hub.root / "servers" / second / "smoke.json").write_text(json.dumps({"name": second, "calls": []}))
        self.hub.ci_file(first, D1)
        self.hub.ci_file(second, D1)
        code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"), "--write-digests")
        self.assertEqual(code, 0, text)
        rootfs = json.loads((self.hub.root / "rootfs.json").read_text())
        self.assertEqual(rootfs["limits"], {first: {"memory": "2g", "cpus": 2, "pids": 512, "tmp": "768m"}})
        (self.hub.root / "servers" / first / "smoke.json").write_text(json.dumps(
            {"name": first, "memory": "1g", "tmp": "2g", "calls": []}))
        code, text = self.hub.run()
        self.assertEqual(code, 1, text)
        self.assertIn("tmp must not be more than the memory", text)

    def test_all_digests_give_a_pinned_catalog(self):
        for name in self.hub.names:
            self.hub.ci_file(name, D1)
        code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"), "--write-digests")
        self.assertEqual(code, 0, text)
        catalog = self.hub.catalog()
        self.assertEqual(catalog["state"], "pinned")
        self.assertNotIn("pending", catalog)
        self.assertEqual([e["name"] for e in catalog["entries"]], self.hub.names)
        for entry in catalog["entries"]:
            self.assertEqual(entry["digest"], D1)
            self.assertEqual(entry["image"], mc.IMAGE_PREFIX + entry["name"])
            self.assertEqual(list(entry), [k for k in mc.ENTRY_KEYS if k in entry])
        self.assertEqual(json.loads((self.hub.root / "digests.json").read_text())["images"],
                         {n: D1 for n in self.hub.names})
        code, text = self.hub.run("--check")
        self.assertEqual(code, 0, text)

    def test_the_committed_catalog_is_current(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = mc.main(["--root", str(HUB), "--check", "--allow-pending"])
        self.assertEqual(code, 0, out.getvalue())

    def test_writing_twice_gives_the_same_bytes(self):
        self.hub.run()
        first = (self.hub.root / "catalog.json").read_bytes()
        self.hub.run()
        self.assertEqual(first, (self.hub.root / "catalog.json").read_bytes())

    # -- sad path ----------------------------------------------------------------------

    def test_missing_digests_are_pending_and_fail_the_check(self):
        self.hub.ci_file(self.hub.names[0], D2)
        code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"))
        self.assertEqual(code, 0, text)
        catalog = self.hub.catalog()
        self.assertEqual(catalog["state"], "pending-digests")
        self.assertEqual(catalog["pending"], self.hub.names[1:])
        self.assertIn("PENDING", catalog["description"])
        pinned = [e for e in catalog["entries"] if "digest" in e]
        self.assertEqual([e["name"] for e in pinned], self.hub.names[:1])
        code, text = self.hub.run("--check")
        self.assertEqual(code, 1)
        self.assertIn("digests pending", text)

    def test_a_stale_catalog_fails_the_check(self):
        self.hub.run()
        data = self.hub.server("web-fetch")
        data["title"] = "Nmap (changed)"
        self.hub.set_server("web-fetch", data)
        code, text = self.hub.run("--check", "--allow-pending")
        self.assertEqual(code, 1)
        self.assertIn("not what servers", text)

    def test_a_malformed_digest_in_digests_json_is_refused(self):
        path = self.hub.root / "digests.json"
        data = json.loads(path.read_text())
        data["images"]["web-fetch"] = "sha256:1234"
        path.write_text(json.dumps(data))
        code, text = self.hub.run()
        self.assertEqual(code, 1)
        self.assertIn("is not sha256", text)
        self.assertFalse((self.hub.root / "catalog.json").exists())

    def test_a_ci_digest_for_another_image_is_refused(self):
        self.hub.ci_file("web-fetch", D1, image="ghcr.io/someone/else")
        code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"))
        self.assertEqual(code, 1)
        self.assertIn("is not ghcr.io/c0decave/sandbox-ai-mcp-web-fetch", text)

    def test_a_digest_inside_server_json_is_refused(self):
        data = self.hub.server("web-fetch")
        data["digest"] = D1
        self.hub.set_server("web-fetch", data)
        code, text = self.hub.run()
        self.assertEqual(code, 1)
        self.assertIn("belongs in digests.json", text)

    def test_unknown_keys_and_bad_mounts_are_refused(self):
        data = self.hub.server("web-fetch")
        self.hub.set_server("web-fetch", {**data, "command": ["sh"]})
        self.assertIn("unknown keys command", self.hub.run()[1])
        self.hub.set_server("web-fetch", {**data, "mounts": [{"target": "/work/../etc"}]})
        self.assertIn("is not an absolute path", self.hub.run()[1])
        self.hub.set_server("web-fetch", {**data, "mounts": [{"target": "work"}]})
        self.assertEqual(self.hub.run()[0], 1)

    # -- sandbox-ai's own keys: tor and pid1 (axross reads only the keys it knows) -----

    def test_every_server_says_how_it_fares_behind_tor(self):
        """sandbox-ai reads an entry's "tor" ({"support": "yes"|"limited"|"no", "note": TEXT}, sandbox/mcp.py
        tor_support): every server of this catalog names it, a server without network works there (it reaches
        nothing), and one that works only in part or not at all says why."""
        servers = mc.load_servers(HUB)
        self.assertEqual(len(servers), len(self.hub.names))
        for server in servers:
            with self.subTest(server=server["name"]):
                tor = server["tor"]
                self.assertIn(tor["support"], ("yes", "limited", "no"))
                if server["network"] == "none":
                    self.assertEqual(tor["support"], "yes")
                if tor["support"] != "yes":
                    self.assertGreater(len(tor["note"]), 20)
        code, text = self.hub.run()
        self.assertEqual(code, 0, text)
        entries = {e["name"]: e for e in self.hub.catalog()["entries"]}
        self.assertEqual({name: entry["tor"] for name, entry in entries.items()},
                         {server["name"]: server["tor"] for server in servers})
        self.assertEqual(list(entries["exec"])[-2:], ["pid1", "tor"])  # sandbox-ai's keys last

    def test_the_tor_field_is_what_sandbox_ai_reads(self):
        data = self.hub.server("web-fetch")
        for tor, error in (("works", "tor must be"),
                           ({"support": "works"}, "tor: support must be yes, limited or no"),
                           ({"support": "limited"}, "tor: a note must say what does not work"),
                           ({"support": "no", "note": ""}, "tor: a note must say what does not work"),
                           ({"support": "yes", "note": "x" * 601}, "tor: note must be a non-empty text"),
                           ({"support": "yes", "why": "x"}, "tor: unknown keys why")):
            with self.subTest(tor=tor):
                self.hub.set_server("web-fetch", {**data, "tor": tor})
                code, text = self.hub.run()
                self.assertEqual(code, 1, text)
                self.assertIn(error, text)
        self.hub.set_server("web-fetch", {key: value for key, value in data.items() if key != "tor"})
        self.assertIn("web-fetch: tor is missing", self.hub.run()[1])
        files = self.hub.server("files")
        self.hub.set_server("files", {**files, "tor": {"support": "no", "note": "a reason of its own here"}})
        self.assertIn("network none reaches nothing", self.hub.run()[1])

    def test_pid1_is_server_or_left_out(self):
        """The exec server runs as PID 1 of its container ("pid1": "server", sandbox/mcp.py checked_pid1); any
        other value is refused here as sandbox-ai would refuse it."""
        self.assertEqual(self.hub.server("exec")["pid1"], "server")
        self.assertEqual([name for name in self.hub.names if "pid1" in self.hub.server(name)], ["exec"])
        data = self.hub.server("exec")
        for value in ("catatonit", True, "", None):
            with self.subTest(pid1=value):
                self.hub.set_server("exec", {**data, "pid1": value})
                code, text = self.hub.run()
                self.assertEqual(code, 1, text)
                self.assertIn('pid1 must be "server"', text)

    def test_tmp_exec_is_true_or_left_out(self):
        """smali's /tmp may run programs ("tmp_exec": true, sandbox/mcp.py: Podman mounts its /tmp without noexec);
        it is the only server that asks, and any other value is refused here as sandbox-ai would refuse it."""
        self.assertIs(self.hub.server("smali")["tmp_exec"], True)
        self.assertEqual([name for name in self.hub.names if "tmp_exec" in self.hub.server(name)], ["smali"])
        data = self.hub.server("smali")
        for value in (False, "true", 1, None):
            with self.subTest(tmp_exec=value):
                self.hub.set_server("smali", {**data, "tmp_exec": value})
                code, text = self.hub.run()
                self.assertEqual(code, 1, text)
                self.assertIn("tmp_exec must be true", text)

    def test_own_target_servers_say_so_and_keep_network_full(self):
        """frida, burp, gitea, grafana, kubernetes and imap reach a target of the human's own (sandbox-ai 0.2.25: they
        are added with --network targets): "targets": {"note"} beside "network": "full", which axross and an older
        sandbox-ai read as before; any other form, or the key beside another network, is refused."""
        own = [name for name in self.hub.names if "targets" in self.hub.server(name)]
        self.assertEqual(own, ["burp", "frida", "gitea", "grafana", "imap", "kubernetes"])
        for name in own:
            entry = self.hub.server(name)
            self.assertEqual(entry["network"], "full", name)
            self.assertIn(f"sandbox-ai mcp allow {name}", entry["targets"]["note"], name)
        data = self.hub.server("gitea")
        for value, why in (({"note": ""}, "targets: note"), ({"note": "x", "more": 1}, "targets must be"), ("x", "targets must be"),
                           ({"note": "x" * 601}, "targets: note")):
            with self.subTest(targets=value):
                self.hub.set_server("gitea", {**data, "targets": value})
                code, text = self.hub.run()
                self.assertEqual(code, 1, text)
                self.assertIn(why, text)
        self.hub.set_server("gitea", {**data, "network": "none", "tor": {"support": "yes"}})
        code, text = self.hub.run()
        self.assertEqual(code, 1, text)
        self.assertIn("targets goes with network full", text)

    def test_an_own_target_entry_names_the_variables_that_hold_its_target(self):
        """"targets": {"from": [{"variable", "form": url | host-port | host, ...}]} (sandbox-ai 0.2.25: what the human
        gave there is proposed for release): frida, gitea, grafana and imap say where their target is; kubernetes
        (a kubeconfig, a secret) and burp (the scope you test) name none; a variable the entry does not declare, an
        unknown form or a port where it does not belong is refused."""
        wanted = {"frida": ["FRIDA_DEVICE", "FRIDA_ADB_SERVER"], "gitea": ["GITEA_HOST"], "grafana": ["GRAFANA_URL"],
                  "imap": ["IMAP_HOST"]}
        for name in ("burp", "frida", "gitea", "grafana", "imap", "kubernetes"):
            variables = [spec["variable"] for spec in self.hub.server(name)["targets"].get("from", [])]
            self.assertEqual(variables, wanted.get(name, []), name)
        self.assertEqual(self.hub.server("imap")["targets"]["from"][0]["port_by"],
                         {"variable": "IMAP_TLS", "ports": {"starttls": 143}})
        data = self.hub.server("gitea")
        for spec, why in (({"variable": "NOPE", "form": "url"}, "not a variable of the entry"),
                          ({"variable": "GITEA_HOST", "form": "dns"}, "form"),
                          ({"variable": "GITEA_HOST", "form": "url", "port": 1}, "go with the form host"),
                          ({"variable": "GITEA_HOST", "form": "host"}, "default port")):
            with self.subTest(spec=spec):
                self.hub.set_server("gitea", {**data, "targets": {**data["targets"], "from": [spec]}})
                code, text = self.hub.run()
                self.assertEqual(code, 1, text)
                self.assertIn(why, text)

    # -- edge cases --------------------------------------------------------------------

    def test_upper_case_and_short_digests_are_refused(self):
        for bad in ("sha256:" + "A" * 64, "sha256:" + "1" * 63, "sha512:" + "1" * 64, ""):
            with self.subTest(bad=bad):
                self.hub.ci_file("duckduckgo", bad)
                code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"))
                self.assertEqual(code, 1)

    def test_digests_of_unknown_servers_are_refused(self):
        path = self.hub.root / "digests.json"
        data = json.loads(path.read_text())
        data["images"]["no-such-server"] = D1
        path.write_text(json.dumps(data))
        code, text = self.hub.run()
        self.assertEqual(code, 1)
        self.assertIn("do not exist: no-such-server", text)

    def test_a_name_that_differs_from_its_folder_is_refused(self):
        data = self.hub.server("duckduckgo")
        self.hub.set_server("duckduckgo", {**data, "name": "duckduckgo2", "image": mc.IMAGE_PREFIX + "duckduckgo2"})
        self.assertIn("differs from its folder", self.hub.run()[1])

    def test_allowlist_without_hosts_is_refused(self):
        data = self.hub.server("web-fetch")
        self.hub.set_server("web-fetch", {**data, "network": "allowlist"})
        self.assertIn("allowlist needs hosts", self.hub.run()[1])

    def test_an_empty_ci_folder_is_refused(self):
        (self.hub.root / "ci").mkdir()
        code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"))
        self.assertEqual(code, 1)
        self.assertIn("no digest-*.json", text)

    def test_two_different_digests_for_one_server_are_refused(self):
        self.hub.ci_file("web-fetch", D1)
        other = self.hub.root / "ci2"
        other.mkdir()
        (other / "digest-web-fetch.json").write_text(json.dumps(
            {"name": "web-fetch", "image": mc.IMAGE_PREFIX + "web-fetch", "digest": D2}))
        code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"), str(other))
        self.assertEqual(code, 1)
        self.assertIn("two different digests", text)

    # -- endpoint entries (x64dbg's plugin for your Windows VM) ---------------------------

    def test_a_pinned_endpoint_entry_gets_the_sha256_of_its_files_from_ci(self):
        self.hub.ci_file("x64dbg", D1, image=mc.IMAGE_PREFIX + "x64dbg")  # (the digest alone)
        self.hub.files_file("x64dbg", D1, {"/opt/x64dbg-mcp/x64dbg-MCP-Server.dp64": "a" * 64,
                                           "/opt/x64dbg-mcp/x64dbg-MCP-Server.dp32": "b" * 64})
        code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"), "--only", "x64dbg", "--write-digests")
        self.assertEqual(code, 0, text)
        entry = next(e for e in self.hub.catalog()["entries"] if e["name"] == "x64dbg")
        self.assertEqual(entry["digest"], D1)
        self.assertEqual([(f["path"], f["sha256"]) for f in entry["endpoint"]["files"]],
                         [("/opt/x64dbg-mcp/x64dbg-MCP-Server.dp64", "a" * 64),
                          ("/opt/x64dbg-mcp/x64dbg-MCP-Server.dp32", "b" * 64)])
        self.assertEqual(entry["rules"]["untrusted"][0]["server"], "x64dbg")
        stored = json.loads((self.hub.root / "digests.json").read_text())
        self.assertEqual(stored["files"]["x64dbg"]["digest"], D1)
        code, text = self.hub.run("--check", "--allow-pending")  # the stored hashes make the same catalog again
        self.assertEqual(code, 0, text)

    def test_a_pinned_endpoint_entry_without_the_hashes_of_its_files_is_refused(self):
        self.hub.ci_file("x64dbg", D1, image=mc.IMAGE_PREFIX + "x64dbg")
        code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"), "--only", "x64dbg")
        self.assertEqual(code, 1, text)
        self.assertIn("no SHA-256 of its endpoint files", text)

    def test_the_hashes_of_another_image_are_not_taken(self):
        self.hub.ci_file("x64dbg", D1, image=mc.IMAGE_PREFIX + "x64dbg")
        self.hub.files_file("x64dbg", D2, {"/opt/x64dbg-mcp/x64dbg-MCP-Server.dp64": "a" * 64,
                                           "/opt/x64dbg-mcp/x64dbg-MCP-Server.dp32": "b" * 64})
        code, text = self.hub.run("--ci-digests", str(self.hub.root / "ci"), "--only", "x64dbg")
        self.assertEqual(code, 1, text)
        self.assertIn(f"for the image {D1}", text)

    def test_a_file_hash_in_server_json_is_refused(self):
        entry = self.hub.server("x64dbg")
        entry["endpoint"]["files"][0]["sha256"] = "a" * 64
        self.hub.set_server("x64dbg", entry)
        code, text = self.hub.run()
        self.assertEqual(code, 1)
        self.assertIn("comes from CI", text)

    def test_an_endpoint_entry_runs_no_container(self):
        for change, wanted in (({"network": "full"}, "runs no container"),
                               ({"endpoint": {"where": "internet", "port": 9094}}, "loopback or lan"),
                               ({"endpoint": {"where": "lan", "port": 0}}, "port must be 1-65535"),
                               ({"endpoint": {"where": "lan", "port": 9094, "token_secret": "a b"}}, "token_secret"),
                               ({"endpoint": {"where": "lan", "port": 9094, "files": [{"path": "/etc/passwd",
                                                                                         "for": "x"}]}}, "under /opt"),
                               ({"endpoint": {"where": "lan", "port": 9094, "url": "http://x"}}, "endpoint must be")):
            with self.subTest(change=change):
                self.hub.set_server("x64dbg", {**json.loads((HUB / "servers/x64dbg/server.json").read_text()),
                                               **change})
                code, text = self.hub.run()
                self.assertEqual(code, 1)
                self.assertIn(wanted, text)

    def test_the_rules_of_an_entry_name_only_that_server(self):
        entry = self.hub.server("x64dbg")
        entry["rules"]["mcp"] = [{"id": "any", "server": "*", "tool": "*", "decision": "allow"}]
        self.hub.set_server("x64dbg", entry)
        code, text = self.hub.run()
        self.assertEqual(code, 1)
        self.assertIn("must name the server x64dbg", text)
        entry["rules"] = {"version": 2, "mcp": []}
        self.hub.set_server("x64dbg", entry)
        code, text = self.hub.run()
        self.assertEqual(code, 1)
        self.assertIn("rules must be a ruleset", text)


@unittest.skipUnless(os.environ.get("AXROSS_DIR"), "AXROSS_DIR (an axross checkout) not set")
class AxrossValidatorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.hub = Hub()
        self.addCleanup(self.hub.close)
        self.axross = os.environ["AXROSS_DIR"]

    def test_a_pinned_catalog_is_accepted_by_axross(self):
        for name in self.hub.names:
            self.hub.ci_file(name, D2)
        self.assertEqual(self.hub.run("--ci-digests", str(self.hub.root / "ci"),
                                      "--write-digests")[0], 0)
        code, text = self.hub.run("--check", "--axross", self.axross)
        self.assertEqual(code, 0, text)
        self.assertIn(f"{len(self.hub.names)} entries accepted, 0 refused", text)

    def test_pending_entries_are_refused_by_axross(self):
        self.hub.ci_file("brave-search", D1)
        self.assertEqual(self.hub.run("--ci-digests", str(self.hub.root / "ci"),
                                      "--write-digests")[0], 0)
        code, text = self.hub.run("--check", "--allow-pending", "--axross", self.axross)
        self.assertEqual(code, 0, text)
        self.assertIn(f"1 entries accepted, {len(self.hub.names) - 1} refused", text)
        self.assertIn("digest: sha256:<64 hex digits>", text)


if __name__ == "__main__":
    unittest.main()
