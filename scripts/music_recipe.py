#!/usr/bin/env python3
"""Write the recipe of the toolchain music from upstream's own metadata: every download pinned by its hash.

    scripts/music_recipe.py [--write]

Without --write the recipe is printed; with it, it is toolchains/music/toolchain.json. `scripts/toolchain.py check`
then holds it to the 14-day rule. What is pinned, and by what:

- LilyPond (engraving; x86_64 only - upstream publishes no Linux build for aarch64): the release's Linux tarball of
  the LilyPond project's GitLab package registry, pinned by the SHA-256 its package API names.
- FFmpeg (conversion, effects, the encoders midi-render writes with): BtbN's FFmpeg-Builds, the build of a release
  branch (GPL, shared libraries) of a monthly release that is kept, pinned by the SHA-256 of its checksums.sha256.
- spessasynth_core (the SoundFont synthesizer of midi-render) and the two packages it imports, fflate and stb-vorbis:
  npm's tarballs, pinned by the SHA-512 the registry names (dist.integrity). Pure JavaScript; nothing of npm runs.
- GeneralUser GS (the General MIDI SoundFont) and its licence: the files of a commit of its author's repository,
  pinned by SHA-256 (checked against the commit's git blob ids when this was written; there is no other checksum).
- The Python libraries (WHEELS): the wheels for CPython 3.14 on manylinux 2.28 of each architecture, or the pure
  one, with the URL, SHA-256 and upload day PyPI's JSON API names, unpacked into python/. WHEELS is what
      uv pip compile req.in --python-version 3.14 --python-platform {x86_64,aarch64}-manylinux_2_28 \\
          --exclude-newer DAY --only-binary :all:
  resolves for the packages of REQUESTED (the same versions for both architectures).

The wrappers, the scripts and README.md are toolchains/music/files/, written into the tree by "write" steps.
Standard library only.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ROOT / "toolchains" / "music" / "files"
PYPI = "https://pypi.org/pypi"
NPM = "https://registry.npmjs.org"
LIMIT = 8 << 20
VERSION = "2026.12.1"  # the bundle's (year.month.revision); the tools' are in the description and the sources
PYTHON = "3.14"        # the wheels are for this CPython: the toolchain python's newest

REQUESTED = ("music21", "mido", "pretty_midi", "soundfile", "numpy", "scipy", "librosa", "pedalboard", "pydub",
             "verovio", "svglib", "pypdfium2")
WHEELS = (("certifi", "2026.11.20"), ("cffi", "2.1.1"), ("chardet", "7.7.0"), ("charset-normalizer", "3.5.3"),
          ("cloudpickle", "3.1.3"), ("contourpy", "1.4.0"), ("cssselect2", "0.10.1"), ("cycler", "0.12.1"),
          ("decorator", "5.3.2"), ("fonttools", "4.69.1"), ("idna", "3.22"), ("importlib-resources", "7.1.0"),
          ("joblib", "1.6.0"), ("jsonpickle", "4.1.4"), ("kiwisolver", "1.5.1"), ("lazy-loader", "0.6"),
          ("librosa", "1.0.1"), ("llvmlite", "0.50.0"), ("lxml", "6.2.1"), ("matplotlib", "3.11.2"),
          ("mido", "1.3.3"), ("more-itertools", "11.2.1"), ("msgpack", "1.2.4"), ("music21", "10.5.2"),
          ("narwhals", "2.31.0"), ("numba", "0.68.1"), ("numpy", "2.5.5"), ("packaging", "26.4"),
          ("pedalboard", "0.9.26"), ("pillow", "13.0.0"), ("platformdirs", "4.14.10"), ("pooch", "1.9.0"),
          ("pretty-midi", "0.2.11.post0"), ("pycparser", "3.12"), ("pydub", "0.25.1"), ("pyparsing", "3.3.3"),
          ("pypdfium2", "5.15.2"), ("python-dateutil", "4.0.0"), ("reportlab", "5.1.3"), ("requests", "2.34.2"),
          ("scikit-learn", "1.10.0"), ("scipy", "1.18.1"), ("six", "1.17.0"), ("soundfile", "0.14.0"),
          ("soxr", "1.2.0"), ("svglib", "2.5.0"), ("threadpoolctl", "3.8.0"), ("tinycss2", "1.5.1"),
          ("typing-extensions", "4.16.0"), ("tzdata", "2026.6"), ("urllib3", "2.8.0"), ("verovio", "6.4.1"),
          ("webcolors", "25.10.0"), ("webencodings", "0.6.1"))

LILYPOND = {"version": "2.26.0", "package": 58476196, "released": "2026-04-21"}
LILYPOND_API = "https://gitlab.com/api/v4/projects/lilypond%2Flilypond/packages"
LILYPOND_COMMANDS = ("lilypond", "musicxml2ly", "midi2ly", "abc2ly", "convert-ly", "etf2ly")
# LilyPond's etc/relocate/guile.reloc (read by lilypond at its start: $INSTALLER_PREFIX is its folder) with the
# compiled caches at their new place.
GUILE_RELOC = ("prependdir GUILE_LOAD_PATH=$INSTALLER_PREFIX/share/guile/3.0\n"
               "prependdir GUILE_LOAD_COMPILED_PATH=$INSTALLER_PREFIX/zz-ccache/guile\n"
               "prependdir GUILE_LOAD_COMPILED_PATH=$INSTALLER_PREFIX/zz-ccache/lilypond\n")
FFMPEG = {"release": "autobuild-2026-11-30-12-45", "build": "n9.1-7-gb19b76de55", "line": "9.1",
          "released": "2026-11-30"}
FFMPEG_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/download"
NODE_PACKAGES = (("spessasynth_core", "4.4.16"), ("fflate", "0.8.3"), ("stb-vorbis", "0.0.8"))
SOUNDFONT = {"commit": "684543d5e5efaef08d02be50dcda8d552478fa60", "version": "2.0.3", "released": "2026-02-23",
             "sf2": "9575028c7a1f589f5770fccc8cff2734566af40cd26ed836944e9a5152688cfe",   # git blob 298b552d2e9d
             "license": "7b32efefdf95ce38a043799f0659853ddc00fbaa14d8c50f0aca16b9b8b405be"}  # git blob f8fc9c58d757
SOUNDFONT_URL = "https://raw.githubusercontent.com/mrbumpy409/GeneralUser-GS"
ARCHES = ("x86_64", "aarch64")
# The test folders of the libraries (never imported by them; a twentieth of the tree), what a wheel installs elsewhere.
TESTS = ("python/**/tests", "python/*.data", "python/bin")


class Refused(ValueError):
    pass


def fetched(url: str, opener=None, limit: int = LIMIT) -> bytes:
    if not url.startswith("https://"):
        raise Refused(f"{url}: not https")
    opener = opener or (lambda u: urllib.request.urlopen(u, timeout=120))  # noqa: S310 - https only (checked)
    try:
        with opener(url) as source:
            data = source.read(limit + 1)
    except OSError as exc:
        raise Refused(f"{url}: {getattr(exc, 'reason', None) or exc}") from None
    if len(data) > limit:
        raise Refused(f"{url}: larger than {limit >> 20} MiB")
    return data


# --- the Python wheels: PyPI ------------------------------------------------------------------------------------


def tags(filename: str):
    """(python tags, abi, platform) of a wheel's file name."""
    parts = filename[:-len(".whl")].split("-")
    return parts[-3].split("."), parts[-2], parts[-1]


