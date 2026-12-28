#!/usr/bin/env python3
"""Write the recipes of the toolchains voice and voice-torch from upstream's own metadata: every download pinned by its
hash.

    scripts/voice_recipe.py [--write]

Without --write the recipes are printed; with it, they are toolchains/voice/toolchain.json and
toolchains/voice-torch/toolchain.json (Chatterbox: TORCH, TORCH_WHEELS, TORCH_DROPPED below). `scripts/toolchain.py check`
then holds it to the 14-day rule. What is pinned, and by what:

- The Python libraries (WHEELS): sherpa-onnx (its engine with the ONNX Runtime it is built with, and its command-line
  programs, the wheel sherpa-onnx-bin), Piper (piper-tts: espeak-ng inside), faster-whisper (CTranslate2, PyAV,
  tokenizers), onnxruntime, soundfile, numpy: the wheels for CPython 3.14 on manylinux 2.28 of each architecture, or
  the pure one, with the URL, SHA-256 and upload day PyPI's JSON API names, unpacked into python/. WHEELS is what
      uv pip compile req.in --python-version 3.14 --python-platform {x86_64,aarch64}-manylinux_2_28 \\
          --exclude-newer DAY --only-binary :all:
  resolves for the packages of REQUESTED (the same versions for both architectures), without hf-xet (below).
- The models of Hugging Face (Piper's voices of rhasspy/piper-voices, Whisper base of Systran/faster-whisper-base):
  each file at the commit that last changed it, pinned by the SHA-256 of its LFS pointer (the hub's API names it), or
  - a small file in git itself - by the SHA-256 of what was fetched when this was written, after its git blob id was
  held to the one the API names.
- Silero VAD as sherpa-onnx publishes it (the release asr-models): the SHA-256 GitHub shows for the asset.
- FFmpeg: BtbN's FFmpeg-Builds, pinned by its checksums.sha256 (the release the toolchain music takes).
- Licence texts: of a release tag, pinned by SHA-256.

The wrappers, the scripts and README.md are toolchains/voice/files/, written into the tree by "write" steps.
Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ROOT / "toolchains" / "voice" / "files"
TORCH_FILES = ROOT / "toolchains" / "voice-torch" / "files"
PYPI = "https://pypi.org/pypi"
HF = "https://huggingface.co"
LIMIT = 8 << 20
VERSION = "2026.12.1"  # the bundle's (year.month.revision); the tools' are in the description and the sources
PYTHON = "3.14"        # the wheels are for this CPython: the toolchain python's newest
ARCHES = ("x86_64", "aarch64")

REQUESTED = ("sherpa-onnx", "sherpa-onnx-bin", "piper-tts", "faster-whisper", "pywhispercpp", "vosk", "requests",
             "soundfile", "numpy")
# hf-xet (huggingface_hub's optional Xet transfer, a Rust binary) is left out: the hub downloads over plain HTTPS
# without it, from the hosts the manifest names.
WHEELS = (("anyio", "4.16.0"), ("av", "18.1.1"), ("certifi", "2026.11.20"), ("cffi", "2.1.1"),
          ("charset-normalizer", "3.5.3"), ("click", "8.5.1"), ("ctranslate2", "4.9.3"), ("faster-whisper", "1.2.1"),
          ("filelock", "4.5.3"), ("flatbuffers", "26.12.11"), ("fsspec", "2026.9.0"), ("h11", "0.16.0"),
          ("httpcore2", "2.18.1"), ("httpx2", "2.18.1"), ("huggingface-hub", "2.7.0"), ("idna", "3.22"),
          ("numpy", "2.5.5"), ("onnxruntime", "1.32.0"), ("packaging", "26.4"), ("pathvalidate", "3.3.1"),
          ("piper-tts", "1.9.1"), ("platformdirs", "4.14.10"), ("protobuf", "7.37.0"), ("pycparser", "3.12"),
          ("pywhispercpp", "1.5.1"), ("pyyaml", "6.0.4"), ("requests", "2.34.2"), ("sherpa-onnx", "2.0.4"),
          ("sherpa-onnx-core", "2.0.4"), ("soundfile", "0.14.0"), ("tokenizers", "0.23.3"), ("tqdm", "4.70.1"),
          ("truststore", "0.10.5"), ("typing-extensions", "4.16.0"), ("urllib3", "2.8.0"), ("vosk", "0.3.45"))
# The toolchain voice-torch: the PyTorch engines (Chatterbox), its wheels in site/. torch and torchaudio are the CPU
# builds of PyTorch's own index (download.pytorch.org/whl/cpu: its SHA-256 beside each file; PyPI's are CUDA builds,
# gigabytes); the rest is what
#     uv pip compile torch.in --python-version 3.14 --python-platform {x86_64,aarch64}-manylinux_2_28 \\
#         --exclude-newer DAY --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match \\
#         --override no-gradio.txt
# resolves for chatterbox-tts==0.1.7 torch==2.15.0 torchaudio==2.11.0, without gradio (its demo UI), pre-commit
# (s3tokenizer's development tool), hf-xet, and TORCH_DROPPED: what the engines never import (measured: a run of
# Chatterbox English, multilingual German and Turbo, its sys.modules) - sandbox-ai takes at most 64 sources an entry.
# setuptools stays at 80.10.2: resemble-perth (Chatterbox's watermark) imports pkg_resources, which 81 removed (perth
# then hands Chatterbox None for its watermarker: "'NoneType' object is not callable").
TORCH_REQUESTED = ("chatterbox-tts", "torch", "torchaudio")
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
TORCH = (("torch", "2.15.0"), ("torchaudio", "2.11.0"))
TORCH_WHEELS = (("anyio", "4.16.0"), ("audioread", "3.1.0"), ("catalogue", "2.0.10"), ("certifi", "2026.11.20"),
                ("cffi", "2.1.1"), ("charset-normalizer", "3.5.3"), ("chatterbox-tts", "0.1.7"), ("click", "8.5.1"),
                ("cloudpickle", "3.1.3"), ("conformer", "0.3.2"), ("decorator", "5.3.2"), ("diffusers", "0.29.0"),
                ("einops", "0.8.2"), ("filelock", "4.5.3"), ("h11", "0.16.0"), ("httpcore", "1.0.9"),
                ("httpx", "0.29.0"), ("huggingface-hub", "1.33.0"), ("idna", "3.22"), ("jinja2", "3.1.6"),
                ("joblib", "1.6.0"), ("lazy-loader", "0.6"), ("librosa", "0.11.0"), ("llvmlite", "0.50.0"),
                ("markupsafe", "3.0.4"), ("ml-dtypes", "0.7.0"), ("mpmath", "1.3.0"), ("msgpack", "1.2.4"),
                ("narwhals", "2.31.0"), ("numba", "0.68.1"), ("numpy", "2.5.5"), ("omegaconf", "2.4.0"),
                ("onnx", "1.23.2"), ("packaging", "26.4"), ("pillow", "13.0.0"), ("platformdirs", "4.14.10"),
                ("pooch", "1.9.0"), ("protobuf", "7.37.0"), ("pycparser", "3.12"), ("pygments", "2.21.0"),
                ("pyloudnorm", "0.2.0"), ("pyyaml", "6.0.4"), ("regex", "2026.12.10"), ("requests", "2.34.2"),
                ("resemble-perth", "1.0.1"), ("rich", "15.0.0"), ("s3tokenizer", "0.3.0"), ("safetensors", "0.5.3"),
                ("scikit-learn", "1.10.0"), ("scipy", "1.18.1"), ("setuptools", "80.10.2"), ("soundfile", "0.14.0"),
                ("soxr", "1.2.0"), ("spacy-pkuseg", "1.0.2"), ("srsly", "2.5.6"), ("sympy", "1.14.0"),
                ("threadpoolctl", "3.8.0"), ("tokenizers", "0.22.2"), ("tqdm", "4.70.1"), ("transformers", "5.2.0"),
                ("typing-extensions", "4.16.0"), ("urllib3", "2.8.0"))
# Resolved, never imported (Chatterbox's CLIs: typer, pydantic ...; torch.compile's networkx; Japanese: pykakasi):
TORCH_DROPPED = ("annotated-doc", "annotated-types", "audioop-lts", "deprecated", "fsspec", "importlib-metadata",
                 "jaconv", "lazy-importer", "markdown-it-py", "mdurl", "networkx", "pydantic", "pydantic-core",
                 "pykakasi", "shellingham", "standard-aifc", "standard-chunk", "standard-sunau", "typer",
                 "typer-slim", "typing-inspection", "wrapt", "zipp")
# Vosk imports srt (subtitles), which PyPI has as a source archive only: its one module, srt.py, is taken from it
# (pure Python; nothing is built or run). Vosk's websockets (its transcriber's server) is left out.
SRT = ("srt", "3.5.3")
# sherpa-onnx's programs: the wheel sherpa-onnx-bin (the same build as the Python module), these of its bin/ - the
# ones that read files or serve; those of a microphone, ALSA or a loudspeaker have no device in a sandbox.
SHERPA_BIN = ("sherpa-onnx-bin", "2.0.4")
SHERPA_COMMANDS = ("sherpa-onnx", "sherpa-onnx-offline", "sherpa-onnx-offline-tts", "sherpa-onnx-vad",
                   "sherpa-onnx-vad-with-offline-asr", "sherpa-onnx-offline-speaker-diarization",
                   "sherpa-onnx-keyword-spotter", "sherpa-onnx-offline-language-identification",
                   "sherpa-onnx-offline-punctuation", "sherpa-onnx-offline-audio-tagging",
                   "sherpa-onnx-offline-denoiser", "sherpa-onnx-offline-websocket-server",
                   "sherpa-onnx-online-websocket-server", "sherpa-onnx-version")

# Piper's voices of rhasspy/piper-voices: Thorsten (German; the Thorsten-Voice dataset is CC0, the voice was retrained
# on 2026-11-09 from the rdh base, itself CC0) and LJSpeech (US English; the LJ Speech dataset is public domain, the
# voice was trained from scratch). Each MODEL_CARD says so and goes into the tree beside its voice.
PIPER_REPO = "rhasspy/piper-voices"
VOICES = (("de_DE-thorsten-medium", "de/de_DE/thorsten/medium"), ("en_US-ljspeech-medium", "en/en_US/ljspeech/medium"))
WHISPER_REPO = "Systran/faster-whisper-base"
WHISPER_FILES = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt", "README.md")
# whisper.cpp's model of Whisper base, quantized (q5_1: 57 MiB), of the ggerganov/whisper.cpp repository (MIT).
GGML_REPO, GGML_FILE = "ggerganov/whisper.cpp", "ggml-base-q5_1.bin"

SILERO = {"asset": "silero_vad.onnx", "tag": "asr-models", "released": "2025-07-11"}
SHERPA_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases"
FFMPEG = {"release": "autobuild-2026-11-30-12-45", "build": "n9.1-7-gb19b76de55", "line": "9.1",
          "released": "2026-11-30"}
FFMPEG_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/download"
# Licence texts the wheels and models do not carry: (file in licenses/, URL of a release tag, SHA-256).
LICENSES = (
    ("sherpa-onnx/LICENSE", "https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/v2.0.4/LICENSE",
     "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"),
    ("silero-vad/LICENSE", "https://raw.githubusercontent.com/snakers4/silero-vad/v5.1.2/LICENSE",
     "2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b"),
    ("whisper/LICENSE", "https://raw.githubusercontent.com/openai/whisper/v20240930/LICENSE",
     "b5d65a59060e68c4ff940e1eddfa6f94b2d68fdf58ed7f4dd57721c997e35e9d"),
    ("faster-whisper/LICENSE", "https://raw.githubusercontent.com/SYSTRAN/faster-whisper/v1.2.1/LICENSE",
     "af6798135e729f8aa6c853936d037dfdea449734d26b8ea6a89805fca758c0d5"),
)
# The test folders of the libraries (never imported by them), what a wheel installs elsewhere (its scripts: the
# wrappers below start the modules), piper's training code and C source.
TRIM = ("python/**/tests", "python/*.data", "python/bin", "python/piper_tts/train", "python/piper_tts/espeakbridge.c",
)
# voice-torch: test folders, what a wheel installs elsewhere, torch's test suite, test programs, protoc, C++ headers.
TORCH_TRIM = ("site/**/tests", "site/*.data", "site/torch/test", "site/torch/include", "site/torch/bin/test_*",
              "site/torch/bin/*Test", "site/torch/bin/protoc*", "site/torch/bin/upgrader_models")


class Refused(ValueError):
    pass


def fetched(url: str, opener=None, limit: int = LIMIT, data: bytes | None = None, headers=None) -> bytes:
    if not url.startswith("https://"):
        raise Refused(f"{url}: not https")
    request = urllib.request.Request(url, data=data, headers=headers or {})
    opener = opener or (lambda r: urllib.request.urlopen(r, timeout=120))  # noqa: S310 - https only (checked)
    try:
        with opener(request) as source:
            body = source.read(limit + 1)
    except OSError as exc:
        raise Refused(f"{url}: {getattr(exc, 'reason', None) or exc}") from None
    if len(body) > limit:
        raise Refused(f"{url}: larger than {limit >> 20} MiB")
    return body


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


def wheel_name(package: str, site: str = "python") -> str:
    """The download's name: voice-torch's (site/) apart from voice's (python/), both kept in one --downloads."""
    return ("" if site == "python" else f"{site!s}-") + re.sub(r"[^a-z0-9]+", "_", package.lower()) + ".whl"


