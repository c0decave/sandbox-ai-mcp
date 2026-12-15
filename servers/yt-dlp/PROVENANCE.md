# yt-dlp - provenance and audit

| | |
|---|---|
| MCP server | this repository, `src/server.py` (MIT): the four tools, the URL and language checks, the address guard, the worker process per call, the subtitle parsers; reviewed by construction (below) |
| Engine | yt-dlp **2026.10.26** (yt-dlp/yt-dlp, Unlicense, `LICENSES/yt-dlp-Unlicense.txt`), the PyPI wheel `yt_dlp-2026.10.26-py3-none-any.whl` uploaded 2026-10-26 22:25 UTC (30 days before this review), SHA-256 `a05c5b5d8562f7e8a62f5334348b406af4930d56d3a65f8021d14af0e22339ae` (in `requirements.txt`, installed with `--require-hashes`). 2026.11.23 is too new. Installed **without extras**: the wheel declares no dependency outside its extras, so no requests, urllib3, curl-cffi, websockets, brotli, mutagen, pycryptodomex or certifi-by-yt-dlp is installed for it. Of the `default` extra only `yt-dlp-ejs` is taken (next row); deno comes as a binary (row after) |
| Challenge solver scripts | `yt-dlp-ejs` **0.8.0** (yt-dlp/ejs; `Unlicense AND MIT AND ISC`: the package is Unlicense, its bundled `meriyah` 6.1.4 is ISC and `astring` 1.9.0 is MIT; `LICENSES/yt-dlp-ejs-Unlicense-MIT-ISC.txt`), the PyPI wheel `yt_dlp_ejs-0.8.0-py3-none-any.whl` uploaded 2026-03-17 22:49 UTC (273 days before this pin), SHA-256 `79300e5fca7f937a1eeede11f0456862c1b41107ce1d726871e0207424f4bdb4`, the sdist's `d5fa1639f63b5c4af8d932495f60689d5370f1a095782c944f7f62a303eb104e` (both in `requirements.txt`, installed with `--require-hashes`). It is exactly the version yt-dlp 2026.10.26 pins in its `default` extra (`yt-dlp-ejs==0.8.0`) and the version of its vendored hashes (`vendor/_info.py`: `VERSION = '0.8.0'`); 0.9.0 (2026-12-05) is too new. A wheel of two minified JavaScript files (`yt/solver/lib.min.js` 151,561 bytes, `core.min.js` 6,945 bytes) and three tiny Python files, no dependency, nothing that runs at import time |
| JavaScript runtime | deno **2.9.8** (denoland/deno, MIT, `LICENSES/deno-MIT.txt`), the official release zip `deno-x86_64-unknown-linux-gnu.zip` (41,963,064 bytes) of the GitHub release `v2.9.8`, published 2026-10-21 15:28 UTC (55 days before this pin), SHA-256 `e890975bc2549807bbcc0b584ffafda72cc7c93349dd99c80483dd784f6c4609` (equal to the release's `.sha256sum` file and to GitHub's asset digest; checked by `ADD --checksum` at build time). 2.9.9 (2026-12-09) is too new; yt-dlp 2026.10.26 asks for `deno>=2.9.8` (its `deno` extra) and supports 2.3.0 and up. Unpacked to `/opt/deno/deno` (96,055,992 bytes). The images are linux/amd64 only (`build.yml`: `platforms: linux/amd64`), so only the x86_64 asset is pinned; an arm64 image would need `deno-aarch64-unknown-linux-gnu.zip` (`d49596c20b9788cf8f5d8ddf644103d4bde56ed239753f0bdb92ba9361d51905`) |

