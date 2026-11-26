#!/usr/bin/env python3
"""The image of the catalog entry x64dbg: what runs when the image itself is started (an MCP server over stdio).

x64dbg is a Windows debugger: it and its MCP plugin (duty1g/x64dbg-mcp-server, built from the reviewed source in this
image's build stage, /opt/x64dbg-mcp/x64dbg-MCP-Server.dp64 and .dp32) run in a Windows VM of yours, never here.
sandbox-ai reaches the plugin at its address in that VM through its relay (`sandbox-ai mcp add x64dbg --endpoint
URL`) and takes only the plugin files out of this image. Started anyway, this server lists the plugin's tools (as the
plugin lists them: /opt/x64dbg-mcp/plugin-tools.json) and refuses every call, saying where x64dbg runs. It reads no
file but that list, reaches no network and starts nothing. Standard library only.

    python3 -I server.py            MCP over stdio
    python3 -I server.py --version
"""
import json
import sys

VERSION = "1.7-sandbox-ai-1"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
TOOLS_FILE = "/opt/x64dbg-mcp/plugin-tools.json"
LINE_LIMIT = 8 << 20
NOT_HERE = ("x64dbg does not run in this container: it is a Windows debugger. Its plugin runs in a Windows VM of "
            "yours (one you can throw away, without your network); sandbox-ai reaches it there through its relay - "
            "sandbox-ai mcp add x64dbg --endpoint http://ADDRESS:9094/, and sandbox-ai mcp endpoint x64dbg files "
            "for the plugin files and the steps in the VM. This image only carries the plugin.")
INSTRUCTIONS = ("This server only carries the x64dbg plugin: every tool call is refused here. The plugin runs in a "
                "Windows VM, reached through sandbox-ai's relay.")


def load_tools(path=TOOLS_FILE):
    with open(path, encoding="utf-8") as handle:
        tools = json.load(handle).get("tools")
    if not isinstance(tools, list) or not tools:
        raise ValueError(f"{path} lists no tools")
    return tools


class Server:
    def __init__(self, tools, out=None):
        self.tools = tools
        self.out = out or sys.stdout

    def send(self, message):
        self.out.write(json.dumps(message, separators=(",", ":"), ensure_ascii=False) + "\n")
        self.out.flush()

    def reply(self, request_id, result=None, error=None):
        message = {"jsonrpc": "2.0", "id": request_id}
        message.update({"error": error} if error is not None else {"result": result})
        self.send(message)

    def handle(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return
        method, request_id = message.get("method"), message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method is None or request_id is None:
            return  # an answer or a notification: nothing to say
        if method == "initialize":
            asked = params.get("protocolVersion")
            self.reply(request_id, {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                                    "capabilities": {"tools": {"listChanged": False}},
                                    "serverInfo": {"name": "x64dbg-plugin-carrier", "version": VERSION},
                                    "instructions": INSTRUCTIONS})
        elif method == "ping":
            self.reply(request_id, {})
        elif method == "tools/list":
            self.reply(request_id, {"tools": self.tools})
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in {tool.get("name") for tool in self.tools}:
                self.reply(request_id, error={"code": -32602, "message": f"Unknown tool: {str(name)[:100]}"})
                return
            self.reply(request_id, {"isError": True, "content": [{"type": "text", "text": NOT_HERE}]})
        else:
            self.reply(request_id, error={"code": -32601, "message": f"Method not found: {str(method)[:100]}"})

    def serve(self, stream):
        while True:
            line = stream.readline(LINE_LIMIT + 1)
            if not line:
                return
            if len(line) > LINE_LIMIT:
                print("x64dbg: a message larger than 8 MiB was dropped", file=sys.stderr)
                continue
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except (ValueError, RecursionError):
                self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                continue
            for item in message if isinstance(message, list) else [message]:
                self.handle(item)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--version"]:
        print(VERSION)
        return 0
    if argv:
        print("usage: server.py [--version]  (MCP over stdio)", file=sys.stderr)
        return 2
    Server(load_tools()).serve(sys.stdin)
    return 0


if __name__ == "__main__":
    sys.exit(main())