def fetch_step(found: dict, site: str = "python") -> dict:
    files = found["files"]
    if None in files:
        pin = files[None]
        return {"fetch": wheel_name(found["name"], site), "url": pin["url"], "sha256": pin["sha256"],
                "released": pin["released"]}
    return {"fetch": wheel_name(found["name"], site), "url": {arch: files[arch]["url"] for arch in ARCHES},
            "sha256": {arch: files[arch]["sha256"] for arch in ARCHES},
            "released": max(files[arch]["released"] for arch in ARCHES)}


def wheel_steps(found: dict, to: str = "python") -> list[dict]:
    return [fetch_step(found, to), {"unpack": wheel_name(found["name"], to), "to": to}]


def torch_wheel(package: str, version: str, opener=None) -> dict:
    """PACKAGE VERSION's CPU build (VERSION+cpu) for CPython PYTHON of each architecture, from PyTorch's index: the
    SHA-256 it names beside each file; the day of the release PyPI's JSON API names for VERSION."""
    page = fetched(f"{TORCH_INDEX}/{package!s}/", opener).decode("utf-8", "replace")
    tag = PYTHON.replace(".", "")
    files = {}
    for arch in ARCHES:
        name = f"{package!s}-{version!s}%2Bcpu-cp{tag!s}-cp{tag!s}-manylinux_2_28_{arch!s}.whl"
        found = re.search(r'href="([^"#]*' + re.escape(name) + r')#sha256=([0-9a-f]{64})"', page)
        if not found:
            raise Refused(f"{package} {version}: {TORCH_INDEX} has no {name}")
        url = found.group(1)
        url = url if url.startswith("https://") else "https://download.pytorch.org" + url
        files[arch] = {"url": url, "sha256": found.group(2)}
    document = json.loads(fetched(f"{PYPI}/{package!s}/{version!s}/json", opener))
    released = min(item["upload_time"][:10] for item in document["urls"])
    for pin in files.values():
        pin["released"] = released
    return {"name": package, "version": f"{version!s}+cpu", "license": "BSD-3-Clause", "files": files}