| Python packages | `mcp==1.30.0` and the shared lock (byte-identical to servers/jadx's, reviewed there), then yt-dlp |
| Debian packages | `tini=0.19.0-3+b8` (the init), `python3=3.13.5-1`, `python3-venv=3.13.5-1` (purged after the venv is made), `ca-certificates=20250419+deb13u1` (the CA store yt-dlp verifies with: compat option `no-certifi`) |
| Base image | the `debian:trixie-slim` digest in `Dockerfile` |
| Network | full (any video site and its CDNs); every name yt-dlp looks up must resolve to public addresses |

## Why our own server, and not kevinwatt/yt-dlp-mcp

The research's upstream, `@kevinwatt/yt-dlp-mcp` 0.10.2 (npm, MIT, 2026-10-29), is a TypeScript wrapper that spawns
the `yt-dlp` command line: 10 tools, among them video and audio **downloads** into a folder, on the MCP TypeScript SDK
(express, its own dependency tree), zod, spawn-rx and rimraf, built from source by an npm `prepare` script. The brief
asks for metadata and subtitles only. An own Python server on the shared lock calls yt-dlp as a library with exactly
the read options below and adds what the wrapper lacks: a worker process per call with a time limit, an address guard,
bounded answers. Nothing of the wrapper is used. (Round 2 re-implemented youtube-transcript without yt-dlp because
yt-dlp was not needed there; for a server whose point is yt-dlp's site support it is the engine, reviewed as below.)

## yt-dlp 2026.10.26 (2026-11-25) - the core read, the extractors reviewed on what they can do at run time

The wheel holds 1,044 Python files, 240,981 lines: the core (`YoutubeDL.py` 4,552, `networking/` 2,606, `utils/`
7,330, `plugins.py`, `cache.py`, `cookies.py`, `update.py`, `jsinterp.py`, `postprocessor/` 2,449, `downloader/`
4,275, ...) and **972 extractor modules with 211,292 lines**, one per site. Like the engines of jadx, ghidra and the
lsp servers, it was not read line by line in full: the code on this server's path was read (the parameters below and
what they switch off, `plugins.py` whole, `networking/_helper.py` and `_urllib.py` on connections, TLS and redirects,
`cache.py`, `YoutubeDL.__init__`/`extract_info`/`urlopen`, `extractor/common.py` on downloads, netrc and page dumps),
and the whole package was searched for what code can do beyond fetching web pages:

| Concern | Found | Here |
|---|---|---|
| Processes | `subprocess`/`Popen` in 16 modules: `YoutubeDL` (`bidi_workaround`: fribidi), `extractor/common.py` (`netrc_cmd`: a shell command), `cookies.py` (browser keyrings for `cookiesfrombrowser`), the downloaders and post-processors (ffmpeg, aria2c, rtmpdump, AtomicParsley), `update.py` (the self-update), `extractor/openload.py` (PhantomJS, used by 3 extractors, only when a `phantomjs` executable exists), `extractor/youtube/jsc/_builtin/*` (deno, node, bun, quickjs for YouTube's player challenges; see "deno" below), `utils` (`get_exe_version`) | none of these parameters is set; `js_runtimes` is `{"deno": {"path": "/opt/deno/deno"}}`: deno only (the other runtimes are not enabled), by that path (no search of `PATH`); nothing is downloaded or post-processed; the image has no ffmpeg, phantomjs, node, bun, quickjs or fribidi, so the one probe that runs by itself (format selection asks whether ffmpeg can merge) finds nothing to start. The worker runs with `PATH=/usr/bin:/bin` |
| Dynamic code | `plugins.py` imports `yt_dlp_plugins` packages from the user's and the system's config folders, the executable's folder and every `sys.path` entry, and an old-style `ytdlp_plugins/<type>/__init__.py` | the worker sets `plugin_dirs` to `[]` (what `--no-plugin-dirs` does) before the first `YoutubeDL`, and `YTDLP_NO_PLUGINS=1`: `load_plugins` returns at once; the venv has no such package and the image's root is read-only. `jsinterp.py` is yt-dlp's own JavaScript interpreter in Python (no `eval`/`exec`); `importlib` elsewhere loads yt-dlp's own lazy extractor modules |
| Remote code | `remote_components` (yt-dlp-ejs scripts from GitHub or npm for YouTube's challenges) | `[]` (neither `ejs:github` nor `ejs:npm`): the solver scripts come from the installed `yt-dlp-ejs` package (the first source yt-dlp tries; the cache source is off with `cachedir: False`, the GitHub source needs `ejs:github`, the npm one `ejs:npm`); nothing is downloaded at run time |
| Updates, telemetry | `update.py` checks GitHub releases - only for the command line's `-U`/`--update-to` | the command line is not used (its `bin/yt-dlp` entry point is removed from the image); no telemetry in the package |
| Files | writes: downloads, `.part` files, info JSON, subtitles, thumbnails, archives, `write_pages` dumps, the cache (`~/.cache/yt-dlp`: YouTube signature data), cookie files | `skip_download`, `simulate`, no `write*` option, `cachedir: False`, no cookie file: nothing is written (the root file system is read-only anyway; `/tmp` is the worker's cwd) |
| Credentials | `.netrc`, `netrc_cmd`, `username`/`password`, `cookiefile`, `cookiesfrombrowser`, `client_certificate` | none set (`usenetrc: False`); the worker gets no secret and none exists in the container |
| Network | its own urllib handler (requests, curl-cffi and websockets are not installed); every connection resolves through `socket.getaddrinfo` (`networking/_helper.create_connection`, `socks.py`); TLS with the CA store, certificates verified (`nocheckcertificate` not set); the environment's proxy variables are honoured | the worker's guard replaces `socket.getaddrinfo` and drops every non-public address (loopback, private, link-local, CGNAT, multicast, reserved; IPv4-mapped and 6to4 judged by the IPv4 inside); a name left without one fails like a missing name - redirects, embeds and CDN hosts included. The worker's environment has no proxy variable |
| Input parsing | the extractors parse HTML, JSON, XML and JavaScript from the sites | in a worker process of its own: a hang or a crash ends that call only (killed with its process group after 50 s) |

## deno and the challenge solver - what yt-dlp 2026.10.26 does with them (read in the wheel)

YouTube's player script hides the signature and `n` parameter behind JavaScript; without solving them yt-dlp gets no
player response (CI run job 152521785233, 2026-12-15: "Failed to extract any player response ... No supported
JavaScript runtime could be found"). Since late 2025 yt-dlp solves them with an external JavaScript runtime. Read in
`extractor/youtube/jsc/_builtin/deno.py` and `ejs.py`:

- **Command:** `<deno> run --ext=js --no-code-cache --no-prompt --no-remote --no-lock --node-modules-dir=none
  --no-config --no-npm --cached-only -` (the last two when the solver is the package, not the npm variant), the script on
  **stdin**. There is **no `--allow-*` flag**: deno's permission model denies file system, network, environment,
  subprocess, FFI and system-information access by default, and `--no-prompt` makes a denied access an error instead of
  a question. Optional flags only on request of the caller (`--unsafely-ignore-certificate-errors` for
  `nocheckcertificate`, `--v8-flags=--jitless` for an extractor argument): neither is set. Checked here with deno 2.9.8 on
  the same command line: `Deno.readTextFileSync`, `fetch` and `Deno.env.get` all throw `NotCapable`; the script's output is
  its stdout only.
- **The script** is `lib` + `core` of yt-dlp-ejs 0.8.0 (the `PYPACKAGE` source, tried first) and the player script of the
  video, as one JSON request; yt-dlp checks the package's version against the one its vendored hashes name (the same
  major and minor) before running it. The player script is data fetched by yt-dlp's own (guarded) networking from
  YouTube; deno itself opens **no connection** (`--no-remote`, no `--allow-net`), so the address guard is not bypassed
  and no new host is contacted.
- **Environment:** yt-dlp hands its own environment to deno; the worker's has no secret and no proxy variable (`PATH`,
  `LANG`, `HOME`, `YTDLP_NO_PLUGINS`, the CA variables) plus `DENO_NO_UPDATE_CHECK=1`, `DENO_NO_PROMPT=1` and
  `DENO_DIR=$HOME/deno`. deno has no telemetry unless OpenTelemetry is switched on by `OTEL_DENO` (not set); the
  variable switches off deno's check for a newer version. deno writes two
  small analysis caches into `DENO_DIR` (yt-dlp's "known issue: cannot avoid the analysis cache"); where `DENO_DIR` is
  not writable it runs without (checked), so the read-only root file system is no obstacle.
- **Not used:** `ejs:github` and `ejs:npm` (code fetched at run time; `remote_components` stays `[]`), the npm variant of
  the solver (`--cached-only`, no npm package is cached), node, bun and quickjs.

Not verified by reading deno's source: deno is a prebuilt binary of about 96 MB (V8 and some hundred Rust crates; only its
own MIT licence text is shipped, as upstream's `LICENSE.md`, not the notices of its dependencies). Its release is the
vendor's, pinned by SHA-256; what runs it is limited as above.

## This server

**Tools (4, read-only):** `get_video_info(url, start_line)` - title, channel (with followers), site and id,
upload date, length, views, likes, comments, live status, age limit, availability, categories, tags, chapters,
subtitle languages, the number of formats and the best height, the description (5,000 characters); a playlist or
channel: its first 50 entries (flat: no request per entry). `list_subtitles(url)`. `get_subtitles(url, lang,
automatic, timestamps, start_line)` - the uploader's track first (else the automatic one, or only one kind), read as
json3, WebVTT or SRT (8 MiB at most), tags and entities removed, the rolling repeats of automatic captions dropped,
one cue per line with its start time. `search_videos(query, max_results)` - YouTube's search (`ytsearchN:`), at most 30
results. No tool downloads media or writes a file.

**Arguments:** a URL must be http(s) without user or password, its host a public address or a name that is not
`localhost`, `*.local`, `*.internal`, `*.lan`, `*.home.arpa`, `*.onion`, `*.i2p` or without a dot (an 11-character YouTube
id is taken too); the worker's guard then checks what the name resolves to. A language code is 1-35 letters, digits,
`-`, `_`. Answers: at most 400 lines and 24,000 characters, `start_line` goes on; control and direction characters of
the sites' texts are replaced.

**The worker:** `server.py --worker` with `python -I`, a JSON request on stdin, a JSON answer on stdout (at most
16 MiB read), stderr discarded, a new session (killed as a group), the environment `PATH`, `LANG`, `HOME` (and
`SSL_CERT_FILE`/`SSL_CERT_DIR` where the operator set them), nothing else. Only the fields listed in `_plain` leave it
(no format URLs, no HTTP headers, no cookies).

## Verification (2026-11-25, here; no Podman in this sandbox)

yt-dlp from the pinned wheel (SHA-256 checked) in a throwaway venv with the shared lock, the server over stdio:
- `tests/test_yt_dlp.py`: 12 tests passed, among them yt-dlp itself against a page served on the loopback (the
  generic extractor finds the HTML5 video and its WebVTT track; metadata, the subtitle text, a missing language) with
  the guard opened for that test only, and the guard refusing the same page ("refused: 127.0.0.1 has no public
  address"); the worker killed at its time limit; its environment.
- `smoke.json`: 7 of 10 calls passed here - TED (`get_video_info`, `list_subtitles`: TED's extractor lists no
  subtitles for that talk), the refusals, and `localtest.me` (a public name for 127.0.0.1) refused by the guard; the
  three YouTube calls could not run here: this sandbox's egress resets connections to YouTube.

## deno and yt-dlp-ejs (2026-12-15, here)

The pins above were checked in a throwaway venv (yt-dlp 2026.10.26 and yt-dlp-ejs 0.8.0 by wheel, deno 2.9.8 from the
pinned zip, SHA-256 verified), the server's worker on YouTube from this sandbox:
- yt-dlp finds the runtime (`deno 2.9.8`, supported), takes the solver scripts from the python package (`lib` and `core`
  v0.8.0, variant minified) and runs exactly the command line above; the video's metadata and the subtitles come back.
- **Found, not fixed (the pins are old enough, the newer ones are not):** against YouTube's current player (`6a2b8527`)
  the 0.8.0 solver fails inside deno (`a.addOnDisposeCallback is not a function`): yt-dlp then warns that the signature and
  `n` challenges failed ("Some formats may be missing"), the 48 formats it did get have no solved URLs; metadata and
  subtitles are not affected. yt-dlp 2026.10.26 requires exactly ejs 0.8.0 (major and minor must match its vendored
  version), so a newer solver needs a newer yt-dlp: 2026.11.23 (old enough) pins ejs 0.8.0 as well; 2026.12.6
  (2026-12-06, pins ejs 0.9.0 and deno 2.9.8 in its `pin-deno` extra) is old enough on 2026-12-20, ejs 0.9.0 (2026-12-05)
  on 2026-12-19. Whether 0.9.0 fixes that error was not tested (this sandbox's package proxy refuses both). Re-pin
  then if YouTube's players keep breaking 0.8.0.

**Only CI or a real host can prove:** YouTube with deno (metadata, subtitles, search) from a CI
address (bot checks are marked `upstream_limited`; a missing runtime is not), the other sites, the image build (its self-test runs the worker),
the smoke runs under Podman and Bubblewrap, behind a Tor profile.
