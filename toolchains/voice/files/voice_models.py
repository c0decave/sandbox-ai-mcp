"""voice-models: the models of the toolchain voice - shipped (read-only), fetched (the cache ~/.cache/voice-models,
$VOICE_MODELS) and your own ($VOICE_MODELS_DIR, a colon list of folders, e.g. a host folder mounted read-only).
Nothing is fetched unless asked for here or by an engine that is given a model that is not here.

    voice-models list                              all of them, with their paths
    voice-models fetch NAME ...                    kokoro-en, kitten-en, diarization, canary, parakeet, moonshine-en,
                                                   vosk-de, vosk-en, piper:VOICE, whisper:SIZE, whisper-cpp:SIZE,
                                                   sherpa:TAG/FILE, vosk:NAME, hf:OWNER/REPO
    voice-models import PATH [--as NAME] [--copy]  a model of yours into the cache (linked unless --copy)
    voice-models path NAME | remove NAME
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import voice_common as vc

SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
PIPER_HUB = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
GGML_HUB = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main"
VOSK = "https://alphacephei.com/vosk/models"
# Curated: NAME -> (what, licence, [(sherpa TAG/FILE or URL, SHA-256 or None)]). The SHA-256 are those GitHub shows
# for the release assets (the older assets have none: fetched over TLS only).
CURATED = {
    "kokoro-en": ("Kokoro v0.19 int8, English, 11 voices (say -e kokoro -v af_bella), 145 MiB", "Apache-2.0", [
        ("tts-models/kokoro-int8-en-v0_19.tar.bz2", "c9f0dd393615805b0bab050c340834d5e684e732aec91c0e860cd30e982c08bd"),
        ("tts-models/lexicon-en-us.txt", "8b67ae549a465eee78f92ecb74644ad90c3c58ce65f19c68baf85878a10ef73a"),
        ("tts-models/english-tn.tar.bz2", "d8155f6f4ce83840b740061691594beff9d2d6513e254c727022152457b8d3d0")]),
    "kitten-en": ("KittenTTS nano v0.8 int8, English, 8 voices (say -e kitten --speaker 0-7), 36 MiB", "Apache-2.0", [
        ("tts-models/kitten-nano-en-v0_8-int8.tar.bz2",
         "6fa5be852612ce761094ba74ee6123b4fc4acfefa79bf64dc63acae4a83af2fd"),
        ("tts-models/lexicon-en-us.txt", "8b67ae549a465eee78f92ecb74644ad90c3c58ce65f19c68baf85878a10ef73a"),
        ("tts-models/english-tn.tar.bz2", "d8155f6f4ce83840b740061691594beff9d2d6513e254c727022152457b8d3d0")]),
    "diarization": ("pyannote segmentation 3.0 + 3D-Speaker ERes2Net embedding (diarize), 45 MiB",
                    "MIT; Apache-2.0", [
        ("speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2", None),
        ("speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
         "f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498")]),
    "canary": ("NVIDIA Canary 180M flash int8: en, de, es, fr, translation (transcribe -e sherpa -m "
               "sherpa-onnx-nemo-canary-180m-flash-en-es-de-fr-int8), 200 MiB", "CC-BY-4.0", [
        ("asr-models/sherpa-onnx-nemo-canary-180m-flash-en-es-de-fr-int8.tar.bz2",
         "7a38ed8b13f014ad632b09ff8d22e0c6f1359dd046af9235d281dfae841b9ab9")]),
    "parakeet": ("NVIDIA Parakeet TDT 0.6B v3 int8: 25 European languages (transcribe -e sherpa -m "
                 "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8), 640 MiB", "CC-BY-4.0", [
        ("asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
         "45894326b0394a80b928be7f80dad937e94275acd0ebbd8de356c95f4d539f9d")]),
    "moonshine-en": ("Moonshine tiny int8, English (transcribe -e sherpa -m sherpa-onnx-moonshine-tiny-en-int8), "
                     "120 MiB", "MIT", [("asr-models/sherpa-onnx-moonshine-tiny-en-int8.tar.bz2", None)]),
    "sensevoice": ("SenseVoice small int8: zh, en, ja, ko, yue (transcribe -e sherpa -m "
                   "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09), 230 MiB", "FunASR model licence", [
        ("asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09.tar.bz2",
         "7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63")]),
    "vosk-de": ("Vosk small German 0.15 (transcribe -e vosk -l de), 45 MiB", "Apache-2.0", [
        (f"{VOSK}/vosk-model-small-de-0.15.zip", None)]),
    "vosk-en": ("Vosk small US English 0.15 (transcribe -e vosk -l en), 40 MiB", "Apache-2.0", [
        (f"{VOSK}/vosk-model-small-en-us-0.15.zip", None)]),
}
WHISPER_SIZES = ("tiny", "tiny.en", "base.en", "small", "small.en", "distil-small.en", "medium", "medium.en",
                 "distil-medium.en", "large-v1", "large-v2", "large-v3", "large", "distil-large-v2",
                 "distil-large-v3", "distil-large-v3.5", "large-v3-turbo", "turbo")


def say(message: str) -> None:
    print(f"voice-models: {message!s}", file=sys.stderr)


def download(url: str, target: Path, sha256: str | None = None) -> Path:
    """URL to TARGET (via a temporary file beside it); with SHA256, refused unless the file has it."""
    if vc.offline():
        vc.fail(f"offline: {url!s} is not fetched")
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    say(f"fetching {url!s}")
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".part-", delete=False) as part:
        try:
            with urllib.request.urlopen(url, timeout=120) as source:  # noqa: S310 - https URLs of this file only
                while block := source.read(1 << 20):
                    part.write(block)
                    digest.update(block)
        except OSError as exc:
            Path(part.name).unlink(missing_ok=True)
            vc.fail(f"{url!s}: {getattr(exc, 'reason', None) or exc} (sandbox-ai opens huggingface.co, *.hf.co, "
                    "github.com, release-assets.githubusercontent.com and alphacephei.com for this toolchain unless "
                    "the mode keeps them closed)")
    if sha256 and digest.hexdigest() != sha256:
        Path(part.name).unlink(missing_ok=True)
        vc.fail(f"{url!s}: SHA-256 {digest.hexdigest()} is not the pinned {sha256!s}: not taken")
    Path(part.name).replace(target)
    return target


def unpacked(archive: Path, into: Path, skip=("espeak-ng-data",)) -> Path:
    """A tar or zip archive into INTO, without trusting it; the archive is deleted. Returns its top folder."""
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as source:
            names = [n for n in source.namelist() if not Path(n).is_absolute() and ".." not in Path(n).parts]
            source.extractall(into, members=names)
            top = names[0].split("/")[0] if names else ""
    else:
        with tarfile.open(archive) as tar:
            members = [m for m in tar.getmembers() if not any(f"/{name!s}/" in f"/{m.name}/" for name in skip)]
            tar.extractall(into, members=members, filter="data")
            top = members[0].name.split("/")[0] if members else ""
    archive.unlink()
    return into / top


def fetch_file(spec: str, sha256: str | None, kind: str) -> Path:
    url = spec if spec.startswith("https://") else f"{SHERPA}/{spec!s}"
    folder = vc.cache() / kind
    target = download(url, folder / url.rsplit("/", 1)[1], sha256)
    if target.name.endswith((".tar.bz2", ".tar.gz", ".tgz", ".tar.xz", ".zip")):
        return unpacked(target, folder)
    return target


def fetch_piper(name: str) -> Path:
    from piper_tts.download_voices import VOICE_PATTERN, download_voice
    if not VOICE_PATTERN.match(name):
        vc.fail(f"piper:{name!s}: a voice is LANG_REGION-NAME-QUALITY, e.g. en_GB-alba-medium")
    folder = vc.cache() / "piper"
    folder.mkdir(parents=True, exist_ok=True)
    if vc.offline():
        vc.fail(f"offline: piper:{name!s} is not fetched")
    say(f"fetching the Piper voice {name!s} from huggingface.co/rhasspy/piper-voices")
    current = download_voice(name, folder)
    family, rest = current.split("_", 1)
    region, voice, quality = rest.split("-", 2)
    card = folder / f"{current!s}.MODEL_CARD"
    try:
        download(f"{PIPER_HUB}/{family!s}/{family!s}_{region!s}/{voice!s}/{quality!s}/MODEL_CARD", card)
        licence = [line.strip("* ").strip() for line in card.read_text(encoding="utf-8").splitlines()
                   if line.strip("* ").lower().startswith("license")]
        say(f"{current!s}: {licence[0] if licence else 'its MODEL_CARD names no licence'} (see {card!s})")
    except vc.Failed:
        say(f"{current!s}: no MODEL_CARD fetched - check the voice's licence before you pass audio of it on")
    return folder / f"{current!s}.onnx"


def fetch_whisper(name: str) -> Path:
    from faster_whisper.utils import download_model
    if vc.offline():
        vc.fail(f"offline: whisper:{name!s} is not fetched")
    root = vc.cache() / "whisper"
    say(f"fetching Whisper {name!s} (faster-whisper's CTranslate2 conversion) into {root!s}")
    return Path(download_model(name, cache_dir=str(root)))


def fetch(spec: str) -> Path:
    kind, _, rest = spec.partition(":")
    if vc.offline():
        vc.fail(f"offline (--offline, VOICE_OFFLINE or HF_HUB_OFFLINE): {spec!s} is not fetched")
    if spec in CURATED:
        found = None
        for item, sha256 in CURATED[spec][2]:
            path = fetch_file(item, sha256, "vosk" if spec.startswith("vosk") else "sherpa-onnx")
            found = found or path
        say(f"{spec!s}: licence {CURATED[spec][1]}")
        return found
    if kind == "piper" and rest:
        return fetch_piper(rest)
    if kind == "whisper" and rest:
        return fetch_whisper(rest)
    if kind == "whisper-cpp" and rest:
        name = rest if rest.endswith(".bin") else f"ggml-{rest!s}.bin"
        return download(f"{GGML_HUB}/{name!s}", vc.cache() / "whisper-cpp" / name)
    if kind == "sherpa" and rest:
        return fetch_file(rest, None, "sherpa-onnx")
    if kind == "vosk" and rest:
        return fetch_file(f"{VOSK}/{rest.removesuffix('.zip')}.zip", None, "vosk")
    if kind == "hf" and rest:
        from huggingface_hub import snapshot_download
        if vc.offline():
            vc.fail(f"offline: {spec!s} is not fetched")
        return Path(snapshot_download(rest, cache_dir=str(vc.cache() / "hf")))
    vc.fail(f"{spec!s}: {', '.join(CURATED)}, piper:VOICE, whisper:SIZE, whisper-cpp:SIZE, sherpa:TAG/FILE, "
            "vosk:NAME or hf:REPO")


def kind_of(path: Path) -> str:
    """Which cache folder a model of the user's belongs in."""
    if path.is_file():
        if path.suffix == ".onnx" and path.with_name(path.name + ".json").exists():
            return "piper"
        if path.suffix == ".bin" and path.name.startswith("ggml"):
            return "whisper-cpp"
        if path.suffix in (".wav", ".mp3", ".flac", ".ogg"):
            return "references"
        if path.suffix == ".onnx":
            return "sherpa-onnx"
        return "torch"
    names = {p.name for p in path.iterdir()}
    if {"model.bin", "config.json"} <= names:
        return "whisper"
    if "am" in names and "conf" in names:
        return "vosk"
    if any(name.endswith(".onnx") for name in names) and any(name.endswith("tokens.txt") for name in names):
        return "sherpa-onnx"
    return "torch"