def sherpa_bin_steps(found: dict) -> list[dict]:
    """The programs of sherpa-onnx-bin (sherpa_onnx_bin-V.data/data/bin/NAME) in sherpa-onnx/bin. They find
    libonnxruntime.so at $ORIGIN/../lib: sherpa-onnx/lib is the folder of the Python module's (sherpa-onnx-core)."""
    steps = [fetch_step(found),
             {"unpack": wheel_name(found["name"]), "to": "sherpa-onnx", "strip": 2,
              "only": [f"bin/{command}" for command in SHERPA_COMMANDS]},
             {"link": "sherpa-onnx/lib", "to": "../python/sherpa_onnx/lib"}]
    for command in SHERPA_COMMANDS:
        steps += [{"chmod": f"sherpa-onnx/bin/{command}", "mode": "755"},
                  {"link": f"bin/{command}", "to": f"../sherpa-onnx/bin/{command}"}]
    return steps


# --- the models: Hugging Face and the sherpa-onnx releases ------------------------------------------------------


def git_blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 - git's own id, compared only


def hub_files(repo: str, paths: list[str], opener=None) -> dict:
    """{path: {"url", "sha256", "released", "size"}}: each file at the commit that last changed it."""
    body = json.dumps({"paths": paths, "expand": True}).encode()
    listing = json.loads(fetched(f"{HF}/api/models/{repo}/paths-info/main", opener, data=body,
                                 headers={"Content-Type": "application/json"}))
    found = {}
    for item in listing:
        path, commit = item.get("path"), (item.get("lastCommit") or {})
        if path not in paths or not re.fullmatch(r"[0-9a-f]{40}", commit.get("id", "")):
            continue
        url = f"{HF}/{repo}/resolve/{commit['id']}/{path}"
        lfs = item.get("lfs") or {}
        if lfs:
            sha256 = lfs.get("oid", "")
        else:  # a small file in git itself: what is fetched must be the blob the hub names
            data = fetched(url, opener)
            if git_blob_id(data) != item.get("oid"):
                raise Refused(f"{repo} {path}: the file fetched is not the git blob {item.get('oid')}")
            sha256 = hashlib.sha256(data).hexdigest()
        if not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise Refused(f"{repo} {path}: no SHA-256")
        found[path] = {"url": url, "sha256": sha256, "released": commit["date"][:10], "size": item.get("size")}
    missing = sorted(set(paths) - set(found))
    if missing:
        raise Refused(f"{repo}: the hub names no commit of {missing[0]}")
    return found


