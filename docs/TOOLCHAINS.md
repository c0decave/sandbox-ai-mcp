# Build toolchains

`toolchains/NAME/toolchain.json` is the recipe of a toolchain sandbox-ai mounts read-only into a sandbox at
`/opt/toolchains/NAME` (`sandbox-ai AGENT --toolchain NAME`, `sandbox-ai toolchain attach RUN NAME`; sandbox-ai's
`docs/TOOLCHAINS_DESIGN.md` has the format of an entry, the mount and the threat model). This repository builds
them, tests them and publishes `toolchains.json`, signed with the key that signs `catalog.json`.

| toolchain | what | older versions (`NAME@LINE`) | from | needs of the system |
|---|---|---|---|---|
| `go` | Go 1.27.3 | `go@1.26`: 1.26.10 | dl.google.com (`.sha256`) | nothing but the kernel |
| `python` | CPython 3.14.10 with pip, uv 0.13.7 | `python@3.13`: 3.13.18, `python@3.12`: 3.12.16, `python@3.11`: 3.11.18 | python-build-standalone 20261026, astral-sh/uv (GitHub, `SHA256SUMS`) | glibc 2.17 (aarch64: also libgcc_s) |
| `jdk` | Temurin 21.0.13+9, Maven 3.9.16, Gradle 9.9.0, Kotlin 2.4.21 | `jdk@17`: 17.0.21+9, `jdk@11`: 11.0.33+10 (Gradle 8.14.6: Gradle 9 needs Java 17) | adoptium (GitHub), Maven Central, gradle-distributions, JetBrains/kotlin | glibc 2.17 |
| `zig` | Zig 0.17.1 | - | the Zig project's wheel on PyPI | nothing but the kernel |
| `cc` | cc, c++, gcc, g++, clang as `zig cc`; CMake 4.4.4, Ninja 1.13.2 | - | Kitware, ninja-build (GitHub); requires `zig` | glibc 2.17 (aarch64: 2.28, CMake), libstdc++, libgcc_s (Ninja) |
| `node` | Node.js 26.13.0 with npm, TypeScript 6.0.3 | `node@24`: 24.22.2, `node@22`: 22.23.4 | nodejs.org (`SHASUMS256.txt`, signed), npm | glibc 2.28, libstdc++, libgcc_s, libatomic |
| `dotnet` | .NET SDK 10.0.403 | - (.NET 8 and 9 ended 2026-11-10) | builds.dotnet.microsoft.com (SHA-512 of dotnet/core) | glibc 2.27, libstdc++, libgcc_s, libssl 3 |
| `rust` | Rust 1.99.1: rustc, cargo, rustfmt, clippy | `rust@1.98`: 1.98.1, `rust@1.97`: 1.97.1 | static.rust-lang.org (OpenPGP signature); requires `cc` | glibc 2.17, libgcc_s |
| `android-sdk` | the Android SDK, API 37: platform and build-tools 37.0.0, platform-tools 37.0.1, command-line tools 23.0, NDK r30, CMake 4.1.2 and 3.22.1 | `android-sdk@36`: 36.0.0, `android-sdk@35`: 35.0.0 (one API level each) | dl.google.com, **on the user's machine** (a local recipe, below); requires `jdk`; x86_64 only | glibc 2.28, libgcc_s, libz |
| `pyside6` | Qt for Python: PySide6 6.12.0 with Qt 6.12.0 itself (every module, Designer, Linguist, Assistant, `pyside6-uic` ...) | `pyside6@6.11`: 6.11.3 (Qt's LTS line) | The Qt Company's wheels on PyPI (its JSON API's SHA-256); requires `python`; x86_64 only | glibc 2.34 and 16 libraries (below) |
| `qt` | Qt for C++: the Qt SDK (headers, libraries, CMake packages, mkspecs, moc, uic, rcc, qmake ...) | `qt@6.11` | download.qt.io's online repository (`ARCHIVE.sha256`); requires `pyside6`; x86_64 only | as `pyside6`; GCC from the image or the host |
| `art` | ImageMagick 7.1.2-38, FFmpeg 9.1, VTracer 1.0.0, potracer, CairoSVG 2.9.1; numpy 2.5.5, Pillow 13.0.0, OpenCV 5.1 (headless) for Python 3.14 | - | GitHub releases (ImageMagick, FFmpeg-Builds, VTracer), PyPI (JSON API's SHA-256); requires `python` | glibc 2.29, libgcc_s, libstdc++, libz; at run time libcairo (cairosvg) |
| `art-blender` | Blender 5.3.1 (Cycles, EEVEE, Workbench, bpy) | - | download.blender.org (its `.sha256`); x86_64 only | glibc 2.28 and 11 libraries (X11, its Xext, Xfixes, Xi, Xrender, xkbcommon, SM, ICE, GL, libstdc++, libgcc_s); EGL and Mesa for EEVEE |
| `music` | scores (LilyPond 2.26.0, Verovio 6.4.1, music21 10.5.2) to PDF/PNG, MIDI (mido, pretty_midi), MIDI to WAV/FLAC/MP3/Ogg with the GeneralUser GS SoundFont (spessasynth_core), effects (pedalboard 0.9.26, pydub), FFmpeg 9.1, analysis (librosa 1.0.1, numpy, scipy) | - | gitlab.com/lilypond (package API SHA-256), BtbN/FFmpeg-Builds (`checksums.sha256`), PyPI, npm (`dist.integrity`), mrbumpy409/GeneralUser-GS (pinned commit); requires `python` (3.14) and `node`; LilyPond x86_64 only | glibc 2.28, libstdc++, libgcc_s, libz, libatomic |
| `blood` | Blood 0.0.25 (Anomaly; pre-alpha): `blood` (check, test, build, run, lint, pkg, lsp, guide) with its standard library, `blood-skill` (Blood's agent skill: SKILL.md, references, examples) | - | github.com/anomalyco/blood releases (`SHA256SUMS.txt`, unsigned; equal to GitHub's release attestation); requires `zig` (Blood's Clang and wasm-ld are zig's); **exempt from the 14-day rule** (the user, 2026-12-28) | glibc 2.27 |
| `ruby` | Ruby 4.0.10 with RubyGems and Bundler 4.0.20, irb, rake, rdbg, rbs, typeprof, Ruby's bundled gems; `ruby-help` | - | jdx/ruby's portable build (GitHub, SLSA provenance) | glibc 2.17, libgcc_s; gems with C code: the image's gcc and make |
| `php` | PHP 8.5.13 (CLI, static) with mbstring, curl, openssl, pdo_sqlite, zip, xml, json ... (no intl), Composer 2.11.4; `php-help` | - | StaticPHP's prebuilt binary (dl.static-php.dev, its SHA-256), getcomposer.org (`composer.phar.sha256sum`, OpenPGP signature) | nothing but the kernel |
| `voice` | speech on the CPU, offline: `say` (Piper 1.9.1 with German Thorsten and US English LJSpeech; Kokoro, KittenTTS, sherpa-onnx voices on demand), `transcribe` (faster-whisper 1.2.1 with Whisper base, whisper.cpp through pywhispercpp 1.5.1, sherpa-onnx 2.0.4 for Moonshine, SenseVoice, Parakeet, Canary; Vosk 0.3.45), `vad` (Silero), `diarize`, `voice-serve` (OpenAI-compatible), `voice-models`, FFmpeg 9.1 | - | PyPI (JSON API SHA-256), Hugging Face (LFS SHA-256 of rhasspy/piper-voices, Systran, ggerganov/whisper.cpp), k2-fsa/sherpa-onnx and BtbN/FFmpeg-Builds (GitHub's asset digests, `checksums.sha256`); requires `python` (3.14); models on demand from huggingface.co, github.com, alphacephei.com | glibc 2.28, libstdc++, libgcc_s, libz, libatomic |
| `voice-torch` | Chatterbox 0.1.7 (Resemble AI, MIT: voice cloning, English, 23 languages with the multilingual model, Turbo) on PyTorch 2.15.0's CPU build, `voice-torch-tts`; `say -e chatterbox` of `voice` runs it | - | download.pytorch.org/whl/cpu (its index's SHA-256), PyPI (JSON API SHA-256); requires `python` and `voice`; weights on first use from huggingface.co (pinned revisions) | glibc 2.28, libstdc++, libgcc_s, libz, libatomic |

Not here yet, and why: Erlang/OTP and Elixir (the builds
of builds.hex.pm need OpenSSL 3, libtinfo and glibc 2.34 and an install step that runs their code), Haskell (GHC's
binary distributions are per distribution, call gcc and binutils and link gmp, numa, tinfo and ffi of the system)
and Swift (one distribution's build, about 3 GiB, needs that distribution's gcc and libc development files). Each
needs a decision first: whose build to trust, or a build from source in this CI.

## Qt

Two toolchains, two upstreams, both written by `scripts/qt_recipe.py` from upstream's own metadata (never by hand):

```bash
python3 scripts/qt_recipe.py pyside6 6.12.0 --write               # toolchains/pyside6/toolchain.json
python3 scripts/qt_recipe.py pyside6 6.11.3 --line 6.11 --write   # toolchains/pyside6/6.11/toolchain.json
python3 scripts/qt_recipe.py qt 6.12.0 --write                    # toolchains/qt/toolchain.json (needs download.qt.io)
python3 scripts/qt_recipe.py qt 6.11.3 --line 6.11 --write
python3 scripts/toolchain.py check                                # the 14-day rule, the pins
```

- **`pyside6`** (Python): the wheels shiboken6, PySide6_Essentials, PySide6_Addons (6.12: also PySide6_WebEngine,
  PySide6_Pdf) for manylinux x86_64, with the URL, SHA-256 and upload day of PyPI's JSON API, unpacked into
  `python/`; `PYTHONPATH={prefix}/python` makes `import PySide6` work in the python3 on PATH and in a virtual
  environment (sandbox-ai takes `PYTHONPATH` from a toolchain only as a folder of its own tree, and the build
  refuses a tree whose folder holds a name of Python's standard library or a `sitecustomize`). They carry Qt
  itself; nothing is installed from a registry (`allow` is empty: the toolchain `python` opens PyPI unless it is
  mounted offline). 6.12.0: an archive of 173 MiB, 661 MiB unpacked (6.11.3: 639 MiB). `QT_QPA_PLATFORM=offscreen` where nothing set it (sandbox-ai's `--gui` sets `xcb`).
- **`qt`** (C++): the 7z archives of the open-source online repository (desktop `gcc_64`, the add-ons of `ADDONS`,
  the extensions Qt WebEngine and Qt PDF), named by its `Updates.xml`, each pinned by the SHA-256 download.qt.io
  publishes beside it; never debug information, sources, documentation, examples, or a package outside the lists.
  aqtinstall is not used (py7zr and nine packages below it would have to be read in full): `scripts/toolchain.py`
  reads 7z through `bsdtar`, which only decodes - every file is written by the builder, with its checks. Each
  archive goes where the `Extract` operation of its package in `Updates.xml` puts it: `@TargetDir@/VERSION/gcc_64`
  is the prefix (the archives hold `include/`, `lib/`, ... relative to it, nothing to strip), ICU's
  `.../gcc_64/lib` is `"to": "lib"`; an archive without such an operation, or one aimed elsewhere, is refused when
  the recipe is written. (CI run 45652957013 stripped two parts as for a `VERSION/gcc_64/` layout: qtbase's
  `include/QtGui/QtGui` became the file `QtGui` where qtgrpc's `include/QtProtobufQtGuiTypes/QtGui/` had made a
  folder `QtGui`, and the unpacker refused, rightly.) What the Qt installer does after unpacking are steps:
  `bin/qt.conf`, `libexec/qt.conf`; `mkspecs/qconfig.pri` of 6.11.3 and 6.12.0 has no `QT_EDITION`/`QT_LICHECK`
  line to set. The `prefix=` of `lib/pkgconfig/*.pc` stays Qt's build path `/home/qt/work/install` (the installer's
  QtPatch would set it; CMake and qmake do not read these files). The recipes of 6.12.0 and 6.11.3 were written by
  the two commands above and are in the matrix of `toolchains.yml` (x86_64 only, aarch64 in its `exclude`).
- **The compiler.** Qt's builds are GCC's (libstdc++). The toolchain `cc` is Clang with libc++: Qt's exported
  functions with `std::` types in their signature (`QTimer::singleShot(std::chrono...)`, `QObject::startTimer`,
  `QMetaType::registerConverterFunction(std::function...)`: 100 symbols in Qt Core alone) do not link with it. `qt`
  therefore does not require `cc`: its smoke test and sandbox-ai's preset `qt-cpp` use GCC, make, CMake and Ninja of
  the image (the variant `gcc`; under Bubblewrap the host's) - `smoke_apt` names the packages.
- **Licenses.** LGPL-3.0-only, GPL-2.0-only or GPL-3.0-only (some modules GPL-3.0-only). The wheels and archives
  hold no license text, so each tree gets `licenses/` (from the release's tag in github.com/pyside/pyside-setup and
  github.com/qt/qtbase, pinned) and `NOTICE.txt` (what it is, the third-party code inside, the source archives of
  exactly these binaries); the entry's `sources` name every download. Nothing of the commercial-only editions.
- **What it needs.** glibc 2.34 and `libstdc++`, `libgcc_s`, `libz`, `libzstd`, `libglib-2.0`, `libgthread-2.0`,
  `libEGL`, `libGL`, `libX11`, `libfontconfig`, `libfreetype`, `libxkbcommon`, `libbrotlicommon`, `libbrotlidec`,
  `libgssapi_krb5`, `libdbus-1` (Qt Core, Gui, Widgets, Qml, Quick, Network, D-Bus: measured on the wheels of 6.11.3
  and 6.12.0; sandbox-ai's images have all 16). `optional`, noted but not checked at a start: the xcb and Wayland
  platforms, Multimedia (libpulse), WebEngine (Chromium's libraries), the GTK theme, CUPS, SQL drivers other than
  SQLite. **aarch64 is not offered**: Qt's builds for it need glibc 2.38, sandbox-ai's images have 2.36, and an
  entry needs its Podman smoke test.

## Graphics (art, art-blender)

Two toolchains for graphics work by an agent, every tool headless: `art` (x86_64 and aarch64; its version is the
bundle's, `2026.12.1`) and `art-blender` (Blender alone, 1.3 GB unpacked, x86_64 only). Each tree has a `README.md`
the agent reads with `art-help` / `art-blender-help`: the commands and examples (convert and resize, SVG to PNG and PDF,
bitmap to SVG, a video from frames, a bpy scene rendered to PNG). No tool updates itself or reports anything; nothing
is fetched at run time; `hosts` and `allow` are empty.

| part | version, released | from | verified by | licence |
|---|---|---|---|---|
| FFmpeg (`ffmpeg`, `ffprobe`) | 9.1 (n9.1-7-gb19b76de55), 2026-11-30 | github.com/FFmpeg-Builds/FFmpeg-Builds (BtbN), the monthly release `autobuild-2026-11-30-12-45` (monthly releases are kept two years, the daily ones two weeks) | its `checksums.sha256` and GitHub's digest (equal) | GPL-3.0-or-later (the GPL build: x264, x265) |
| ImageMagick (`magick`, `convert`, `identify`, `mogrify`, `montage`, `composite`, `compare`) | 7.1.2-38, 2026-12-13 | github.com/ImageMagick/ImageMagick release, the portable Q16-HDRI build for glibc (librsvg, cairo, pango, libheif, libjxl ... built in; its SBOM `.cdx.json` beside it) | GitHub's digest | ImageMagick |
| libgomp.so.1 (for ImageMagick) | GCC's, in scikit-learn 1.10.0's manylinux wheel, 2026-12-09 | PyPI | PyPI's SHA-256 | GPL-3.0-or-later WITH GCC-exception-3.1 |
| VTracer (`vtracer`) | 1.0.0, 2026-11-30 | github.com/visioncortex/vtracer release (static, musl) | GitHub's digest | MIT |
| Python packages | numpy 2.5.5, Pillow 13.0.0, opencv-python-headless 5.1.0.95, CairoSVG 2.9.1 (cairocffi 1.7.1, cffi 2.1.1, pycparser 3.12, cssselect2 0.10.1, tinycss2 1.5.1, webencodings 0.6.1, defusedxml 0.7.1), vtracer 1.0.0, potracer 0.0.4 | PyPI, CPython 3.14 wheels | PyPI's SHA-256 | BSD-3-Clause, MIT-CMU, Apache-2.0, LGPL-3.0-or-later, MIT-0, PSF-2.0, MIT, GPL-2.0-or-later |
| Blender (`blender`, toolchain `art-blender`) | 5.3.1, 2026-12-08 | download.blender.org | blender.org's `blender-5.3.1.sha256` (unsigned, https) | GPL-2.0-or-later |

- **ImageMagick.** The portable glibc build needs `libgomp.so.1` (OpenMP), which sandbox-ai's images do not have, and
  the musl build needs musl's loader and LLVM's `libomp`. GCC publishes no binaries: the one file is taken out of the
  scikit-learn wheel (auditwheel's copy of the manylinux image's GCC), put beside `magick` as `imagemagick/lib/
  libgomp.so.1` and found through `LD_LIBRARY_PATH`, which the wrapper `bin/magick` sets for `magick` alone. The
  portable build looks for fontconfig in a folder of its build machine: the wrapper names the system's (`/etc/fonts`)
  unless the caller set one. It reads PDF, PS and EPS only with Ghostscript (AGPL, not here); it writes them.
- **FFmpeg.** BtbN's static builds (made by GitHub Actions in a public repository; ffmpeg.org's download page links
  them; x86_64 and aarch64) of the release branch 9.1; `ffplay` (a player) is left out. 342 MB of the
  tree on x86_64: the GPL build links every codec statically.
- **Python.** The wheels are CPython 3.14's, unpacked into `python/` (`PYTHONPATH={prefix}/python`): `art` requires
  `python`, so `python3` on PATH is the toolchain's and `import numpy, PIL, cv2, cairosvg, vtracer, potrace` work
  there and in a virtual environment. `cairosvg` loads the system's `libcairo.so.2` at run time (sandbox-ai's agent
  images have it). `potracer` is our 80-line command around potracer (the Python port of Potrace 1.16; its own
  `potrace-cli` needs `pkg_resources`, which Python 3.14 has not, and installs a package named `cli`).
- **Blender.** The official build, unchanged; `bin/blender` always passes `--offline-mode` (no extension repositories
  or remote asset libraries, whatever a preference says) and refuses `--online-mode`. Its Python ignores PYTHONPATH.
  Cycles renders on the CPU; EEVEE and Workbench without a display use EGL with the system's Mesa (llvmpipe) - tried
  with a 160x120 scene: Cycles 2 s, EEVEE 30-40 s. blender.org builds Linux for x86_64 only (ARM: macOS and Windows).
  Blender links `libXi`, `libXrender` (X11) and, through USD, `libSM`, `libICE`: every agent image installs them, and
  sandbox-ai's `toolchains.OWN_IMAGE` names them from 0.2.90 on - before it, a Podman start (and this CI's Podman
  smoke test) refuses `art-blender`; under Bubblewrap the host's are checked.
- **Left out.** Inkscape, GIMP and Krita (their Linux builds are AppImages only: unpacking one runs its own code or
  needs a squashfs reader; their batch work is covered by cairosvg, ImageMagick's librsvg, Pillow and OpenCV), resvg
  (its Linux builds 0.49 and 0.50 need glibc 2.43), autotrace (no maintained relocatable Linux build), Ghostscript.

## Music

`scripts/music_recipe.py --write` writes `toolchains/music/toolchain.json` (the wheels resolved with
`uv pip compile --python-version 3.14 --only-binary :all:` for both architectures, pinned with PyPI's SHA-256; the
scripts of `toolchains/music/files/` are its `write` steps). The agent reads `music-help` (the toolchain's
`README.md`): `engrave` (LilyPond `.ly`; MusicXML, MEI, ABC, Humdrum and MIDI through Verovio to a vector PDF and
PNG), `midi-render IN.mid OUT.wav|flac|mp3|ogg|opus|m4a` (spessasynth_core under the toolchain `node`, piped into
FFmpeg), `audio-analyze FILE [--json]` (tempo, beats, onsets, pitch, loudness, spectrum), `ffmpeg`/`ffprobe`, and
the Python packages on `PYTHONPATH`. Nothing is fetched at run time (`librosa.ex()` would: the README says so).

- **x86_64 only: LilyPond.** Upstream publishes no Linux build for aarch64: there `lilypond` and its converters are a
  script that says so (exit 127) and `engrave` takes MusicXML through Verovio. A step's `"arches"` keeps it to one
  architecture.
- **Guile's compiled files.** sandbox-ai's unpacker gives every file the time it was unpacked, in the archive's
  order: LilyPond's `.go` files in `lib/` came before their sources in `share/` and Guile compiled them anew (which
  fails). They are moved to `lilypond/zz-ccache/` (after `share/`) and `etc/relocate/guile.reloc` names that folder.
- **Left out.** FluidSynth (no Linux build of its own; the distributions' pull in some 40 sound and X11 libraries),
  SoX (no release since 14.4.2 of 2015; FFmpeg's filters and pedalboard do its work), MuseScore (an AppImage with
  update checks and online services, unpacked only by running it), PyMuPDF (2.x brings onnxruntime; svglib,
  reportlab and pypdfium2 make the PDF and PNG). pydub's `audioop` (gone in Python 3.13) is `audioop-lts`, unpacked
  inside pydub's package (`python/pydub/_audioop_lts`, a `replace` step in `utils.py`): on `PYTHONPATH` its name
  would be the standard library's, and pydub's own fallback `pyaudioop` is Python 2 code that fails at a fade.
- **Size.** x86_64: an archive of 245 MiB, 953 MiB unpacked (Python packages 639 MiB, of them llvmlite 171 MiB for
  librosa's numba; FFmpeg 198 MiB; LilyPond 134 MiB). aarch64: 195 MiB, 786 MiB unpacked (no LilyPond).

## Blood

Blood (github.com/anomalyco/blood, by Anomaly, the makers of OpenCode; MIT) is pre-alpha and releases almost daily, so
the user exempted it from the 14-day rule (2026-12-28): `AGE_EXEMPT` in `scripts/toolchain.py` (the only name there)
lets its newest release be pinned the day it appears. Its release archive holds `blood`, `blood-dev`, the standard
library's store (`std-store/`) and the agent skill (`share/skill/`); the toolchain adds four small scripts:

- `bin/blood`: `blood` as it is, except that `blood update` and `blood toolchain install|use|default` are refused
  (they would fetch another release into `~/.blood`); `BLOOD_TOOLCHAIN=local` and `BLOOD_TOOLCHAIN_AUTO=0` keep a
  project's pinned compiler version from being fetched. Blood itself never checks for updates and sends no usage data.
- `libexec/clang` (`BLOOD_CC`) and `libexec/wasm-ld` (`BLOOD_WASM_LD`): Blood needs Clang 16+ and wasm-ld, which
  sandbox-ai's images (Debian bookworm: Clang 14) lack. They are zig's (LLVM 22, the toolchain `zig`, which `blood`
  requires): the script turns Blood's LLVM spellings into zig cc's (`--target=ARCH-unknown-linux-gnu`, wasm32,
  wasm32-wasip1, `-march=x86-64-v3`, `-march=armv8.2-a+dotprod+lse`, the `--` before the input) and drops the linker
  flags zig's LLD refuses (`--push-state`, `--pop-state`, `-z [no]pack-relative-relocs`).
  An `ld.lld` of the system changes what Blood asks for - under Bubblewrap the sandbox's `/usr` is the machine's,
  and Ubuntu's runners have one (CI run 52289818421, blood red under Bubblewrap, green under Podman): Blood then adds
  `-fuse-ld=lld`, `--no-dependent-libraries`, `--icf=safe` and, for `--lto thin`, `--thinlto-*`/`-mllvm` (as `-Wl,`
  or `-Xlinker`); the script drops them, zig links with its own LLD. And Blood would link x86_64 programs with that
  `ld.lld` itself, by the linker line of a `clang -###` dry run - zig cc's is a musl one (`/lib/ld-musl-x86_64.so.1`),
  so those programs could not be started (ENOENT): `BLOOD_DIRECT_LD=0` keeps every link on the script. The smoke
  test puts such an `ld.lld` on `PATH` (one that fails when it is run) and builds and tests with it.
- `bin/blood-skill`: prints Blood's own skill for agents (`SKILL.md`: what to write beside what not to), `traps`,
  `language`, `errors`, `examples`; `BLOOD_SKILL` names the file. The description tells agents to read it first.

`scripts/toolchain_watch.py` reports a newer release of every recipe with a `"watch"` (blood: the GitHub releases;
zig: PyPI) once it is old enough - for blood at once - and `--write blood` pins it from the release's `SHA256SUMS.txt`
(version, both hashes, the day); then build and smoke-test it as every recipe.

**Daily in CI** (`.github/workflows/toolchain-watch.yml`, the user 2026-12-28): a `schedule` trigger (05:17 UTC) and
`workflow_dispatch`, permissions `contents: read` and `issues: write` only, the `GITHUB_TOKEN`, `actions/checkout`
pinned by commit and `gh`. It runs `scripts/toolchain_watch.py --issue OWNER/REPO`, which keeps ONE issue ("Newer
toolchain releases", found by a marker in its body) in step: opened or updated while a recipe is behind (a table:
pinned, newest, released, the rule, and how to pin it - `--write NAME` or by hand), left alone when its text would not
change, closed when every watched recipe is current, and not closed while a source could not be read (a warning in the
run). It writes nothing to the repository: no `--write`, no branch, commit or pull request. Locally, without `gh`:

```bash
python3 scripts/toolchain_watch.py                                   # the table
python3 scripts/toolchain_watch.py --issue c0decave/sandbox-ai-mcp --dry-run   # the issue it would write
```

## Ruby and PHP

Upstream publishes sources only, for both; these toolchains take the prebuilt, relocatable build whose origin can be
checked best, and say what that check is.

- **`ruby`** (`toolchains/ruby/toolchain.json`): Ruby 4.0.10 (Ruby's release of 2026-11-18, seven Regexp/String
  vulnerabilities fixed; 4.1.0 of 2026-12-25 is younger than 14 days) as github.com/jdx/ruby builds it - a fork of
  Homebrew's portable Ruby, manylinux2014 (glibc 2.17), OpenSSL 3.5.5, libyaml, zlib and libffi built in,
  relocatable (`rbconfig` finds its folder from its own place). The immutable revision release `4.0.10-2` (2026-11-27)
  is pinned by GitHub's SHA-256 of each asset; its SLSA provenance (`ruby-4.0.10.intoto.jsonl`, the
  slsa-github-generator v2.1.0, source github.com/jdx/ruby at `94d6187`) passes `slsa-verifier verify-artifact
  --source-uri github.com/jdx/ruby` and names exactly these hashes. The same publisher as the Ruby of the toolchain
  security. The YJIT build (YJIT stays off unless `--yjit`). Left out: `ri` data, docs, man pages, the static
  libraries with their headers and `.pc` files (about 270 MB). Gems go to `GEM_HOME` (a `cache`:
  `~/.local/share/gem/ruby/4.0.0`), never into the tree; RubyGems' update suggestion is off (`etc/gemrc`, RubyGems'
  own system-wide file), `gem update --system` is refused (`rubygems/defaults/operating_system.rb`, what packagers
  set), Bundler's version check is off (`BUNDLE_DISABLE_VERSION_CHECK`). Hosts: `rubygems.org`,
  `index.rubygems.org`; `allow: github` (Gemfile git sources). **Native extensions** compile with the image's GCC and
  `make` (rbconfig `CC=cc`): the image variant `gcc` - as `qt` uses the image's GCC -, so the smoke test gets `gcc`,
  `libc6-dev` and `make` (`smoke_apt`) and builds and loads a C extension; the toolchains `cc`/`zig` bring no `make`.
  Many common gems ship precompiled for both architectures (nokogiri, ffi, sqlite3, google-protobuf).
- **`php`** (`toolchains/php/toolchain.json`): PHP 8.5.13 (2026-11-19) as one static binary of StaticPHP
  (static-php-cli), its combination "common" (musl, zig 0.17.1), from `dl.static-php.dev/v3/php-bin/common/`. Origin:
  StaticPHP's public workflow (github.com/static-php/hosted, "[v3] Build Self-Hosted PHP Binary (Unix)") builds it on
  GitHub's own runners (run 44999641498 of 2026-11-22: jobs "common 8.5.13 linux-x86_64/linux-aarch64") and uploads
  it to StaticPHP's server with its SHA-256 (`version_85.json`, `.sha256` beside each file); there is no signature and
  no provenance, so the pin is that SHA-256, which the build job's log prints (readable when signed in to GitHub).
  The files are immutable by StaticPHP's rule (a rebuild is a new name, `-N`). Why "common": it is the one with
  `pdo_sqlite`; "bulk" has `intl` but no `pdo_sqlite` (and swoole, imagick, opentelemetry, UPX), the older mirror
  `static-php-cli/` stops at 8.5.8 without checksums. So **intl is not in it** (Symfony's polyfills cover
  `Normalizer`, graphemes and IDN; tested with symfony/string), nor sodium, readline or a coverage driver, and no
  extension loads at run time. 8.5.14 and 8.6.1 (2026-12-17, security fixes) are younger than 14 days; StaticPHP
  builds no 8.6 yet. FrankenPHP's static binaries have both extensions and signed provenance but are a web server:
  `frankenphp php-cli` takes no `-v`/`-d` and its `PHP_BINARY` is `frankenphp`, which breaks Composer's scripts and
  PHPUnit's child processes. **Composer** 2.11.4 (2026-12-09): `composer.phar` of getcomposer.org (equal to the
  GitHub release asset), pinned by the SHA-256 of its `composer.phar.sha256sum`; its OpenPGP signature
  (`composer.phar.asc`, the Packagist Conductors' key `161D FBE3 4288 9F01 DDAC 4E61 CBB3 D576 F2A0 946F`) was checked
  with `gpgv` when it was pinned. `bin/composer` refuses `self-update` (the tree is read-only; it would ask
  getcomposer.org). Hosts: `repo.packagist.org`, `packagist.org` (`composer audit`); `allow: github` (package
  archives). Licences: `licenses/php`, `licenses/composer` and StaticPHP's dump of the licences of every library
  linked in (`licenses/static-php/`, pinned by SHA-256: StaticPHP rewrites that folder with each publish, so a changed
  text stops the build until it is pinned again).
- **Tested** on aarch64 (the user's Mac, Podman): both smoke tests through sandbox-ai's own store and mounts, then a
  sandbox (`--toolchain ruby --toolchain php`, image variant `gcc`): `gem install bcrypt` compiled with GCC, a
  Bundler project (bcrypt, nokogiri, minitest) `bundle exec rake test`, a Composer project (symfony/string, PDO
  SQLite) with PHPUnit 12 `vendor/bin/phpunit`. Both are for x86_64 and aarch64.

## Voice

`scripts/voice_recipe.py --write` writes `toolchains/voice/toolchain.json`: the wheels of `WHEELS` resolved for
CPython 3.14 on manylinux 2.28 by PyPI's JSON API, the models by Hugging Face's `paths-info` (LFS SHA-256, the commit
date as "released"), sherpa-onnx's programs and Silero VAD by GitHub's asset digests, FFmpeg as in `music`; the
scripts of `toolchains/voice/files/` are its `write` steps (a Python f-string's `{name}` is written `{name!s}` there:
`{word}` is a recipe variable). The agent reads `voice-help` (the toolchain's `README.md`).

- Two toolchains, not one (the user: "am besten eine toolchain mit allen relevanten speech engines"): sandbox-ai
  takes at most 64 sources an entry (`toolchain.py check` holds every recipe to it) - voice has 56, Chatterbox needs
  64 wheels of its own - and Chatterbox's pins differ (transformers 5.2: huggingface-hub 1.x). `voice-torch` keeps
  its wheels in `site/`, `voice-torch-tts` runs them in a process of its own, `say -e chatterbox` starts it at
  `/opt/toolchains/voice-torch`. torch and torchaudio are the CPU builds of download.pytorch.org (PyPI's are CUDA
  builds). Wheels Chatterbox never imports (typer, pydantic, networkx, pykakasi ...; measured from a run's
  `sys.modules`) are left out: `TORCH_DROPPED`. Sizes (aarch64): voice 441 MiB packed, 913 MB unpacked; voice-torch
  190 MiB, 1.01 GB; Chatterbox's weights ~3 GB a model on first use.
- sherpa-onnx 2.x has no espeak-ng, so Piper voices run on `piper-tts` (GPL-3.0, espeak-ng inside). sherpa-onnx's
  own Thorsten conversions are fine-tuned from lessac (unclear licence): the voice here is rhasspy's CC0 retrain.
- faster-whisper 1.2.1 breaks on PyAV 19 (`metadata_errors`): `av` stays at 18.1.1.
- whisper.cpp publishes no Linux binaries: pywhispercpp's wheels carry it (1.5.1: whisper.cpp 1.8.5).
- srt (Vosk's import) has no wheel: `srt.py` is taken from its sdist, unchanged.
- Left out for their licences: Coqui XTTS (CPML), F5-TTS (CC-BY-NC), Fish Speech and Spark-TTS (CC-BY-NC-SA), MMS-TTS
  (CC-BY-NC); for size or a GPU: Orpheus, Dia, Sesame CSM, Zonos, Bark, CosyVoice; Parler-TTS and StyleTTS2 pin old
  libraries.
- Models on demand (`voice-models fetch`) land in `~/.cache/voice-models` (`caches`); curated ones are pinned by
  SHA-256 in `voice_models.py`. `--model PATH`, `VOICE_MODELS_DIR` and the Hugging Face cache serve the user's own
  models; `--offline` (or `HF_HUB_OFFLINE=1`) never fetches.

## Versions

Each version of a toolchain is a recipe of its own: `toolchains/NAME/toolchain.json` is the newest (its ID is NAME),
`toolchains/NAME/LINE/toolchain.json` an older one (ID `NAME@LINE`: `jdk@17`, `python@3.12`). LINE is the start of
its version up to a `.`, `+`, `-` or `_` - what `sandbox-ai --toolchain NAME@LINE` and `sandbox-ai toolchain add
NAME@LINE` pick it by (the newest version of the catalog that starts so) -, so a line picks its own recipe's version
and no other of the name; a name without `@` is its newest. `scripts/toolchain.py check` holds the recipes to that
(and to: the newest is the name's own recipe, no version twice). Every version is mounted at `/opt/toolchains/NAME`:
one version of a name per sandbox. A toolchain another requires is its newest (`rust@1.98` requires `cc`). An older
version is offered while upstream supports it (JDK, Node.js, Python, .NET: their LTS and maintained lines; Go: the
two newest minors); Rust supports only its newest, its two minors before it are offered for checking a crate's
oldest supported Rust. .NET 8 and 9 reached their end of support on 2026-11-10 and are not offered.

## Toolchains built on the user's machine (local recipes)

The Android SDK is published under the Android Software Development Kit License Agreement
(https://developer.android.com/studio/terms). Its section 3.4: "you may not copy (except for backup purposes),
modify, adapt, redistribute ... the SDK or any part of the SDK". So this repository builds, fetches and publishes
**nothing** of it - no archive, no release asset, no CI job that downloads it. `toolchains/android-sdk/` holds recipes
with `"local": true`:

- `scripts/toolchain.py check` holds one to what sandbox-ai runs: `fetch` (https, with `size`, `sha256`, the
  publisher's `sha1` where there is one, and `released`: 14 days), `unpack` (zip: `to`, `strip`), `write`, `link`,
  `chmod` - nothing else; `vars` are plain texts; `terms` names the license (`android-sdk-license`); `unpacked` says
  how large the tree gets. `build` refuses it; `ids --built` (the CI matrix) leaves it out.
- `scripts/make_toolchains.py` puts its entry into `toolchains.json` under `"recipes"`, beside `"toolchains"`: the
  manifest, `"recipe": {"terms", "vars", "steps"}` and `"sha256"` - the SHA-256 of the recipe (name, version,
  architecture, recipe as canonical JSON), which names its tree in sandbox-ai's store as an archive's hash does. A
  sandbox-ai from before recipes reads `"toolchains"` alone. `--recipes` writes them anew after a recipe changed.
- sandbox-ai (`sandbox/toolchain_recipes.py`): `sandbox-ai toolchain add android-sdk` checks the catalog's signature,
  says the license and asks (`--accept-android-sdk-license` for a script; never asked in the modes high and
  paranoid), fetches each file from dl.google.com, holds it to the recipe's size and hashes before it is unpacked,
  unpacks the zips without trusting them and keeps the tree read-only. Then it is a toolchain like every other
  (`--toolchain android-sdk`, `toolchain attach`).

`scripts/android_sdk_recipes.py --sandbox-ai DIR` writes the three recipes from sandbox-ai's own pins
(`sandbox/recipes/android-dev/sdk.lock`, the `package.xml` files, the acceptance file): one list of pins for the image
variant android-dev, the service image android-emulator and this toolchain; `--check` (a test, with
`SANDBOX_AI_CHECKOUT`) holds the recipes to it. What a line is: one API level (its platform and build-tools) with
platform-tools, the command-line tools, the NDK and CMake; no emulator and no system image (sandbox-ai's service
`android-emulator`). The tree is read-only in the sandbox, so the recipe writes the license's acceptance
(`licenses/android-sdk-license`) and each `package.xml` itself and sets `GRADLE_OPTS` so that the Android Gradle plugin
does not try to install what a project names beyond the line.

What the signature says of a recipe: it is this repository's (`make_toolchains.py --check`), and every download is
pinned by its size and SHA-256 (of a download somebody made and compared with Google's SHA-1). No smoke report
stands behind it. Before signing a changed recipe, run sandbox-ai's live check on a machine of yours:
`sandbox-ai live_check --only toolchain-live` adds android-sdk and assembles an app with it.

## A recipe

`scripts/toolchain.py` (its docstring has every key) runs the `build` steps: `fetch` (a download, used only with
its pinned `sha256`/`sha512`, with the hash a verified checksum file `listed` for it, or after a `gpg` step
verified it against pinned keys), `unpack` (tar, zip or - through `bsdtar` - 7z, without trusting it), `copy` (a
fetched, verified file: a license text), `write`, `link`, `move`, `remove`, `chmod`, `replace` (the lines of a text
file that begin so). They are data, never a shell. Every `fetch` of a release says when it was `released`: one younger than 14
days is refused. The manifest keys (`commands`, `env`, `caches`, `hosts`, `allow`, `needs`, `requires`) are what
sandbox-ai reads; `needs` is a claim the build checks against every ELF file of the tree (its `NEEDED` libraries
must be in the tree, glibc's own or named; its `GLIBC_x.y` versions not above the floor), files matching `optional`
(a JDK's desktop libraries, test data) aside. `needs.glibc` and `needs.libraries` may each be a map by
architecture (`{"x86_64": "2.17", "aarch64": "2.28"}`): upstream often builds aarch64 on a newer system. A step with
`"arches": [ARCH, ...]` runs for these architectures only (`music`: LilyPond on x86_64, a stub on aarch64). `smoke` compiles and runs a hello world;
`smoke_apt` names Debian packages its sandbox gets beyond the agent images' base (a compiler that is the image's,
not the toolchain's: Qt's GCC).

```bash
python3 scripts/toolchain.py check                        # every recipe: keys, pins, release dates (no download)
python3 scripts/toolchain.py ids                          # every recipe's ID: go, go@1.26, jdk, jdk@17 ...
python3 scripts/toolchain.py ids --built                  # those built here (the CI matrix): not android-sdk
python3 scripts/toolchain.py build go --arch x86_64 --out out
python3 scripts/toolchain.py build go@1.26 --arch x86_64 --out out     # out/toolchain-go@1.26-x86_64.*
python3 scripts/toolchain_smoke.py --sandbox-ai ../sandbox-ai --runner sandbox-ai-bwrap \
    --meta out/toolchain-go-x86_64.json --archive out/toolchain-go-x86_64.tar.xz --report smoke.json
```

## What the CI run produces

`.github/workflows/toolchains.yml`, per recipe (every version: its matrix lists every ID, a test holds it to
`scripts/toolchain.py ids`) and architecture (x86_64, aarch64 on its own runner): the build;
the smoke test under Podman (the image sandbox-ai's agent images are built on, with the `openssl` they add - .NET
loads libssl at run time - and the libraries of their GUI base that Qt names) and under Bubblewrap, both through sandbox-ai's own store, plan, session folder and
mounts (`SANDBOX_AI_REF`), without network, HOME a writable `/root` as in every sandbox (Java takes root's home
from passwd, not from `$HOME`: Gradle's `~/.gradle`); on `main` the archive
as the release `toolchain-NAME-ARCH-<first 12 hex digits of its SHA-256>` (its asset `toolchain-NAME-ARCH.tar.xz`,
for every version alike); the artifact `tc-ID-ARCH` (the entry, both reports `smoke-ID-ARCH-RUNNER.json`). The `catalog` job makes `toolchains.json` of the toolchains whose two reports passed for exactly
their archive (and whose required toolchains passed too); every other is named in a warning and left out. The
artifact `toolchains` holds it with the reports; the pre-release `ci-toolchains-RUN` has the same files.

**Downloads and rate limits.** A download is tried again when the server is busy or limiting (429, 408, 500, 502,
503, 504) or the connection drops: 6 attempts in all, after the server's `Retry-After` (seconds or a date) or a backoff
of 5, 10, 20, 40, 80 seconds, never more than 300, with a little random added so the jobs of the matrix do not come
back together. Any other answer (404, 403) is final, and the pinned size and hash are checked on whatever was
fetched, as ever. No token is sent: the 429 of CI run 49492720032 (jdk@17 and jdk@11 for x86_64) came from
repo1.maven.org (the Apache Maven tarball), not from GitHub, and a header sent to a host a recipe names would follow
the redirects.

## Signing

As `docs/SIGNING.md` for the MCP catalog, with the same key, after the run of `main`:

```bash
KEY=~/.config/sandbox-ai/mcp-signing-key
SANDBOX_AI=../sandbox-ai
RUN=$(gh run list -R c0decave/sandbox-ai-mcp --workflow toolchains.yml --branch main -L 1 --json databaseId -q '.[0].databaseId')
gh run watch "$RUN" -R c0decave/sandbox-ai-mcp --exit-status
CI=$(mktemp -d)
gh run download "$RUN" -R c0decave/sandbox-ai-mcp -n toolchains -D "$CI"
cp "$CI/toolchains.json" .
python3 scripts/make_toolchains.py --check --sandbox-ai "$SANDBOX_AI"    # every entry as sandbox-ai reads it
python3 scripts/sign_toolchains.py --key "$KEY" --reports "$CI"          # refuses without both reports per entry
                                                                         # (a recipe of "recipes" has none: above)
python3 scripts/sign_toolchains.py --verify --signers "$SANDBOX_AI/sandbox/mcp-signers"
git add toolchains.json toolchains.json.sig
git commit -m "Toolchains of CI run $RUN, signed"                        # starts no rebuild
```

After a local recipe alone changed (no CI run): `python3 scripts/make_toolchains.py --recipes`, then `--check`,
`sign_toolchains.py --key "$KEY" --reports "$CI"` with the reports of the last run (the archives' entries are
unchanged), and commit both files.

sandbox-ai reads `toolchains.json` and `toolchains.json.sig` from the top of branch `main`
(`https://raw.githubusercontent.com/c0decave/sandbox-ai-mcp/main/toolchains.json`). The first run needs a published
sandbox-ai that has `sandbox/toolchains.py` (or `SANDBOX_AI_REF` pointing at a tag that has it).
