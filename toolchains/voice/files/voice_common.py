"""What say, transcribe, vad, diarize, voice-models and voice-serve share: where the toolchain, the cache and the
local model folders are, finding a model, reading and writing audio."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PREFIX = Path(__file__).resolve().parent.parent  # /opt/toolchains/voice (libexec/..)
MODELS = PREFIX / "models"
PIPER_VOICES = MODELS / "piper"
WHISPER_BASE = MODELS / "whisper" / "faster-whisper-base"
SILERO_VAD = MODELS / "vad" / "silero_vad.onnx"
FFMPEG = PREFIX / "bin" / "ffmpeg"
TORCH = Path("/opt/toolchains/voice-torch")  # the toolchain voice-torch (Chatterbox), when it is attached too
# The voice a language gets when only --lang is given.
DEFAULT_VOICES = {"de": "de_DE-thorsten-medium", "en": "en_US-ljspeech-medium"}

os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def cache() -> Path:
    """The writable model cache: $VOICE_MODELS (the toolchain sets it to ~/.cache/voice-models)."""
    return Path(os.environ.get("VOICE_MODELS") or Path.home() / ".cache" / "voice-models")


def local_dirs() -> list[Path]:
    """$VOICE_MODELS_DIR: folders of the user's own models (a host folder mounted read-only, say), searched before
    the cache - a colon list."""
    return [Path(part).expanduser() for part in os.environ.get("VOICE_MODELS_DIR", "").split(":") if part.strip()]


def hf_hub_cache() -> Path:
    """The standard Hugging Face cache ($HF_HUB_CACHE, $HF_HOME/hub, ~/.cache/huggingface/hub): models already there
    are used without fetching them again."""
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    return Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface") / "hub"


def search_dirs(kind: str) -> list[Path]:
    """Where a model of KIND (piper, sherpa-onnx, whisper, whisper-cpp, vosk, torch) is looked for, in this order:
    each local folder (and its KIND subfolder), the cache's KIND folder, the toolchain's own."""
    found = []
    for folder in local_dirs():
        found += [folder / kind, folder]
    found.append(cache() / kind)
    own = {"piper": PIPER_VOICES, "whisper": MODELS / "whisper", "whisper-cpp": MODELS / "whisper-cpp",
           "vad": MODELS / "vad"}.get(kind)
    if own:
        found.append(own)
    return found


def find(name: str, kind: str, suffixes=("",)) -> Path | None:
    """A model NAME: a path that exists, else NAME (+ a suffix) in search_dirs(KIND)."""
    if not name:
        return None
    path = Path(name).expanduser()
    if path.exists():
        return path
    for folder in search_dirs(kind):
        for suffix in suffixes:
            candidate = folder / (name + suffix)
            if candidate.exists():
                return candidate
    return None


def set_offline() -> None:
    os.environ["VOICE_OFFLINE"] = "1"
    os.environ["HF_HUB_OFFLINE"] = "1"


def offline() -> bool:
    """--offline, VOICE_OFFLINE=1 or HF_HUB_OFFLINE=1: never fetch, use what is here."""
    return any(os.environ.get(name, "") not in ("", "0", "false") for name in ("VOICE_OFFLINE", "HF_HUB_OFFLINE"))


class Failed(Exception):
    """A request that cannot be done: the message says why (voice-serve answers it as an error)."""


def fail(message: str, status: int = 1):
    raise Failed(message)


def run_cli(main, argv=None) -> int:
    """MAIN(argv) with a Failed said in one line on stderr (exit 1)."""
    try:
        return main(argv)
    except Failed as exc:
        print(f"{Path(sys.argv[0]).stem.replace('_', '-')}: {exc!s}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def decode(path: str, rate: int = 16000):
    """The audio of PATH (any format FFmpeg reads: wav, mp3, ogg, flac, m4a, webm, a video's sound ...) as mono
    float32 samples at RATE."""
    import numpy as np
    if not Path(path).is_file():
        fail(f"{path!s}: no such file")
    try:
        from faster_whisper.audio import decode_audio  # PyAV: FFmpeg's decoders, resampled
        return np.asarray(decode_audio(path, sampling_rate=rate), dtype=np.float32)
    except Exception as exc:  # noqa: BLE001 - say what could not be read
        fail(f"{path!s}: cannot read it as audio ({exc!s})")


def read_audio(path: str, rate: int = 16000):
    """decode(), with "-" for standard input."""
    if path != "-":
        return decode(path, rate)
    with tempfile.NamedTemporaryFile(suffix=".audio") as tmp:
        tmp.write(sys.stdin.buffer.read())
        tmp.flush()
        return decode(tmp.name, rate)


def wav_bytes(samples, rate: int) -> bytes:
    import io
    import wave

    import numpy as np
    pcm = (np.clip(np.asarray(samples, dtype=np.float32).reshape(-1), -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def encoded(samples, rate: int, fmt: str) -> bytes:
    """Mono float samples (-1..1) as FMT: wav, pcm (16-bit little-endian), or anything FFmpeg writes (mp3, opus,
    ogg, flac, aac, m4a)."""
    import numpy as np
    fmt = fmt.lower()
    if fmt == "wav":
        return wav_bytes(samples, rate)
    if fmt == "pcm":
        return (np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0) * 32767).astype("<i2").tobytes()
    with tempfile.TemporaryDirectory(prefix="voice-") as tmp:
        source, target = Path(tmp, "audio.wav"), Path(tmp, "audio." + {"aac": "m4a", "opus": "ogg"}.get(fmt, fmt))
        source.write_bytes(wav_bytes(samples, rate))
        extra = ["-c:a", "libopus"] if fmt == "opus" else []
        encode(str(source), str(target), extra)
        return target.read_bytes()


def write_audio(samples, rate: int, output: str) -> None:
    """Samples to OUTPUT, in the format of its extension (WAV without one); "-" writes WAV to stdout."""
    if output == "-":
        sys.stdout.buffer.write(wav_bytes(samples, rate))
        sys.stdout.buffer.flush()
        return
    fmt = Path(output).suffix.lstrip(".").lower() or "wav"
    Path(output).write_bytes(encoded(samples, rate, fmt))


def encode(source: str, output: str, extra=()) -> None:
    ffmpeg = str(FFMPEG) if FFMPEG.exists() else shutil.which("ffmpeg")
    if not ffmpeg:
        fail(f"{output!s}: writing anything but WAV needs ffmpeg")
    done = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", source, *extra,
                           output], capture_output=True, text=True)
    if done.returncode:
        fail(f"{output!s}: ffmpeg could not write it: {done.stderr.strip()[-400:]}")