def model_steps(opener=None) -> list[dict]:
    steps = []
    paths = [f"{folder}/{name}{suffix}" for name, folder in VOICES for suffix in (".onnx", ".onnx.json")] + \
        [f"{folder}/MODEL_CARD" for _, folder in VOICES]
    pins = hub_files(PIPER_REPO, paths, opener)
    for name, folder in VOICES:
        for suffix, mode in ((".onnx", "644"), (".onnx.json", "644"), ("/MODEL_CARD", "644")):
            path = f"{folder}/{name}{suffix}" if suffix != "/MODEL_CARD" else f"{folder}/MODEL_CARD"
            pin = pins[path]
            local = f"{name}{suffix}" if suffix != "/MODEL_CARD" else f"{name}.MODEL_CARD"
            steps += [{"fetch": local, "url": pin["url"], "sha256": pin["sha256"], "released": pin["released"]},
                      {"copy": local, "to": f"models/piper/{local}", "mode": mode}]
    pins = hub_files(WHISPER_REPO, list(WHISPER_FILES), opener)
    for path in WHISPER_FILES:
        pin = pins[path]
        local = f"whisper-base-{path}"
        steps += [{"fetch": local, "url": pin["url"], "sha256": pin["sha256"], "released": pin["released"]},
                  {"copy": local, "to": f"models/whisper/faster-whisper-base/{path}", "mode": "644"}]
    pin = hub_files(GGML_REPO, [GGML_FILE], opener)[GGML_FILE]
    steps += [{"fetch": GGML_FILE, "url": pin["url"], "sha256": pin["sha256"], "released": pin["released"]},
              {"copy": GGML_FILE, "to": f"models/whisper-cpp/{GGML_FILE}", "mode": "644"}]
    steps += silero_steps(opener)
    return steps


def srt_steps(opener=None) -> list[dict]:
    """srt.py of srt's source archive (PyPI has no wheel of it), pinned by PyPI's SHA-256."""
    package, version = SRT
    document = json.loads(fetched(f"{PYPI}/{package}/{version}/json", opener))
    found = [item for item in document.get("urls", []) if item.get("packagetype") == "sdist"]
    if len(found) != 1 or not found[0]["url"].startswith("https://files.pythonhosted.org/packages/"):
        raise Refused(f"{package} {version}: PyPI has {len(found)} source archives")
    return [{"fetch": "srt.tar.gz", "url": found[0]["url"], "sha256": found[0]["digests"]["sha256"],
             "released": found[0]["upload_time"][:10]},
            {"unpack": "srt.tar.gz", "to": "python", "strip": 1, "only": ["srt.py"]},
            {"unpack": "srt.tar.gz", "to": "licenses/srt", "strip": 1, "only": ["LICENSE"]}]