def import_model(source: str, name: str | None, copy: bool) -> Path:
    path = Path(source).expanduser().resolve()
    if not path.exists():
        vc.fail(f"{source!s}: no such file or folder")
    kind = kind_of(path)
    target = vc.cache() / kind / (name or path.name)
    if name and path.is_file() and not name.endswith(path.suffix):
        target = target.with_name(name + path.suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    pairs = [(path, target)]
    if kind == "piper":
        pairs.append((path.with_name(path.name + ".json"), target.with_name(target.name + ".json")))
    for origin, destination in pairs:
        if destination.exists() or destination.is_symlink():
            vc.fail(f"{destination!s} exists (voice-models remove it first)")
        if copy:
            (shutil.copytree if origin.is_dir() else shutil.copy2)(origin, destination)
        else:
            destination.symlink_to(origin)
    say(f"{'copied' if copy else 'linked'} as {kind!s} model: {target!s}")
    return target


def located(spec: str) -> Path | None:
    kind, _, rest = spec.partition(":")
    if spec in CURATED:
        first = CURATED[spec][2][0][0]
        name = first.rsplit("/", 1)[1]
        for suffix in (".tar.bz2", ".zip"):
            name = name.removesuffix(suffix)
        return vc.find(name, "vosk" if spec.startswith("vosk") else "sherpa-onnx")
    if kind == "piper":
        return vc.find(rest, "piper", (".onnx",))
    if kind == "whisper":
        import voice_engines
        try:
            vc.set_offline()
            return Path(voice_engines.whisper_location(rest))
        except vc.Failed:
            return None
    if kind == "whisper-cpp":
        return vc.find(rest, "whisper-cpp", ("", ".bin")) or vc.find(f"ggml-{rest!s}", "whisper-cpp", (".bin",))
    if kind in ("sherpa", "vosk"):
        return vc.find(rest.rsplit("/", 1)[-1].split(".tar")[0].removesuffix(".zip"),
                       "sherpa-onnx" if kind == "sherpa" else kind)
    return vc.find(spec, "sherpa-onnx") or vc.find(spec, "piper", (".onnx",)) or vc.find(spec, "vosk")


def size(path: Path) -> str:
    try:
        total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else path.stat().st_size
    except OSError:
        return "?"
    return f"{total / (1 << 20):.0f} MiB"


def entries() -> list[dict]:
    """Every model found: {"where": toolchain|cache|local|hf-cache, "kind", "name", "path", "size"}."""
    found = []
    places = [("toolchain", vc.MODELS)] + [("local", folder) for folder in vc.local_dirs()] + \
        [("cache", vc.cache())]
    kinds = ("piper", "whisper", "whisper-cpp", "vosk", "sherpa-onnx", "torch", "references", "vad", "hf")
    for where, root in places:
        if not root.is_dir():
            continue
        for kind_dir in sorted(p for p in root.iterdir() if p.is_dir() and p.name in kinds):
            for item in sorted(kind_dir.iterdir()):
                if item.name.startswith(".") or item.name.endswith((".json", ".MODEL_CARD")):
                    continue
                name = item.stem if item.suffix == ".onnx" and kind_dir.name == "piper" else item.name
                found.append({"where": where, "kind": kind_dir.name, "name": name, "path": str(item),
                              "size": size(item)})
        if where == "local":  # a local folder may hold models directly, not by kind
            for item in sorted(root.iterdir()):
                if item.name in kinds or item.name.startswith(".") or item.name.endswith(".json"):
                    continue
                if item.is_dir() or item.suffix in (".onnx", ".bin", ".pt", ".safetensors", ".wav"):
                    kind = kind_of(item)
                    found.append({"where": where, "kind": kind, "path": str(item), "size": size(item),
                                  "name": item.stem if kind == "piper" else item.name})
    hub = vc.hf_hub_cache()
    for repo in sorted(hub.glob("models--*")) if hub.is_dir() else []:
        name = repo.name.removeprefix("models--").replace("--", "/")
        if any(word in name.lower() for word in ("whisper", "piper", "tts", "speech", "voice", "vosk", "kokoro")):
            found.append({"where": "hf-cache", "kind": "hf", "name": name, "path": str(repo), "size": size(repo)})
    return found


def listing(as_json: bool) -> None:
    found = entries()
    if as_json:
        print(json.dumps({"models": found, "fetchable": {k: v[0] for k, v in CURATED.items()}}, indent=2))
        return
    for where in ("toolchain", "local", "cache", "hf-cache"):
        rows = [item for item in found if item["where"] == where]
        title = {"toolchain": "Shipped (read-only)", "local": "Local ($VOICE_MODELS_DIR)",
                 "cache": f"Fetched ({vc.cache()})", "hf-cache": f"Hugging Face cache ({vc.hf_hub_cache()})"}[where]
        if rows or where in ("toolchain", "cache"):
            print(title + ":")
        for item in rows:
            print(f"  {item['kind']:12s} {item['name']:52s} {item['size']:>9s}  {item['path']}")
        if not rows and where == "cache":
            print("  (nothing fetched yet)")
    print("Fetch on demand (voice-models fetch NAME):")
    for name, (what, licence, _) in CURATED.items():
        print(f"  {name:14s} {what!s} [{licence!s}]")
    print("  piper:VOICE (https://huggingface.co/rhasspy/piper-voices), whisper:SIZE / whisper-cpp:SIZE "
          f"({', '.join(WHISPER_SIZES[:6])} ... turbo), sherpa:TAG/FILE "
          "(https://github.com/k2-fsa/sherpa-onnx/releases), vosk:NAME (https://alphacephei.com/vosk/models), "
          "hf:OWNER/REPO")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="voice-models", description="Models of the toolchain voice.")
    parser.add_argument("--offline", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    lister = sub.add_parser("list")
    lister.add_argument("--json", action="store_true")
    getter = sub.add_parser("fetch")
    getter.add_argument("names", nargs="+")
    importer = sub.add_parser("import", help="a model of yours into the cache (a link, or --copy)")
    importer.add_argument("path")
    importer.add_argument("--as", dest="name")
    importer.add_argument("--copy", action="store_true")
    finder = sub.add_parser("path")
    finder.add_argument("name")
    remover = sub.add_parser("remove", help="delete a fetched or imported model from the cache")
    remover.add_argument("name")
    args = parser.parse_args(argv)
    if args.offline:
        vc.set_offline()
    if args.command == "list":
        listing(args.json)
    elif args.command == "fetch":
        for name in args.names:
            print(fetch(name))
    elif args.command == "import":
        print(import_model(args.path, args.name, args.copy))
    elif args.command == "path":
        found = located(args.name)
        if not found:
            vc.fail(f"{args.name}: not here (voice-models fetch {args.name})")
        print(found)
    else:
        found = located(args.name) or vc.find(args.name, "sherpa-onnx")
        cache = vc.cache().resolve()
        if not found or not (found.is_symlink() or cache in found.resolve().parents) or \
                not str(found.absolute()).startswith(str(vc.cache())):
            vc.fail(f"{args.name}: not in the cache {vc.cache()} (shipped and local models are not removed)")
        if found.is_dir() and not found.is_symlink():
            shutil.rmtree(found)
        else:
            found.unlink()
            sidecar = found.with_name(found.name + ".json")
            if sidecar.exists() or sidecar.is_symlink():
                sidecar.unlink()
        say(f"removed {found!s}")
    return 0


if __name__ == "__main__":
    sys.exit(vc.run_cli(main))