def fits(filename: str, arch: str | None) -> bool:
    """Whether the wheel FILENAME loads in CPython PYTHON (not free-threaded) on manylinux <= 2.28 of ARCH; ARCH None:
    a pure wheel (any platform)."""
    pythons, abi, platform = tags(filename)
    minor = int(PYTHON.split(".")[1])
    if abi == "none":
        python_ok = any(tag in ("py3", f"cp3{minor}") or re.fullmatch(r"py3[0-9]*", tag) for tag in pythons)
    elif abi == "abi3":
        python_ok = any(re.fullmatch(r"cp3([0-9]+)", tag) and int(tag[3:]) <= minor for tag in pythons)
    else:
        python_ok = abi == f"cp3{minor}" and f"cp3{minor}" in pythons
    if not python_ok:
        return False
    if arch is None:
        return platform == "any"
    floors = re.findall(r"manylinux_([0-9]+)_([0-9]+)_" + arch, platform) + \
        (re.findall(r"manylinux(2014)_" + arch, platform) and [("2", "17")])
    return any((int(major), int(minor_)) <= (2, 28) for major, minor_ in floors)


def wheel(package: str, version: str, opener=None) -> dict:
    """{"name", "version", "files": {arch or None: {url, sha256, released}}, "license"} of PACKAGE VERSION: a wheel
    of each architecture where PyPI has them (a platform wheel is taken before a pure one: soundfile's pure wheel has
    no libsndfile), else the pure wheel."""
    document = json.loads(fetched(f"{PYPI}/{package}/{version}/json", opener))
    items = [item for item in document.get("urls", []) if item.get("packagetype") == "bdist_wheel"
             and not item.get("yanked")]
    for item in items:
        if not item["url"].startswith("https://files.pythonhosted.org/packages/") or \
                not re.fullmatch(r"[0-9a-f]{64}", item.get("digests", {}).get("sha256", "")):
            raise Refused(f"{package} {version}: PyPI names {item['url']} without a SHA-256, or outside its file host")
    files = {}
    for arch in ARCHES:
        found = [item for item in items if fits(item["filename"], arch)]
        if found:
            files[arch] = max(found, key=lambda item: item["filename"])
    if files and set(files) != set(ARCHES):
        raise Refused(f"{package} {version}: PyPI has a wheel for {', '.join(files)} only")
    if not files:
        found = [item for item in items if fits(item["filename"], None)]
        if len(found) != 1:
            raise Refused(f"{package} {version}: PyPI has {len(found)} pure wheels and none for manylinux")
        files[None] = found[0]
    info = document.get("info") or {}
    licence = info.get("license_expression") or next(
        (c.split(" :: ")[-1] for c in info.get("classifiers") or [] if c.startswith("License :: OSI Approved ::")),
        None) or (info.get("license") or "").splitlines()[0][:60] or "see its dist-info"
    return {"name": package, "version": version, "license": licence,
            "files": {arch: {"url": item["url"], "sha256": item["digests"]["sha256"],
                             "released": item["upload_time"][:10]} for arch, item in files.items()}}