def release_digest(tag: str, asset: str, opener=None) -> str:
    """The SHA-256 GitHub shows for ASSET of the release TAG (its page of assets: no API, no token)."""
    page = fetched(f"{SHERPA_RELEASES}/expanded_assets/{tag}", opener, 32 << 20).decode("utf-8", "replace")
    for item in page.split('<li data-view-component="true" class="Box-row')[1:]:
        if f'/releases/download/{tag}/{asset}"' in item:
            found = re.search(r'Truncate-text">sha256:([0-9a-f]{64})<', item)
            if found:
                return found.group(1)
    raise Refused(f"{tag}/{asset}: GitHub shows no SHA-256 of it")


def silero_steps(opener=None) -> list[dict]:
    asset, tag = SILERO["asset"], SILERO["tag"]
    return [{"fetch": asset, "url": f"{SHERPA_RELEASES}/download/{tag}/{asset}",
             "sha256": release_digest(tag, asset, opener), "released": SILERO["released"]},
            {"copy": asset, "to": f"models/vad/{asset}", "mode": "644"}]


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


def license_steps() -> list[dict]:
    steps = []
    for path, url, sha256 in LICENSES:
        local = path.replace("/", "-")
        steps += [{"fetch": local, "url": url, "sha256": sha256},
                  {"copy": local, "to": f"licenses/{path}", "mode": "644"}]
    return steps


# --- ours: the wrappers, the scripts, the README ------------------------------------------------------------------


def text(name: str, folder: Path | None = None) -> str:
    found = ((folder or FILES) / name).read_text(encoding="utf-8")
    names = set(VARIABLE.findall(found)) - {"prefix"}
    if names:
        raise Refused(f"files/{name}: {{{sorted(names)[0]}}} would be taken for a recipe variable (write {{x!s}})")
    return found


SCRIPTS = tuple((f"libexec/{name!s}", name) for name in (
    "say.py", "transcribe.py", "vad.py", "diarize.py", "voice_models.py", "voice_serve.py", "voice_common.py",
    "voice_engines.py"))
WRAPPERS = tuple((f"bin/{name!s}", f"{name!s}.sh") for name in (
    "say", "transcribe", "vad", "diarize", "voice-models", "voice-serve", "piper", "voice-help"))
# A write step's text names "{prefix}" (and other recipe variables) in braces: a Python f-string's "{name}" is written
# "{name!s}" in files/ (the same text), and the tests hold the files to that.
VARIABLE = re.compile(r"\{([a-z][a-z0-9_]*)\}")


def wrapper_steps() -> list[dict]:
    return [*({"write": path, "text": text(name), "mode": "644"} for path, name in SCRIPTS),
            {"write": "README.md", "text": text("README.md"), "mode": "644"},
            *({"write": path, "text": text(name), "mode": "755"} for path, name in WRAPPERS)]


def notice(wheels: list[dict]) -> str:
    rows = [f"  {item['name']} {item['version']}".ljust(40) + item["license"] for item in wheels]
    return "\n".join([
        "The toolchain voice, as sandbox-ai-mcp builds it: each component below is the upstream release unchanged,",
        "pinned by its hash in the entry's \"sources\". Licence texts: licenses/, python/*.dist-info, ffmpeg/LICENSE.txt,",
        "the MODEL_CARD beside each voice (models/piper).",
        "",
        "Models (models/):",
        "  piper/de_DE-thorsten-medium        Piper voice by Thorsten Mueller's Thorsten-Voice dataset (CC0), retrained",
        "                                     from the rdh base voice (CC0); rhasspy/piper-voices (MIT repository)",
        "  piper/en_US-ljspeech-medium        Piper voice of the LJ Speech dataset (public domain), trained from scratch",
        "  whisper/faster-whisper-base        OpenAI Whisper base (MIT), converted to CTranslate2 by SYSTRAN (MIT)",
        "  whisper-cpp/ggml-base-q5_1.bin     OpenAI Whisper base (MIT) in whisper.cpp's ggml format (whisper.cpp, MIT)",
        "  vad/silero_vad.onnx                Silero VAD (MIT), as the sherpa-onnx project publishes it",
        "",
        f"FFmpeg {FFMPEG['build']} ({FFMPEG['release']} of github.com/BtbN/FFmpeg-Builds, GPL variant):",
        "                                     GPL-3.0-or-later (with x264, x265, LAME, Opus, Vorbis ...)",
        "                                     source: https://github.com/BtbN/FFmpeg-Builds and https://ffmpeg.org",
        "sherpa-onnx programs (sherpa-onnx/bin, the wheel sherpa-onnx-bin " + SHERPA_BIN[1] + "): Apache-2.0",
        "",
        "The Python libraries (python/), wheels of PyPI:",
        *rows,
        "  (piper-tts carries espeak-ng, GPL-3.0-or-later, and its data; PyAV carries FFmpeg's libraries, LGPL;",
        "   sherpa-onnx-core and onnxruntime carry ONNX Runtime, MIT)",
        "",
        "srt " + SRT[1] + " (python/srt.py, from its PyPI sdist - it has no wheel): MIT, licenses/srt",
        "",
        "Fetched on demand (voice-models fetch, into ~/.cache/voice-models; each under its own licence, which",
        "voice-models list shows): Kokoro (Apache-2.0), KittenTTS (Apache-2.0), more Piper voices, Whisper sizes, Moonshine",
        "(MIT), SenseVoice, NVIDIA Parakeet and Canary (CC-BY-4.0), Vosk models (Apache-2.0), pyannote segmentation 3.0",
        "(MIT) with 3D-Speaker embeddings (Apache-2.0) for diarize. Chatterbox (PyTorch): the toolchain voice-torch.",
        "Left out for their licences: Coqui XTTS (CPML), F5-TTS (CC-BY-NC), Fish Speech (CC-BY-NC-SA), Spark-TTS",
        "(CC-BY-NC-SA), MMS-TTS (CC-BY-NC).",
        "",
    ])


