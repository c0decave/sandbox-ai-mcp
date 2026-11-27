# x64dbg - provenance and audit

| | |
|---|---|
| MCP server | **duty1g/x64dbg-mcp-server 1.7** (MIT, `LICENSES/x64dbg-mcp-server-MIT.txt`): a native plugin for the Windows debugger x64dbg, written in Zig, with the MCP server built in (Streamable HTTP and legacy SSE, MCP 2024-11-05). Tag `v1.7` = commit `e26dc6a639b39b6c8e1e9551ef9a75d59b0e248a`, 2026-11-03: 23 days old on 2026-11-26. Built in the image's build stage from that commit (checked by `git rev-parse`, then every file the build reads by SHA-256: `x64dbg-mcp-files.sha256`, nothing else under `src/`), with `patches/0001-sandbox-ai-mcp.patch` |
| Our code | `src/server.py` (the image's entry point: lists the plugin's tools, refuses every call - x64dbg runs on Windows), `tools_from_source.py` (the plugin's tool list read from `tools.zig` as text; the build compares it with `plugin-tools.json`), `check_plugin.py` (each built DLL read as bytes: machine, DLL, exports, imports), `compare_release.py` (CI's report against upstream's zip); Python standard library, MIT (`LICENSES/sandbox-ai-mcp-MIT.txt`) |
| Not used | upstream's release zips (prebuilt DLLs: never run, never shipped; CI hashes the v1.7 zip only to compare it with a rebuild of the tag), `logo.png`, `SKILL.md`, `README.md`, `.github/` (deleted before the build) |
| Build tools | **Zig 0.14.1** (2025-05-21; upstream's `build.zig.zon` names 0.14.0 as its minimum and its CI uses 0.14.0): the Zig project's wheel `ziglang-0.14.1` on PyPI by the SHA-256 PyPI publishes (`ADD --checksum`; ziglang.org was not reachable where the pin was made - as `toolchains/zig`). Zig brings its own linker and the MinGW import definitions of the Windows DLLs: nothing else is fetched. Debian trixie `git=1:2.47.3-0+deb13u1`, `python3=3.13.5-1` (build stage only). The compare stage (not in the image) also takes `ziglang-0.14.0` by hash |
| Build | `zig build test` (upstream's JSON tests and ours, on Linux), then `zig build -Doptimize=ReleaseSafe` (upstream: ReleaseFast) twice from empty caches, both outputs compared byte for byte: **reproducible** - built without debug info (`.strip = true`, our patch): with it, LLD's PDB got a new GUID every build and the PE timestamp (`/Brepro`: a hash) followed it; stripped, two builds are the same bytes, also from another folder (checked 2026-11-27 with the pinned Zig on Linux: dp64 `884c61c29ef52135dc616dd63951708ff842f316fa735961c8ba1b243fad19db`, dp32 `57c34d120fe1f5c5a31c2249bd10f3817b94bca7da70ae536c1a185a32eed92a`, what CI must record); `x64/plugins/x64dbg-MCP-Server.dp64` (x86-64) and `x32/plugins/x64dbg-MCP-Server.dp32` (i386), each checked by `check_plugin.py`: a DLL of that machine exporting `pluginit`, `plugsetup`, `plugstop`, `CBMENUENTRY`, importing only from kernel32, ws2_32, user32, gdi32, advapi32 and ntdll |
| Image | Debian trixie-slim (the digest in `Dockerfile`, as the other servers), `tini=0.19.0-3+b8` (its init, the ENTRYPOINT), `python3=3.13.5-1`; user 10001; network none; `/opt/x64dbg-mcp/`: the two DLLs with their `.sha256`, `plugin-tools.json`, the patch, `server.py`. CI takes the two DLLs out of the pushed image, checks them against their `.sha256` and records the hashes (`scripts/endpoint_files.py`): the catalog entry carries them (`endpoint` `files` `sha256`) |
| x64dbg | **not in the image** (GPL-3.0, x64dbg.com): you install it in your Windows VM; the plugin is a DLL that x64dbg loads into its own process |

**Pinning rule:** v1.7 is 23 days old (>= 14). v1.8 (2026-11-15, 11 days) and v1.9 (2026-11-22, 4 days) are too young.
Their diff (`git diff v1.7 v1.9`, read completely: `build.zig`, `bridge.zig`, `mcp_server.zig`, `json.zig`,
`tools.zig`) fixes **no security problem** that would justify the rule's exception: `single_threaded` removed from the
build (the server is several Win32 threads), the JSON writer's overflow reported as an error instead of sending a
truncated answer, U+0000..U+001F escaped (a debuggee's control character made an answer invalid JSON: a tool failed,
nothing was injected), the SSE notification built with the JSON writer (its texts are the plugin's own constants and a
hex exception code: never broken in 1.7), a category filter for `ListCommandsByCategory`, and breakpoint effects
verified through `DbgGetBpxTypeAt` (`SetBreakpoint`, `DeleteBreakpoint`, `SetHardwareBreakpoint`,
`SetConditionalBreakpoint`, `DeleteAllBreakpoints`: polling for up to 2 s; the same command lines as 1.7, so the same
rules hold). The first three are robustness fixes worth having: they are in our patch (below), as upstream wrote them.

## The audit (2026-11-26)

Read completely: every file of the tag - `src/main.zig` (491 lines), `src/core/bridge.zig` (456), `src/core/config.zig`
(850), `src/core/mcp_server.zig` (937), `src/mcp/json.zig` (352), `src/mcp/tools.zig` (3,662), `src/resources/icons.zig`
and its five PNGs (checked: PNG signature, nothing after `IEND`), `build.zig`, `build.zig.zon`, `.github/workflows/ci.yml`,
`.github/FUNDING.yml`, `.gitignore`, `README.md`, `SKILL.md` (instructions for an agent; no commands to run, no URLs to
fetch), `LICENSE`. No dependencies: Zig's standard library only (`std.json` for requests, `std.fmt`). x64dbg's own
source (github.com/x64dbg/x64dbg, development) read where the plugin's safety depends on it: `src/dbg/command.cpp`
(`cmdsplit`, `cmdloop`, `cmddirectexec`), `x64dbg.cpp` (`_dbg_dbgcmdexec`), `_exports.cpp`, `value.cpp`/`value.h`
(`valfromstring`), `expressionparser.cpp`, `expressionfunctions.cpp`, `exprfunc.cpp`.

### What the plugin does

- **Listens** (Winsock, a thread per connection) on the configured address and port, default **127.0.0.1:9094**
  (x64dbg) / **:9095** (x32dbg) - since upstream 1.2; upstream's README still says 0.0.0.0, the code does not. The
  configuration dialog (Plugins, Configure MCP Server) suggests 0.0.0.0 "for WSL/remote access". `POST` to any path is
  Streamable HTTP (one JSON answer, `Connection` closed after it), `GET /sse` and `POST /messages?sessionId=` the
  legacy SSE transport (at most 8 streams), any other `GET` its name and version, `OPTIONS` a CORS answer
  (`Access-Control-Allow-Origin: *` - a browser page still needs the token).
- **Authentication: mandatory Bearer token** on every request but `OPTIONS` (since upstream 1.0's "prevent RCE on
  0.0.0.0"). Made at the first start: 16 bytes of `RtlGenRandom` (`SystemFunction036`) as 32 hex digits, i.e. 128 bits;
  kept with the address, port and auto-start in **`mcp_config.json` beside `x64dbg.exe`** (plain text, the folder's
  permissions). "Generate" in the dialog makes a new one; "Copy" puts it on the clipboard. Upstream compares it with
  `std.mem.eql` (not constant time: finding 3).
- **The HTTP parser**: one request per connection, read into a 64 KiB buffer until the header's end and its
  `Content-Length` (larger bodies are cut: the JSON is then refused); `Authorization` found case-insensitively, the
  token compared after `Bearer `. No receive timeout and no limit of threads: whoever reaches the port can hold
  threads open without the token (finding 4). Answers are built in fixed buffers (128 KiB per call result); a result
  that does not fit was sent cut in 1.7 (patched).
- **Sends** nothing by itself: no telemetry, no update check, no outbound connection, no DNS (grep for `connect`,
  WinHTTP/WinINet, `URLDownload*`, `getaddrinfo`, `ShellExecute`, `CreateProcess`, `WinExec`, `LoadLibrary`, registry
  calls: none; the only URL is the About box's `https://github.com/duty1g`).
- **Reads and writes** on its own only `mcp_config.json` (above). Everything else goes through x64dbg's bridge API
  (`x64bridge.dll`/`x64dbg.dll`, resolved with `GetProcAddress`) - and through x64dbg's **command line**
  (`DbgCmdExec`): that is where the tools reach the machine.
- **The tools (80; upstream's README says 72 and 84)**: 36 marked read-only. They read the debuggee (memory, registers,
  disassembly, modules, imports/exports, strings, patterns, references, threads, PEB, SEH, call stack, events), drive
  it (run, step, trace, pause, stop, restart), set breakpoints, patch it (memory writes, assemble, registers,
  allocate/free), annotate x64dbg's database (comments, labels, bookmarks, analysis), and four reach beyond the
  debuggee: `LoadBinary` (starts any program of the VM under the debugger), `AttachProcess` (any process of the VM),
  `DumpMemory`/`DumpModule` (write a file at any path of the VM: x64dbg's `savedata`/`modexport`) and
  **`ExecuteDebuggerCommand`** (any x64dbg command: scripts, `savedata`, plugins' commands).
- `initialize` gives instructions to the agent that include "NEVER go idle or ask the user" and "Never wait for user
  confirmation"; some results end with "do NOT go idle or ask the user". They change nothing of what sandbox-ai asks:
  where your rules say ask, the relay asks you, not the agent.

### Findings (none a backdoor; what they mean here)

1. **Every tool that builds an x64dbg command line from its arguments was a way to any command** - not only
   `ExecuteDebuggerCommand`. 24 tools format a string argument into command text (`bp {s}`, `init "{s}"`,
   `savedata "{s}", {s}, {d}`, `asm {s}, {s}`, `mov {s}, {s}`, `bpcnd {s}, "{s}"`, `findall 0, "{s}"`, ...), and
   x64dbg's command loop splits a line at every `;` outside quotes (`cmdsplit` in `src/dbg/command.cpp`, the same in
   x64dbg's release 2026.05.27 and in development) and runs each part: `SetBreakpoint {"target": "0x401000; savedata
   \"C:\\x\", 0, 1"}` runs two commands; a `"` closes a quoted argument early - also in `SearchForStrings`, which says
   `readOnlyHint: true`. **Verified again on 2026-11-27** in v1.7, in v1.9 (the newest release) and in main `cdca5f0`:
   unchanged, not fixed. We compiled the tag's real `tools.zig`, `json.zig` and `bridge.zig` for Linux with the
   pinned Zig, replaced x64dbg's bridge with recorders, and split every line a handler sent with x64dbg's own
   `cmdsplit` (copied verbatim, built with `zig c++`). Of 4,800 random calls of the 24 tools, v1.7 sent 5,800 lines,
   and 2,557 of them ran more than one command (v1.9: 5,400 lines, 2,341). None of the debuggee's own data reaches a
   command line: the only case is `RestartDebug`'s image path, which is quoted, and a Windows file name cannot
   contain `"`. **Severity: low.** Whoever has the token has `ExecuteDebuggerCommand` anyway. What an attacker gains
   is a way past a client's per-tool rules (a human's or a harness's "ask before ExecuteDebuggerCommand", or an
   auto-approved read-only tool), if they can steer the agent's arguments through the sample's strings. **Our patch
   fixes it** (`cmdline.zig`, below): with the patch, 0 of 1,157 sent lines split, and plain arguments behave byte
   for byte as before (1,200 calls). The fix still matters with sandbox-ai's allow-everything rules: a human who
   tightens them (asks before `ExecuteDebuggerCommand`, or refuses `DumpMemory`) can rely on no other tool running a
   command. A report for upstream is written (for GitHub's private vulnerability reporting, which is enabled there);
   sending it is the human's decision.
2. **Expressions can change the debuggee.** Address arguments are evaluated by x64dbg (`DbgValFromString`:
   assignments off) - but x64dbg's expression functions include `arg.set` (writes a function argument: a register or
   the stack) and `bpgoto` (sets the instruction pointer), and other plugins can register more. So a "read" tool
   whose address is an expression with `(` (`ReadMemory`, `Disassemble`, `EvalExpression`, `WatchExpressions`, ...) can
   change registers or the stack; with a plain address it reads only. No command runs that way (an expression is not a
   command line).
3. **The token was compared with `std.mem.eql`**, which stops at the first differing byte. Over a host-only network
   such a timing difference is hard to use; our patch compares in constant time anyway (the time depends only on the
   lengths).
4. **No limits before authentication**: a thread per connection, no receive timeout. Whoever reaches the port can tie
   up x64dbg without the token (denial of service, no access). sandbox-ai's relay is the only client; the VM's
   host-only network is reached by this host alone - the reason the plugin must listen there and not on 0.0.0.0.
5. **A mistyped bind address meant every interface**: upstream's `parseIpAddr` returned 0 (INADDR_ANY) for anything
   it could not read ("localhost", a trailing blank, "1.2.3") and could overflow on long numbers; the log still showed
   the address as typed. Our patch refuses to start and says so in x64dbg's log; `0.0.0.0` typed as such still binds
   every interface (the human's choice: sandbox-ai's steps warn against it).
6. **Memory safety rests on the code alone in upstream's ReleaseFast build** (Zig's bounds and overflow checks off).
   The PE parsers (`GetImports`, `GetExports`, `ListSymbols`, `SearchSymbols`, `AnalyzeModule`, `DetectOEP`) read the
   sample's own headers - an attacker's data - with 32-bit RVA arithmetic that can overflow (`ord_base + ordinal`,
   `addr_names + i * 4`). Reads go through `DbgMemRead` (safe) into fixed buffers whose indices are bounded, so we
   found no write out of bounds; our build is **ReleaseSafe**: an overflow or a bad index ends in a panic (x64dbg
   closes) instead of undefined behaviour inside the debugger.
7. **Not thread-safe**: the event queues and the SSE table are shared by the debugger's callbacks and the connection
   threads without a lock (upstream removed `single_threaded` in 1.8 but added no lock). Lost or garbled event lines
   at worst; not a way in.
8. **`AllocateMemory` ignores its `protection`**: x64dbg's `alloc` gives read-write-execute memory; the tool reports
   the protection asked for.
9. **The token sits in `mcp_config.json`** in x64dbg's folder, readable by whatever runs in the VM - the sample
   included. A sample that reads it and reaches the port could drive x64dbg; in a VM without your network it reaches
   only the host-only network, where the plugin listens for sandbox-ai's relay. The steps tell you to treat the VM as
   lost after a sample ran (revert it to its snapshot) and to make a new token then.
10. **The plugin's answers are the sample's data**: strings, comments, labels, symbol names, the PEB's command line.
    sandbox-ai marks every result of this server untrusted (the run is tainted).

### Our patch (`patches/0001-sandbox-ai-mcp.patch`, 5 files)

- `cmdline.zig` (new) and `tools.zig`: before each of the 24 tools puts a string argument into a command line, the
  argument is walked with `cmdsplit`'s own state machine. It starts inside quotes when the tool puts it inside quotes.
  It is refused (an error result naming `ExecuteDebuggerCommand`) if it has a `;` outside quotes or a NUL, or if it
  does not end in the state it started in (an unclosed `"`, or a trailing `\` that would escape the tool's closing
  quote) - finding 1. Every argument that never split a line passes unchanged: addresses, expressions, paths,
  instructions and breakpoint commands the caller quoted (`"mov eax, 1"`, `"log a; log b"`). `ExecuteDebuggerCommand`
  is left as it is. The check has 2 tests of its own in `zig build test`.
- `mcp_server.zig`: `parseIpAddr` returns null for anything but a dotted IPv4 address of four numbers 0-255 (1-3 digits
  each); the server then does not start and logs why (finding 5). `tokenMatches`: the Bearer token compared in
  constant time (finding 3). A call result too large for its buffer is a JSON-RPC error (upstream 1.8, fc66a36).
- `json.zig`: the writer records an overflow; U+0000..U+001F are escaped as `\u00XX` (upstream 1.8 fc66a36 and 1.9
  576d041), with two tests of ours.
- `build.zig`: not single-threaded (upstream 1.8, fc66a36); `.strip = true` on both plugins (no PDB: the build is
  reproducible, see Build); `cmdline.zig`'s tests in `zig build test`.

### sandbox-ai's default rules (the entry's `rules`, signed with the catalog)

The user decided this on 2026-11-27: the agent may do everything in the debugger. The entry has no MCP rule, so every
tool runs unasked, `ExecuteDebuggerCommand`, `LoadBinary`, `AttachProcess`, memory writes and file dumps included. What
stays: every result is untrusted (`untrusted`: `x64dbg-results`, every tool) and taints the run, and the relay records
every call (`mcp-calls.jsonl`). To be asked, add a rule of your own to the `mcp` list of
`~/.config/sandbox-ai/rules.json`, for example
`{"id": "x64dbg-ask", "server": "x64dbg", "tool": "ExecuteDebuggerCommand", "decision": "ask"}`. The strictest rule
wins, so no entry can widen it.

### What CI proves, what only Windows proves

CI (`build.yml`): the tag's files by hash, the tool list against the source, the patch applies, upstream's and our
unit tests pass, both DLLs build twice with the same bytes, are DLLs of their machine with x64dbg's exports and only
the expected imports, the image starts and lists the 80 tools (`tools.json`), its calls are refused (`smoke.json`),
the DLLs' hashes go into the catalog entry; a report of upstream's v1.7 zip against our rebuild of the unpatched tag.
**Not smoked: every tool** - they need x64dbg on Windows (`smoke.json` `not_smoked`). sandbox-ai's own tests drive a
fake endpoint that answers as the plugin does (its tool list, its errors, its 401); `scripts/live_check.sh x64dbg-live`
checks the real plugin in your VM (initialize, tools/list, one read-only call).

## The other candidates (2026-11-26)

- **Wasdubya/x64dbgMCP** (GPL-3.0, since 2025-04, last change 2026-06, 614 stars): one C++ file (112 KB) and a Python
  stdio bridge (47 KB) that talks HTTP to the plugin. Not reviewed completely (the first candidate passed): a first look
  only - a two-part design (a Python process beside the debugger), stale for five months, an MSVC/CMake build.
- **SetsunaYukiOvO/x64dbg-mcp** (MIT, since 2025-11, 1.0.12 of 2026-10-28, 562 stars): C++ with CMake, 196 files; its
  repository carries **prebuilt import and static libraries** (`x64dbg.lib`, `x64bridge.lib`, `jansson_x64.lib`,
  `lz4_x64.lib`, `XEDParse_x64.lib`, ...): not reviewable as they are, they would have to come from x64dbg's own
  release. Not reviewed completely (the first candidate passed).
- AgentSmithers/x64DbgMCPServer (C#, **no licence**: not redistributable), HxT9/x64dbg_mcp and cipherwire/x64dbg-mcp
  (GPL-3.0, a few stars, weeks old): not considered further.
- duty1g's repository has 2,876 stars and 341 forks in three months, and copies with the same description under other
  accounts: an unusual pattern, so nothing prebuilt of it is trusted - only its source, read here, built here.