def wheel_steps(found: dict, to: str = "python") -> list[dict]:
    name = re.sub(r"[^a-z0-9]+", "_", found["name"].lower())
    files = found["files"]
    if None in files:
        pin = files[None]
        fetch = {"fetch": f"{name}.whl", "url": pin["url"], "sha256": pin["sha256"], "released": pin["released"]}
    else:
        fetch = {"fetch": f"{name}.whl", "url": {arch: files[arch]["url"] for arch in ARCHES},
                 "sha256": {arch: files[arch]["sha256"] for arch in ARCHES},
                 "released": max(files[arch]["released"] for arch in ARCHES)}
    return [fetch, {"unpack": f"{name}.whl", "to": to}]


# --- the others ---------------------------------------------------------------------------------------------------


def lilypond_steps(opener=None) -> list[dict]:
    version = LILYPOND["version"]
    files = json.loads(fetched(f"{LILYPOND_API}/{LILYPOND['package']}/package_files", opener))
    wanted = f"lilypond-{version}-linux-x86_64.tar.gz"
    found = [item for item in files if item.get("file_name") == wanted]
    if len(found) != 1 or not re.fullmatch(r"[0-9a-f]{64}", found[0].get("file_sha256") or ""):
        raise Refused(f"LilyPond {version}: the package registry names no SHA-256 of {wanted}")
    url = f"{LILYPOND_API}/generic/lilypond/{version}/{wanted}"
    x86 = ["x86_64"]
    steps = [{"fetch": "lilypond.tar.gz", "url": url, "sha256": found[0]["file_sha256"],
              "released": LILYPOND["released"], "arches": x86},
             {"unpack": "lilypond.tar.gz", "to": "lilypond", "strip": 1, "arches": x86},
             # Guile takes a compiled .go only when it is not older than its .scm. sandbox-ai unpacks the archive in
             # its order (by path) without the files' times, so lib/ (the .go) came before share/ (the .scm), and Guile
             # compiled everything anew on each run and failed. The caches go where they are unpacked after the sources.
             {"move": "lilypond/lib/guile/3.0/ccache", "to": "lilypond/zz-ccache/guile", "arches": x86},
             {"move": f"lilypond/lib/lilypond/{version}/ccache", "to": "lilypond/zz-ccache/lilypond", "arches": x86},
             {"write": "lilypond/etc/relocate/guile.reloc", "text": GUILE_RELOC, "mode": "644", "arches": x86}]
    steps += [{"link": f"bin/{command}", "to": f"../lilypond/bin/{command}", "arches": x86}
              for command in LILYPOND_COMMANDS]
    steps += [{"write": "libexec/lilypond-not-on-aarch64", "text": text("lilypond-not-on-aarch64.sh"), "mode": "755",
               "arches": ["aarch64"]}]
    steps += [{"link": f"bin/{command}", "to": "../libexec/lilypond-not-on-aarch64", "arches": ["aarch64"]}
              for command in LILYPOND_COMMANDS]
    return steps