def smoke() -> list[dict]:
    roundtrip = ("import time, wave\n"
                 "import numpy as np\n"
                 "from piper_tts import PiperVoice, SynthesisConfig\n"
                 "from faster_whisper import WhisperModel\n"
                 "import os\n"
                 "prefix = '/opt/toolchains/voice'\n"
                 "voice = PiperVoice.load(f'{prefix}/models/piper/en_US-ljspeech-medium.onnx')\n"
                 "with wave.open('api.wav', 'wb') as out:\n"
                 "    voice.synthesize_wav('The quick brown fox jumps over the lazy dog.', out)\n"
                 "model = WhisperModel(f'{prefix}/models/whisper/faster-whisper-base', device='cpu', "
                 "compute_type='int8')\n"
                 "segments, info = model.transcribe('api.wav', language='en', beam_size=5)\n"
                 "print('api roundtrip:', ' '.join(s.text.strip() for s in segments))\n")
    # voice-serve answering as OpenAI's API does (urllib: the smoke image has no curl), then transcribe --server
    served = ("import json, subprocess, time, urllib.request\n"
              "server = subprocess.Popen(['voice-serve', '--port', '18899'])\n"
              "open('serve.pid', 'w').write(str(server.pid))\n"
              "for _ in range(120):\n"
              "    try:\n"
              "        urllib.request.urlopen('http://127.0.0.1:18899/health', timeout=2).read()\n"
              "        break\n"
              "    except OSError:\n"
              "        time.sleep(1)\n"
              "body = json.dumps({'model': 'tts-1', 'input': 'Hello from the speech server.', 'voice': 'alloy',\n"
              "                   'response_format': 'wav'}).encode()\n"
              "request = urllib.request.Request('http://127.0.0.1:18899/v1/audio/speech', body,\n"
              "                                 {'Content-Type': 'application/json'})\n"
              "with urllib.request.urlopen(request, timeout=300) as answer:\n"
              "    open('served.wav', 'wb').write(answer.read())\n"
              "    print('speech:', answer.status, answer.headers['Content-Type'])\n")
    return [
        {"run": "ffmpeg -hide_banner -version | head -n 1; sherpa-onnx-version 2>&1 | head -n 3",
         "expect": f"ffmpeg version {FFMPEG['build']}"},
        {"run": "voice-help | head -n 1", "expect": "# The toolchain voice"},
        {"run": "say -l de -o de.wav 'Guten Morgen, wie geht es dir heute?' && "
                "transcribe -l de de.wav",
         "expect": "Morgen"},
        {"run": "say -l en -o en.mp3 'Speech synthesis and recognition work offline.' && "
                "ffprobe -v error -show_entries stream=codec_name -of csv=p=0 en.mp3 && "
                "transcribe -f srt en.mp3",
         "expect": "offline"},
        {"run": "say -l en -o a.wav 'First sentence.' && say -l en -o b.wav 'Second sentence.' && "
                "ffmpeg -hide_banner -loglevel error -f lavfi -t 2 -i anullsrc=r=22050:cl=mono silence.wav && "
                "ffmpeg -hide_banner -loglevel error -i silence.wav -i a.wav -i silence.wav -i b.wav -i silence.wav "
                "-filter_complex concat=n=5:v=0:a=1 gaps.wav && vad gaps.wav",
         "expect": "speech segments"},
        {"run": "transcribe -e whisper-cpp -l de de.wav", "expect": "Morgen"},
        {"run": "mkdir -p mine/piper && cp /opt/toolchains/voice/models/piper/en_US-ljspeech-medium.onnx "
                "mine/piper/my-voice.onnx && cp /opt/toolchains/voice/models/piper/en_US-ljspeech-medium.onnx.json "
                "mine/piper/my-voice.onnx.json && VOICE_MODELS_DIR=$PWD/mine say --offline -m my-voice -o mine.wav "
                "'A voice of my own.' && transcribe --offline -l en mine.wav",
         "expect": "voice of my own"},
        {"files": {"serve.py": served}, "run": "python3 serve.py && transcribe --server http://127.0.0.1:18899 -l en "
                                               "served.wav; kill $(cat serve.pid)",
         "expect": "speech server"},
        {"files": {"roundtrip.py": roundtrip}, "run": "python3 roundtrip.py", "expect": "lazy dog"},
        {"run": "say -l en -o kws.wav 'Hello world.' && sherpa-onnx-vad --help 2>&1 | head -n 3; "
                "voice-models list | head -n 12", "expect": "de_DE-thorsten-medium"},
    ]


