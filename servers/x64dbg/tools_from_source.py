#!/usr/bin/env python3
"""The tools/list answer of the x64dbg plugin, read from its source (src/mcp/tools.zig of duty1g/x64dbg-mcp-server):
the registry `pub const tools = [_]ToolDef{...}` and the schema functions it names, as the plugin writes them
(mcp_server.zig buildToolsListResult: name, description, inputSchema, annotations readOnlyHint and openWorldHint
false). The source is read as text, never built or run. The image's build stage compares the answer with
plugin-tools.json (what tools.json, the smoke spec and server.py rest on; "debug_only": the tools it refuses
without a debug session); a change of the source fails the build.

    python3 -I tools_from_source.py tools.zig > plugin-tools.json

Standard library only."""
import json
import re
import sys

TOOL = re.compile(r"\.\{\s*\n(.*?)\n    \},", re.S)
FIELD = re.compile(r'\.(\w+) = ("(?:[^"\\]|\\.)*"|\w+),')
SCHEMA = re.compile(r'fn (schema\w+)\(w: \*JsonWriter\) void \{\n    w\.raw\("((?:[^"\\]|\\.)*)"\);\n\}')
KEYS = ("name", "description", "debug_only", "read_only", "handler", "schema_fn")


def zig_string(literal):
    """A Zig string literal of the registry (only \\" \\\\ \\n escapes occur there) as text."""
    return json.loads(literal)


def tools(source):
    registry = source.split("pub const tools = [_]ToolDef{", 1)[1].split("\n};", 1)[0]
    schemas = {name: json.loads(zig_string(f'"{body}"')) for name, body in SCHEMA.findall(source)}
    listed = []
    for block in TOOL.findall(registry):
        fields = dict(FIELD.findall(block + ","))
        if sorted(fields) != sorted(KEYS):
            raise ValueError(f"a tool of an unknown shape: {sorted(fields)}")
        listed.append({"name": zig_string(fields["name"]), "description": zig_string(fields["description"]),
                       "inputSchema": schemas[fields["schema_fn"]],
                       "annotations": {"readOnlyHint": fields["read_only"] == "true", "openWorldHint": False},
                       "_debug_only": fields["debug_only"] == "true"})
    names = [tool["name"] for tool in listed]
    if len(set(names)) != len(names) or not names:
        raise ValueError("no tools, or a name twice")
    return listed


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: tools_from_source.py src/mcp/tools.zig", file=sys.stderr)
        return 2
    with open(argv[0], encoding="utf-8") as handle:
        found = tools(handle.read())
    # The plugin's answer as it is, and apart from it the tools it refuses without a debug session (debug_only).
    document = {"tools": [{key: value for key, value in tool.items() if key != "_debug_only"} for tool in found],
                "debug_only": [tool["name"] for tool in found if tool["_debug_only"]]}
    json.dump(document, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