def ffmpeg_steps(opener=None) -> list[dict]:
    release, build, line = FFMPEG["release"], FFMPEG["build"], FFMPEG["line"]
    listing = fetched(f"{FFMPEG_URL}/{release}/checksums.sha256", opener).decode("ascii", "replace")
    names = {arch: f"ffmpeg-{build}-{target}-gpl-shared-{line}.tar.xz"
             for arch, target in (("x86_64", "linux64"), ("aarch64", "linuxarm64"))}
    hashes = {}
    for arch, name in names.items():
        found = [row.split()[0] for row in listing.splitlines() if row.split()[-1:] == [name]]
        if len(found) != 1 or not re.fullmatch(r"[0-9a-f]{64}", found[0]):
            raise Refused(f"{release}: checksums.sha256 lists no SHA-256 of {name}")
        hashes[arch] = found[0]
    return [{"fetch": "ffmpeg.tar.xz", "url": {arch: f"{FFMPEG_URL}/{release}/{name}" for arch, name in names.items()},
             "sha256": hashes, "released": FFMPEG["released"]},
            {"unpack": "ffmpeg.tar.xz", "to": "ffmpeg", "strip": 1,
             "only": ["bin/ffmpeg", "bin/ffprobe", "lib", "LICENSE.txt"]},
            {"remove": ["ffmpeg/lib/pkgconfig"]},
            {"chmod": "ffmpeg/bin/ffmpeg", "mode": "755"}, {"chmod": "ffmpeg/bin/ffprobe", "mode": "755"},
            {"link": "bin/ffmpeg", "to": "../ffmpeg/bin/ffmpeg"},
            {"link": "bin/ffprobe", "to": "../ffmpeg/bin/ffprobe"}]


def npm_steps(opener=None) -> list[dict]:
    steps = []
    for package, version in NODE_PACKAGES:
        document = json.loads(fetched(f"{NPM}/{package}", opener, 32 << 20))
        dist = document["versions"][version]["dist"]
        integrity = dist.get("integrity", "")
        if not integrity.startswith("sha512-"):
            raise Refused(f"{package} {version}: npm names no SHA-512")
        sha512 = base64.b64decode(integrity[len("sha512-"):]).hex()
        released = document["time"][version][:10]
        tarball = f"{NPM}/{package}/-/{package}-{version}.tgz"
        if dist.get("tarball") != tarball:
            raise Refused(f"{package} {version}: npm names {dist.get('tarball')}, not {tarball}")
        steps += [{"fetch": f"{package}.tgz", "url": tarball, "sha512": sha512, "released": released},
                  {"unpack": f"{package}.tgz", "to": f"lib/midi-render/node_modules/{package}", "strip": 1}]
    return steps