def recipe(opener=None) -> dict:
    wheels = [wheel(package, version, opener) for package, version in WHEELS]
    steps = [*ffmpeg_steps(opener), *model_steps(opener), *license_steps()]
    for found in wheels:
        steps += wheel_steps(found)
    steps += sherpa_bin_steps(wheel(*SHERPA_BIN, opener)) + srt_steps(opener)
    steps += [{"remove": list(TRIM)}, *wrapper_steps(),
              {"write": "NOTICE.txt", "text": notice(wheels), "mode": "644"}]
    versions = dict(WHEELS)
    return {
        "name": "voice",
        "version": VERSION,
        "title": "Voice: text to speech, speech to text, voice activity detection - offline, on the CPU",
        "description": (
            "Speech apps on the CPU, offline. Text to speech: say (Piper "
            f"{versions['piper-tts']}: German Thorsten, US English LJSpeech; Kokoro, KittenTTS, sherpa-onnx voices on "
            "demand; Chatterbox with the toolchain voice-torch). Speech to text: transcribe (faster-whisper "
            f"{versions['faster-whisper']} + Whisper base; whisper.cpp via pywhispercpp {versions['pywhispercpp']}; "
            f"sherpa-onnx {versions['sherpa-onnx']}: Moonshine, SenseVoice, Parakeet, Canary; Vosk {versions['vosk']}; "
            "txt, SRT, VTT, JSON). vad (Silero), diarize, voice-serve (a local OpenAI-compatible speech server), "
            "--server, --model PATH and VOICE_MODELS_DIR for your own models, voice-models (list, fetch, import), "
            f"FFmpeg {FFMPEG['line']}; the libraries for the toolchain python {PYTHON}. voice-help says how. x86_64 "
            "and aarch64. No telemetry; the network only to fetch a model."),
        "license": ("GPL-3.0-or-later AND LGPL-2.1-or-later AND Apache-2.0 AND MIT AND BSD-3-Clause AND BSD-2-Clause "
                    "AND MIT-0 AND MPL-2.0 AND PSF-2.0 AND CC0-1.0 AND LicenseRef-Public-Domain"),
        "homepage": "https://github.com/c0decave/sandbox-ai-mcp",
        "arches": list(ARCHES),
        "commands": {**{name: f"bin/{name!s}" for name in (
                         "say", "transcribe", "vad", "diarize", "voice-models", "voice-serve", "voice-help", "piper")},
                     "ffmpeg": "bin/ffmpeg", "ffprobe": "bin/ffprobe",
                     **{command: f"bin/{command}" for command in SHERPA_COMMANDS}},
        "env": {"PYTHONPATH": "{prefix}/python", "HF_HUB_DISABLE_TELEMETRY": "1"},
        "caches": {"VOICE_MODELS": ".cache/voice-models"},
        "hosts": list(HOSTS),
        "allow": [],
        "needs": {"glibc": NEEDS_GLIBC, "libraries": NEEDS_LIBRARIES},
        "requires": ["python"],
        "optional": OPTIONAL,
        "build": steps,
        "smoke": smoke(),
        "notes": NOTES,
    }


# Where voice-models fetches from (only when asked: say, transcribe and vad use what is in the tree and in the
# cache): the Hugging Face hub and its file hosts, sherpa-onnx's GitHub releases and where GitHub serves them.
HOSTS = ("huggingface.co", "*.hf.co", "github.com", "release-assets.githubusercontent.com", "alphacephei.com")
# What the tree's ELF files need, measured by scripts/toolchain.py build on both architectures.
NEEDS_GLIBC = "2.28"
NEEDS_LIBRARIES = ["libstdc++.so.6", "libgcc_s.so.1", "libz.so.1", "libatomic.so.1"]
OPTIONAL = []
# voice-torch: numba's OpenMP and TBB threading layers (libgomp, libtbb of the system; numba takes its workqueue
# layer without them), and the libgfortran the x86_64 torch wheel carries (libquadmath of the system; no library of
# torch links it).
TORCH_OPTIONAL = ["site/numba/np/ufunc/omppool.*.so", "site/numba/np/ufunc/tbbpool.*.so",
                  "site/torch/lib/libgfortran.so.5"]
NOTES = (
    "Why these: sherpa-onnx 2.x no longer phonemizes with espeak-ng (its Piper voices need a lexicon it publishes for "
    "English and Vietnamese only), so Piper's own engine (piper-tts, GPL-3.0, espeak-ng inside) speaks the Piper "
    "voices, of any language; sherpa-onnx does Kokoro, KittenTTS, Moonshine, SenseVoice, Parakeet, Canary, VAD and "
    "diarization. The Thorsten voice is rhasspy/piper-voices' of 2026-11-09 (retrained from the CC0 rdh base): "
    "sherpa-onnx's converted Thorsten voices were fine-tuned from lessac, whose dataset is not free to pass on. "
    "whisper.cpp has no Linux release build: pywhispercpp's wheels carry it. faster-whisper 1.2.1 fails on PyAV 19, "
    "so av is 18.1.1. Chatterbox (PyTorch: 64 wheels; sandbox-ai takes at most 64 sources an entry) is the "
    "toolchain voice-torch; say -e chatterbox runs it when it is attached. Left out: Coqui XTTS (CPML), F5-TTS, Fish "
    "Speech, Spark-TTS, MMS-TTS (non-commercial licences); Orpheus, Dia, Sesame CSM (GPU-sized or gated), Zonos "
    "(mamba kernels), Bark, CosyVoice (slow or unpackaged on a CPU), Parler-TTS and StyleTTS2 (old pins). The wheels "
    "are for CPython 3.14 (the toolchain python). hf-xet is left out: the hub downloads without it. No telemetry: "
    "HF_HUB_DISABLE_TELEMETRY=1; nothing is fetched unless a model that is not here is asked for.")


