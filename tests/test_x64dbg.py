"""The x64dbg server (servers/x64dbg): an endpoint entry - its image only carries the plugin for x64dbg in your Windows
VM. Offline: server.py lists the plugin's tools and refuses every call; tools.json and smoke.json cover exactly the
tools the plugin registers (plugin-tools.json, which the build compares with the source); the entry's rules ask for
nothing and mark every result untrusted; the tool list is read from the source's text as the plugin writes it; a built
DLL is checked by its bytes (machine, exports, imports); the files the image hands out are checked against their
.sha256; the release zip report; the patch touches only what PROVENANCE.md names and checks every argument a tool puts
into x64dbg's command line."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import struct
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "servers" / "x64dbg"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


server = load(FOLDER / "src" / "server.py", "x64dbg_server_test")
source = load(FOLDER / "tools_from_source.py", "x64dbg_tools_from_source_test")
checker = load(FOLDER / "check_plugin.py", "x64dbg_check_plugin_test")
compare = load(FOLDER / "compare_release.py", "x64dbg_compare_release_test")
files = load(ROOT / "scripts" / "endpoint_files.py", "endpoint_files_test")
PLUGIN = json.loads((FOLDER / "plugin-tools.json").read_text())
NAMES = sorted(tool["name"] for tool in PLUGIN["tools"])


def fake_pe(machine=0x8664, dll=True, exports=("pluginit", "plugsetup", "plugstop", "CBMENUENTRY"),
            imports=("kernel32.dll", "ws2_32.dll")):
    """A minimal PE file: one section holding an export directory and an import directory (bytes only)."""
    base = 0x1000
    body = bytearray(0x600)
    names_at, strings = 0x100, 0x200
    pointers = []
    for name in exports:
        body[strings:strings + len(name) + 1] = name.encode() + b"\0"
        pointers.append(base + strings)
        strings += len(name) + 1
    struct.pack_into(f"<{len(pointers)}I", body, names_at, *pointers)
    struct.pack_into("<IIIIIIIIII", body, 0, 0, 0, 0, 0, 0, len(exports), len(exports), 0, base + names_at, 0)
    imports_at = 0x40
    for index, name in enumerate(imports):
        body[strings:strings + len(name) + 1] = name.encode() + b"\0"
        struct.pack_into("<IIIII", body, imports_at + 20 * index, 0, 0, 0, base + strings, 0)
        strings += len(name) + 1
    header = bytearray(0x200)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 0x3C, 0x40)
    header[0x40:0x44] = b"PE\0\0"
    optional = 240 if machine == 0x8664 else 224
    struct.pack_into("<HHIIIHH", header, 0x44, machine, 1, 0, 0, 0, optional, 0x2000 if dll else 0x0002)
    struct.pack_into("<H", header, 0x58, 0x20B if machine == 0x8664 else 0x10B)
    directories = 0x58 + (112 if machine == 0x8664 else 96)
    struct.pack_into("<II", header, directories, base, 40)
    struct.pack_into("<II", header, directories + 8, base + imports_at, 20 * (len(imports) + 1))
    section = 0x58 + optional
    header[section:section + 8] = b".rdata\0\0"
    struct.pack_into("<IIII", header, section + 8, len(body), base, len(body), 0x200)
    return bytes(header) + bytes(body)


class StubServer(unittest.TestCase):
    def run_server(self, *messages):
        out = io.StringIO()
        stub = server.Server(PLUGIN["tools"], out=out)
        stub.serve(io.StringIO("".join(json.dumps(m) + "\n" for m in messages)))
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_it_lists_the_plugins_tools_and_refuses_every_call(self):
        answers = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "ExecuteDebuggerCommand", "arguments": {"command": "log hi"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "Nope"}},
            {"jsonrpc": "2.0", "id": 5, "method": "resources/list"})
        self.assertEqual([a["id"] for a in answers], [1, 2, 3, 4, 5])
        self.assertEqual(answers[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(sorted(t["name"] for t in answers[1]["result"]["tools"]), NAMES)
        self.assertTrue(answers[2]["result"]["isError"])
        self.assertIn("x64dbg does not run in this container", answers[2]["result"]["content"][0]["text"])
        self.assertEqual(answers[3]["error"]["code"], -32602)
        self.assertEqual(answers[4]["error"]["code"], -32601)

    def test_a_damaged_line_is_a_parse_error(self):
        self.assertEqual(self.run_server_raw("{not json\n")[0]["error"]["code"], -32700)

    def run_server_raw(self, text):
        out = io.StringIO()
        server.Server(PLUGIN["tools"], out=out).serve(io.StringIO(text))
        return [json.loads(line) for line in out.getvalue().splitlines()]


class Coverage(unittest.TestCase):
    def test_tools_json_is_the_plugins_list(self):
        listed = json.loads((FOLDER / "tools.json").read_text())
        self.assertEqual(listed["tools"], NAMES)
        self.assertEqual(listed["read_only_tools"],
                         sorted(t["name"] for t in PLUGIN["tools"] if t["annotations"]["readOnlyHint"]))
        self.assertEqual(len(NAMES), 80)

    def test_every_tool_is_called_or_named_in_not_smoked(self):
        spec = json.loads((FOLDER / "smoke.json").read_text())
        called = {call["tool"] for call in spec["calls"]}
        self.assertEqual(sorted(called | set(spec["not_smoked"])), NAMES)
        self.assertFalse(called & set(spec["not_smoked"]))
        for call in spec["calls"]:
            self.assertTrue(call["expect_error"])

    def test_the_rules_allow_every_tool_and_mark_every_result_untrusted(self):
        """The user's decision (2026-11-27): the agent may do everything in the debugger - no MCP rule, so no tool is
        asked (sandbox-ai's default for MCP calls is allow); what stays is the taint of every result."""
        rules = json.loads((FOLDER / "server.json").read_text())["rules"]
        self.assertEqual(sorted(rules), ["description", "untrusted", "version"])
        self.assertNotIn("mcp", rules)
        self.assertEqual(rules["untrusted"], [{"id": "x64dbg-results", "server": "x64dbg", "tool": "*"}])
        self.assertIn("ExecuteDebuggerCommand", json.loads((FOLDER / "server.json").read_text())["notes"])

    def test_the_texts_no_longer_promise_questions(self):
        entry = json.loads((FOLDER / "server.json").read_text())
        for text in (entry["notes"], entry["rules"]["description"], (FOLDER / "PROVENANCE.md").read_text(),
                     (ROOT / "README.md").read_text()):
            self.assertNotIn('"once"', text)
            self.assertNotIn("asked for every call", text)
            self.assertNotIn("asked every call", text)


class ToolsFromSource(unittest.TestCase):
    SOURCE = '''pub const tools = [_]ToolDef{
    // ── Always available ────────
    .{
        .name = "GetDebugState",
        .description = "Says \\"what\\" is.",
        .debug_only = false,
        .read_only = true,
        .handler = getDebugState,
        .schema_fn = schemaNoParams,
    },
    .{
        .name = "ReadMemory",
        .description = "Reads.",
        .debug_only = true,
        .read_only = true,
        .handler = readMemory,
        .schema_fn = schemaReadMemory,
    },
};

fn schemaNoParams(w: *JsonWriter) void {
    w.raw("{\\"type\\":\\"object\\",\\"properties\\":{},\\"required\\":[]}");
}

fn schemaReadMemory(w: *JsonWriter) void {
    w.raw("{\\"type\\":\\"object\\",\\"properties\\":{\\"address\\":{\\"type\\":[\\"string\\",\\"integer\\"]}},\\"required\\":[\\"address\\"]}");
}
'''

    def test_the_list_is_read_as_the_plugin_writes_it(self):
        found = source.tools(self.SOURCE)
        self.assertEqual([t["name"] for t in found], ["GetDebugState", "ReadMemory"])
        self.assertEqual(found[0]["description"], 'Says "what" is.')
        self.assertEqual(found[1]["inputSchema"]["required"], ["address"])
        self.assertEqual(found[1]["annotations"], {"readOnlyHint": True, "openWorldHint": False})
        self.assertTrue(found[1]["_debug_only"])

    def test_a_tool_of_another_shape_fails(self):
        with self.assertRaises(ValueError):
            source.tools(self.SOURCE.replace("        .read_only = true,\n        .handler = readMemory",
                                             "        .handler = readMemory"))

    def test_plugin_tools_json_is_in_the_form_the_script_writes(self):
        self.assertEqual(set(PLUGIN), {"tools", "debug_only"})
        for tool in PLUGIN["tools"]:
            self.assertEqual(set(tool), {"name", "description", "inputSchema", "annotations"})
        self.assertLess(set(PLUGIN["debug_only"]), set(NAMES))


class CheckPlugin(unittest.TestCase):
    def test_a_dll_of_the_machine_with_the_exports_passes(self):
        self.assertEqual(checker.check(fake_pe(), "x64")["imports"], ["kernel32.dll", "ws2_32.dll"])
        self.assertEqual(checker.check(fake_pe(machine=0x014C), "x86")["exports"],
                         sorted(["pluginit", "plugsetup", "plugstop", "CBMENUENTRY"]))

    def test_what_it_refuses(self):
        for data, arch, wanted in ((fake_pe(machine=0x014C), "x64", "machine"),
                                   (fake_pe(dll=False), "x64", "not a DLL"),
                                   (fake_pe(exports=("pluginit",)), "x64", "does not export"),
                                   (fake_pe(imports=("kernel32.dll", "wininet.dll")), "x64", "wininet.dll"),
                                   (b"ZM" + bytes(100), "x64", "no MZ")):
            with self.subTest(wanted=wanted):
                with self.assertRaises(checker.Problem) as caught:
                    checker.check(data, arch)
                self.assertIn(wanted, str(caught.exception))


class EndpointFiles(unittest.TestCase):
    def test_the_entry_names_the_files_and_a_file_must_match_its_sha256(self):
        self.assertEqual(files.entry_files(ROOT, "x64dbg"), ["/opt/x64dbg-mcp/x64dbg-MCP-Server.dp64",
                                                            "/opt/x64dbg-mcp/x64dbg-MCP-Server.dp32"])
        self.assertEqual(files.entry_files(ROOT, "time"), [])
        with tempfile.TemporaryDirectory() as folder:
            plugin = Path(folder) / "x64dbg-MCP-Server.dp64"
            plugin.write_bytes(b"MZ plugin")
            sha = hashlib.sha256(b"MZ plugin").hexdigest()
            (Path(folder) / "x64dbg-MCP-Server.dp64.sha256").write_text(f"{sha}  /opt/x64dbg-mcp/x64dbg-MCP-Server.dp64\n")
            self.assertEqual(files.checked(Path(folder), "/opt/x64dbg-mcp/x64dbg-MCP-Server.dp64"), sha)
            plugin.write_bytes(b"MZ changed")
            with self.assertRaises(ValueError):
                files.checked(Path(folder), "/opt/x64dbg-mcp/x64dbg-MCP-Server.dp64")


class CompareRelease(unittest.TestCase):
    def test_the_report_says_which_file_of_the_zip_matches_a_rebuild(self):
        with tempfile.TemporaryDirectory() as folder:
            rebuilt = Path(folder) / "rebuild" / "0.14.0-ReleaseFast" / "x64" / "plugins"
            rebuilt.mkdir(parents=True)
            (rebuilt / "x64dbg-MCP-Server.dp64").write_bytes(b"same")
            archive = Path(folder) / "release.zip"
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("x64/plugins/x64dbg-MCP-Server.dp64", b"same")
                handle.writestr("x32/plugins/x64dbg-MCP-Server.dp32", b"other")
            out = io.StringIO()
            stdout, sys.stdout = sys.stdout, out
            try:
                compare.main([str(archive), str(Path(folder) / "rebuild")])
            finally:
                sys.stdout = stdout
        text = out.getvalue()
        self.assertIn("0.14.0-ReleaseFast/x64/plugins/x64dbg-MCP-Server.dp64", text)
        self.assertIn("| x32/plugins/x64dbg-MCP-Server.dp32 |", text)
        self.assertRegex(text, r"dp32 \| `[0-9a-f]{64}` \| no \|")


class Patch(unittest.TestCase):
    def test_the_patch_touches_only_the_named_files(self):
        text = (FOLDER / "patches" / "0001-sandbox-ai-mcp.patch").read_text()
        touched = sorted(line.split()[-1][2:] for line in text.splitlines() if line.startswith("+++ "))
        self.assertEqual(touched, ["build.zig", "src/core/mcp_server.zig", "src/mcp/cmdline.zig", "src/mcp/json.zig",
                                   "src/mcp/tools.zig"])
        self.assertIn("fn tokenMatches(given: []const u8) bool", text)
        self.assertIn("fn parseIpAddr(ip: []const u8) ?u32", text)
        self.assertNotIn("std.mem.eql(u8, bearer", text.split("\n+", 1)[1].replace("-", "", 0).split("\n-")[0])

    # The tools that put a string argument into x64dbg's command line (PROVENANCE.md, finding 1) and the handler
    # variables the patch checks before the line is built (quoted: inside the tool's own quotes).
    GUARDED = {"loadBinary": ["path, true"], "restartDebug": ["path, true"], "searchForStrings": ["text, true"],
               "setBreakpoint": ["target, false"], "deleteBreakpoint": ["target, false"],
               "setRegister": ["reg, false", "val, false"], "assemble": ["addr_str, false", "instr, false"],
               "setHardwareBreakpoint": ["addr_str, false", "bp_type, false"],
               "setMemoryBreakpoint": ["addr_str, false", "bp_type, false"], "runToAddress": ["addr_str, false"],
               "setConditionalBreakpoint": ["addr_str, false", "condition, true",
                                            'getParamStr(params, "log") orelse "", true'],
               "dumpMemory": ["file_path, true", "addr_str, false"], "freeMemory": ["addr_str, false"],
               "enableBreakpoint": ["addr, false"], "disableBreakpoint": ["addr, false"],
               "toggleBreakpoint": ["addr, false"], "resetHitCount": ["addr, false"], "setBookmark": ["addr, false"],
               "deleteBookmark": ["addr, false"], "dumpModule": ["mod_name, false", "file_path, true"],
               "setExceptionBreakpoint": ["code, false"], "deleteExceptionBreakpoint": ["code, false"],
               "analyzeCode": ["addr, false"], "setBreakpointCommand": ["addr, false", "command, false"],
               "setBreakpointFastResume": ["addr, false"]}

    def test_every_command_line_argument_is_checked_before_its_line_is_built(self):
        text = (FOLDER / "patches" / "0001-sandbox-ai-mcp.patch").read_text()
        tools = text[text.index("+++ b/src/mcp/tools.zig"):]
        guards = re.findall(r"^\+ *if \((.*)\) return errResult\(out, cmdline\.refused\);$", tools, re.M)
        self.assertEqual(len(guards), len(self.GUARDED))
        checked = sorted(part for guard in guards for part in re.findall(r"!cmdline\.argOk\((.*?)\)(?: or |$)", guard))
        self.assertEqual(checked, sorted(part for parts in self.GUARDED.values() for part in parts))
        self.assertIn('+const cmdline = @import("cmdline.zig");', tools)
        self.assertEqual(re.findall(r"^-(?!--)", tools, re.M), [])  # tools.zig: lines added, none changed

    def test_the_check_is_cmdsplits_state_machine_with_its_tests(self):
        text = (FOLDER / "patches" / "0001-sandbox-ai-mcp.patch").read_text()
        check = text[text.index("+++ b/src/mcp/cmdline.zig"):text.index("diff --git", text.index("+++ b/src/mcp/cmdline.zig"))]
        for line in ("pub fn argOk(arg: []const u8, quoted: bool) bool {", "if (!inescape) inquote = !inquote;",
                     "'\\\\' => inescape = !inescape,", "if (c == ';' and !inquote) return false;",
                     "return inquote == quoted and !inescape;",
                     'test "an argument that would start a second command is refused" {'):
            self.assertIn(line, check)
        self.assertIn('b.path("src/mcp/cmdline.zig")', text)

    def test_the_build_is_stripped_for_the_same_bytes_every_time(self):
        text = (FOLDER / "patches" / "0001-sandbox-ai-mcp.patch").read_text()
        self.assertEqual(len(re.findall(r"^\+ *\.strip = true,", text, re.M)), 2)

    def test_the_reviewed_files_are_the_ones_the_build_reads(self):
        listed = [line.split()[1] for line in (FOLDER / "x64dbg-mcp-files.sha256").read_text().splitlines()]
        self.assertIn("src/mcp/tools.zig", listed)
        self.assertIn("build.zig", listed)
        self.assertEqual(len(listed), 15)


if __name__ == "__main__":
    unittest.main()