def soundfont_steps() -> list[dict]:
    base = f"{SOUNDFONT_URL}/{SOUNDFONT['commit']}"
    return [{"fetch": "GeneralUser-GS.sf2", "url": f"{base}/GeneralUser-GS.sf2", "sha256": SOUNDFONT["sf2"],
             "released": SOUNDFONT["released"]},
            {"copy": "GeneralUser-GS.sf2", "to": "share/soundfonts/GeneralUser-GS.sf2", "mode": "644"},
            {"link": "share/soundfonts/default.sf2", "to": "GeneralUser-GS.sf2"},
            {"fetch": "GeneralUser-GS-LICENSE.txt", "url": f"{base}/documentation/LICENSE.txt",
             "sha256": SOUNDFONT["license"]},
            {"copy": "GeneralUser-GS-LICENSE.txt", "to": "licenses/GeneralUser-GS/LICENSE.txt", "mode": "644"}]


def text(name: str) -> str:
    return (FILES / name).read_text(encoding="utf-8")


def wrapper_steps() -> list[dict]:
    return [{"write": "libexec/engrave.py", "text": text("engrave.py"), "mode": "644"},
            {"write": "libexec/audio-analyze.py", "text": text("audio-analyze.py"), "mode": "644"},
            {"write": "lib/midi-render/midi-render.mjs", "text": text("midi-render.mjs"), "mode": "644"},
            {"write": "README.md", "text": text("README.md"), "mode": "644"},
            {"write": "bin/engrave", "text": text("engrave.sh"), "mode": "755"},
            {"write": "bin/audio-analyze", "text": text("audio-analyze.sh"), "mode": "755"},
            {"write": "bin/midi-render", "text": text("midi-render.sh"), "mode": "755"},
            {"write": "bin/music-help", "text": text("music-help.sh"), "mode": "755"},
            # Python 3.13 removed audioop; pydub's own fallback (pyaudioop) is Python 2 code that fails at a fade or a
            # gain (a float as a count). pydub takes audioop-lts (CPython's audioop) from inside its own package: the
            # name audioop on PYTHONPATH would be one of the standard library's, which the build refuses.
            {"write": f"{PYDUB_AUDIOOP}/__init__.py",
             "text": "# toolchain music: audioop-lts for pydub (Python 3.13 removed audioop)\n", "mode": "644"},
            {"replace": "python/pydub/utils.py", "line": "    import pyaudioop as audioop",
             "with": "    from ._audioop_lts import audioop  # toolchain music: audioop-lts, Python 3.13+ has no audioop"}]


def notice(wheels: list[dict]) -> str:
    rows = [f"  {item['name']} {item['version']}".ljust(40) + item["license"] for item in wheels]
    return "\n".join([
        "The toolchain music, as sandbox-ai-mcp builds it: each component below is the upstream release unchanged",
        "(the one edit is named), pinned by its hash in the entry's \"sources\". Licence texts: licenses/, each",
        "component's own tree (lilypond/licenses, ffmpeg/LICENSE.txt, python/*.dist-info, lib/midi-render/node_modules/*).",
        "",
        f"LilyPond {LILYPOND['version']} (x86_64)        GPL-3.0-or-later; its libraries (Guile, Ghostscript, Pango, Cairo,",
        "                                  FreeType, Fontconfig, GLib, Python ...) in lilypond/licenses",
        "                                  source: https://gitlab.com/lilypond/lilypond/-/releases",
        f"FFmpeg {FFMPEG['build']} ({FFMPEG['release']} of github.com/BtbN/FFmpeg-Builds, GPL variant):",
        "                                  GPL-3.0-or-later (with x264, x265, Rubber Band, LAME, Opus, Vorbis ...)",
        "                                  source: https://github.com/BtbN/FFmpeg-Builds and https://ffmpeg.org",
        *(f"{package} {version}".ljust(34) + licence for (package, version), licence in
          zip(NODE_PACKAGES, ("Apache-2.0", "MIT", "Apache-2.0 (stb_vorbis: MIT OR public domain)"))),
        f"GeneralUser GS {SOUNDFONT['version']} by S. Christian Collins   its own licence (licenses/GeneralUser-GS):",
        "                                  use, modification and redistribution allowed; the author cannot vouch for",
        "                                  the origin of every sample (see the licence)",
        "",
        "The Python libraries (python/), wheels of PyPI:",
        *rows,
        f"  {AUDIOOP[0]} {AUDIOOP[1]}".ljust(40) + "PSF-2.0 (in python/pydub/_audioop_lts: pydub's audioop)",
        "  (pydub: one edit, utils.py imports audioop-lts from there where Python has no audioop)",
        "",
    ])