def torch_notice(wheels: list[dict]) -> str:
    rows = [f"  {item['name']} {item['version']}".ljust(40) + item["license"] for item in wheels]
    return "\n".join([
        "The toolchain voice-torch, as sandbox-ai-mcp builds it: each component below is the upstream release",
        "unchanged, pinned by its hash in the entry's \"sources\". Licence texts: site/*.dist-info.",
        "",
        "The Python libraries (site/): torch and torchaudio, the CPU builds of download.pytorch.org; the rest wheels",
        "of PyPI:",
        *rows,
        "  (torch's test suite, test programs, protoc and C++ headers are left out)",
        "",
        "Fetched on first use into the Hugging Face cache, at pinned revisions: Chatterbox, Chatterbox multilingual and",
        "Chatterbox Turbo (Resemble AI, MIT).",
        "",
    ])


def torch_smoke() -> list[dict]:
    return [
        {"run": "voice-torch-tts --engines && voice-torch-tts --check", "expect": "chatterbox loads"},
        {"run": "voice-torch-help | head -n 1", "expect": "# The toolchain voice-torch"},
        {"run": "say --list | grep chatterbox", "expect": "chatterbox"},
    ]


def torch_recipe(opener=None) -> dict:
    wheels = [torch_wheel(package, version, opener) for package, version in TORCH]
    wheels += [wheel(package, version, opener) for package, version in TORCH_WHEELS]
    steps = []
    for found in wheels:
        steps += wheel_steps(found, "site")
    steps += [{"remove": list(TORCH_TRIM)},
              {"write": "libexec/voice_torch_tts.py", "text": text("voice_torch_tts.py", TORCH_FILES), "mode": "644"},
              {"write": "README.md", "text": text("README.md", TORCH_FILES), "mode": "644"},
              {"write": "bin/voice-torch-tts", "text": text("voice-torch-tts.sh", TORCH_FILES), "mode": "755"},
              {"write": "bin/voice-torch-help", "text": text("voice-torch-help.sh", TORCH_FILES), "mode": "755"},
              {"write": "NOTICE.txt", "text": torch_notice(wheels), "mode": "644"}]
    versions = dict(TORCH_WHEELS)
    return {
        "name": "voice-torch",
        "version": VERSION,
        "title": "Voice, PyTorch engines: Chatterbox text to speech with voice cloning, on the CPU",
        "description": (
            f"The PyTorch engines of the toolchain voice: Resemble AI's Chatterbox {versions['chatterbox-tts']} "
            f"(MIT) on PyTorch {dict(TORCH)['torch']} (CPU build) - English, 23 languages with the multilingual "
            "model (German too), Chatterbox Turbo, voice cloning from a 5-10 s reference. say -e chatterbox (of "
            "voice) and voice-serve use it; voice-torch-tts runs it alone. Weights (~3 GB a model, MIT) come on "
            "first use into the Hugging Face cache at pinned revisions. Slow on a CPU; ~4 GB of memory. "
            "voice-torch-help says how. x86_64 and aarch64. No telemetry."),
        "license": "MIT (Chatterbox), BSD-3-Clause (PyTorch); the libraries' own (NOTICE.txt)",
        "homepage": "https://github.com/c0decave/sandbox-ai-mcp",
        "arches": list(ARCHES),
        "commands": {"voice-torch-tts": "bin/voice-torch-tts", "voice-torch-help": "bin/voice-torch-help"},
        "env": {"HF_HUB_DISABLE_TELEMETRY": "1"},
        "caches": {"HF_HOME": ".cache/huggingface"},
        "hosts": ["huggingface.co", "*.hf.co"],
        "requires": ["python", "voice"],
        "needs": {"glibc": NEEDS_GLIBC, "libraries": NEEDS_LIBRARIES},
        "optional": TORCH_OPTIONAL,
        "build": steps,
        "smoke": torch_smoke(),
        "notes": (
            "A toolchain of its own, not a part of voice: sandbox-ai takes at most 64 sources an entry, and "
            "Chatterbox needs 64 wheels (voice has 56 sources); their pins differ from voice's too (transformers 5.2 "
            "wants huggingface-hub 1.x). torch and torchaudio are PyTorch's CPU builds (PyPI's are CUDA builds that "
            "pull gigabytes of NVIDIA libraries). Left out of the resolution: gradio (Chatterbox's demo UI), "
            "pre-commit (s3tokenizer's development tool), hf-xet, and what the engines do not import (TORCH_DROPPED "
            "in scripts/voice_recipe.py)."),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--write", action="store_true",
                        help="write toolchains/voice/toolchain.json and toolchains/voice-torch/toolchain.json")
    opts = parser.parse_args(argv)
    try:
        made = {"voice": recipe(), "voice-torch": torch_recipe()}
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    for name, value in made.items():
        if opts.write:
            path = ROOT / "toolchains" / name / "toolchain.json"
            path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
            print(path)
        else:
            print(json.dumps(value, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