def smoke() -> list[dict]:
    score = ("from music21 import stream, note, chord, meter, key, tempo, metadata\n"
             "s = stream.Score()\n"
             "s.insert(0, metadata.Metadata(title='Smoke Etude', composer='toolchain music'))\n"
             "p = stream.Part()\n"
             "p.append([meter.TimeSignature('4/4'), key.Key('G'), tempo.MetronomeMark(number=120)])\n"
             "for name in 'G4 B4 D5 G5 F#5 D5 A4 C5'.split():\n"
             "    p.append(note.Note(name, quarterLength=1))\n"
             "p.append(chord.Chord(['G3', 'B3', 'D4', 'G4'], quarterLength=4))\n"
             "s.append(p)\n"
             "s.write('musicxml', fp='etude.musicxml')\n"
             "s.write('midi', fp='etude.mid')\n"
             "import mido, pretty_midi\n"
             "m = pretty_midi.PrettyMIDI('etude.mid')\n"
             "print('notes', sum(len(i.notes) for i in m.instruments), 'mido tracks', len(mido.MidiFile('etude.mid').tracks))\n")
    effects = ("import numpy as np, soundfile as sf\n"
               "from pedalboard import Pedalboard, Compressor, Reverb, Gain, Limiter\n"
               "from pedalboard.io import AudioFile\n"
               "with AudioFile('etude.wav') as f:\n"
               "    audio, rate = f.read(f.frames), f.samplerate\n"
               "out = Pedalboard([Compressor(threshold_db=-20, ratio=4), Reverb(room_size=0.5), Gain(6), Limiter()])(audio, rate)\n"
               "out = out / np.max(np.abs(out)) * 0.89\n"
               "sf.write('etude-fx.flac', out.T, rate)\n"
               "from pydub import AudioSegment\n"
               "seg = AudioSegment.from_file('etude-fx.flac').fade_in(200).fade_out(500).apply_gain(-1)\n"
               "seg.export('etude-fx.mp3', format='mp3')\n"
               "print('effects peak', round(float(np.max(np.abs(sf.read('etude-fx.flac')[0]))), 2), 'pydub ms', len(seg))\n")
    return [
        {"run": "ffmpeg -hide_banner -version | head -n 1; ffprobe -hide_banner -version | head -n 1",
         "expect": f"ffmpeg version {FFMPEG['build']}"},
        {"run": f"if [ \"$(uname -m)\" = x86_64 ]; then lilypond --version | head -n 1; else lilypond --version 2>&1 | "
                f"grep -q 'x86_64 only' && echo 'GNU LilyPond {LILYPOND['version']}: x86_64 only, said so'; fi",
         "expect": f"GNU LilyPond {LILYPOND['version']}"},
        {"run": "music-help | head -n 1", "expect": "# The toolchain music"},
        {"files": {"score.py": score},
         "run": "python3 score.py && engrave etude.musicxml --png && ls -l etude.pdf etude-1.png && "
                "head -c 5 etude.pdf && echo",
         "expect": "%PDF-"},
        {"files": {"song.ly": "\\version \"2.24.0\"\n\\header { title = \"Smoke\" }\n"
                              "\\score { \\relative c' { c4 e g c | g e c2 } \\layout { } \\midi { } }\n"},
         "run": "if [ \"$(uname -m)\" = x86_64 ]; then engrave song.ly --png >out.txt 2>&1; status=$?; cat out.txt; "
                "if grep -q 'newer than compiled' out.txt; then echo 'STALE: Guile compiled anew'; exit 1; fi; "
                "[ $status = 0 ] && ls song.pdf song.png song.midi && "
                "musicxml2ly --version | head -n 1; else engrave song.ly 2>&1 | grep -q 'only on x86_64' && "
                "echo 'song.pdf: LilyPond is x86_64 only, said so'; fi",
         "expect": "song.pdf"},
        {"files": {"score.py": score},
         "run": "python3 score.py && midi-render etude.mid etude.wav && midi-render etude.mid etude.mp3 --rate 48000 && "
                "ffprobe -hide_banner -v error -show_entries stream=codec_name,sample_rate -of csv=p=0 etude.mp3 && "
                "audio-analyze etude.wav",
         "expect": "tempo:"},
        {"files": {"score.py": score, "effects.py": effects},
         "run": "python3 score.py && midi-render -q etude.mid etude.wav && python3 effects.py && "
                "ffmpeg -hide_banner -loglevel error -y -i etude-fx.mp3 -af loudnorm=I=-16:TP=-1.5 etude-master.ogg && "
                "audio-analyze --json etude-master.ogg",
         "expect": "\"tempo_bpm\""},
    ]


def recipe(opener=None) -> dict:
    wheels = [wheel(package, version, opener) for package, version in WHEELS]
    steps = [*lilypond_steps(opener), *ffmpeg_steps(opener), *npm_steps(opener), *soundfont_steps()]
    for found in wheels:
        steps += wheel_steps(found)
    steps += wheel_steps(wheel(*AUDIOOP, opener), PYDUB_AUDIOOP)
    steps += [{"remove": list(TESTS)}, *wrapper_steps(),
              {"write": "NOTICE.txt", "text": notice(wheels), "mode": "644"}]
    versions = dict(WHEELS)
    return {
        "name": "music",
        "version": VERSION,
        "title": "Music: score engraving, MIDI, SoundFont rendering, audio effects and analysis",
        "description": (
            f"Musical and audio work without a display: LilyPond {LILYPOND['version']} (engraving to PDF/PNG/MIDI, "
            "musicxml2ly, midi2ly, abc2ly, convert-ly; x86_64 only - upstream publishes no aarch64 Linux build), "
            f"engrave (MusicXML/MEI/ABC/Humdrum/MIDI to PDF and PNG with Verovio {versions['verovio']}, both "
            f"architectures), midi-render (MIDI to WAV/FLAC/MP3/OGG/Opus/M4A with the SoundFont synthesizer "
            f"spessasynth_core {NODE_PACKAGES[0][1]} and GeneralUser GS {SOUNDFONT['version']}), FFmpeg "
            f"{FFMPEG['line']} with ffprobe, audio-analyze (tempo, pitch, spectrum), and for the toolchain python "
            f"{PYTHON}: music21 {versions['music21']}, mido {versions['mido']}, pretty_midi "
            f"{versions['pretty-midi']}, numpy {versions['numpy']}, scipy {versions['scipy']}, librosa "
            f"{versions['librosa']} (numba {versions['numba']}), soundfile {versions['soundfile']} (libsndfile), "
            f"pedalboard {versions['pedalboard']}, pydub {versions['pydub']}, svglib, pypdfium2, matplotlib. "
            "music-help prints how to use them. Nothing is fetched at run time; no update check, no telemetry."),
        "license": ("GPL-3.0-or-later AND LGPL-3.0-only AND LGPL-3.0-or-later AND LGPL-2.1-or-later AND "
                    "BSD-3-Clause AND BSD-2-Clause AND MIT AND MIT-0 AND MIT-CMU AND 0BSD AND Apache-2.0 AND ISC AND "
                    "MPL-2.0 AND PSF-2.0 AND Zlib AND CC0-1.0 AND LicenseRef-GeneralUser-GS"),
        "homepage": "https://github.com/c0decave/sandbox-ai-mcp",
        "arches": list(ARCHES),
        "commands": {**{command: f"bin/{command}" for command in LILYPOND_COMMANDS},
                     "ffmpeg": "bin/ffmpeg", "ffprobe": "bin/ffprobe", "engrave": "bin/engrave",
                     "midi-render": "bin/midi-render", "audio-analyze": "bin/audio-analyze",
                     "music-help": "bin/music-help"},
        "env": {"PYTHONPATH": "{prefix}/python"},
        "caches": {},
        "hosts": [],
        "allow": [],
        "needs": {"glibc": NEEDS_GLIBC, "libraries": NEEDS_LIBRARIES},
        "requires": ["python", "node"],
        "optional": OPTIONAL,
        "build": steps,
        "smoke": smoke(),
        "notes": NOTES,
    }


# CPython's audioop (removed in 3.13) for pydub, inside pydub's package (wheel_steps' "to"): 0.2.2 is the newest
# release older than 14 days (0.3.1: 2026-12-15).
AUDIOOP = ("audioop-lts", "0.2.2")
PYDUB_AUDIOOP = "python/pydub/_audioop_lts"

# What the tree's ELF files need, measured by scripts/toolchain.py build on both architectures.
NEEDS_GLIBC = "2.28"
NEEDS_LIBRARIES = ["libstdc++.so.6", "libgcc_s.so.1", "libz.so.1", "libatomic.so.1"]
# numba's OpenMP and TBB threading layers (libgomp, libtbb of the system): numba takes its own workqueue layer without.
OPTIONAL = ["python/numba/np/ufunc/omppool*", "python/numba/np/ufunc/tbbpool*"]
NOTES = (
    "Why these: FluidSynth publishes Linux binaries for no architecture (Windows, macOS, Android, iOS only); the "
    "builds of distributions and conda-forge pull in JACK, PulseAudio, SDL, PortAudio and X11 (about 40 libraries) "
    "and come as .deb or zstd .conda archives - so midi-render uses spessasynth_core (Apache-2.0, pure "
    "JavaScript: SoundFont 2/3 and DLS, reverb, chorus, GM/GS/XG) on the toolchain node. SoX is left out: its last "
    "release (14.4.2, 2015) has no Linux build of its publisher; FFmpeg (loudnorm, rubberband, filters) and "
    "pedalboard do its work. MuseScore is left out: its AppImage is a SquashFS image the builder does not unpack "
    "without running it, it checks for updates and asks for cloud accounts, and Muse Sounds may not be passed on. "
    "PyMuPDF 2 is left out (it pulls in onnxruntime); svglib/reportlab make Verovio's SVG into PDF, pypdfium2 "
    "renders PNG. LilyPond is x86_64 only (its Linux build); on aarch64 its commands say so and engrave works on "
    "MusicXML. The wheels are for CPython 3.14 (the toolchain python): python@3.13 and older cannot load them. "
    "GeneralUser GS: no checksum is published; the SHA-256 is of the file at the pinned commit, whose git blob id "
    "was checked. FFmpeg: BtbN's build (the one ffmpeg.org links), pinned by its checksums.sha256; the monthly "
    "release of 2026-11-30 is kept by BtbN.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--write", action="store_true", help="write toolchains/music/toolchain.json")
    opts = parser.parse_args(argv)
    try:
        made = recipe()
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    if opts.write:
        path = ROOT / "toolchains" / "music" / "toolchain.json"
        path.write_text(json.dumps(made, indent=2) + "\n", encoding="utf-8")
        print(path)
    else:
        print(json.dumps(made, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
