"""transcribe: speech to text, offline. Engines: faster-whisper (default; Whisper base in the toolchain, tiny ...
large-v3, turbo, distil-* fetched once), whisper-cpp (whisper.cpp, ggml models), sherpa (sherpa-onnx folders:
Whisper, Moonshine, SenseVoice, NeMo Parakeet/Canary, Zipformer ...), vosk (Vosk folders), or an OpenAI-compatible
server (--server URL). --model takes a local file or folder, or a name found in $VOICE_MODELS_DIR / the cache.

    transcribe audio.wav                          text on stdout (language detected)
    transcribe -l de -f srt -o talk.srt talk.mp3  subtitles
    transcribe -f json --words a.ogg              segments and word times as JSON
    transcribe -m small -f vtt -o out/ *.m4a      another model; one file per input in out/
    transcribe -e vosk -l de a.wav                another engine
    transcribe --server http://127.0.0.1:8880 a.wav
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import voice_common as vc
import voice_engines as ve

FORMATS = ("txt", "srt", "vtt", "json", "tsv")


def stamp(seconds: float, comma: bool) -> str:
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3600000)
    minutes, millis = divmod(millis, 60000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{',' if comma else '.'}{millis:03d}"


def rendered(result: dict, fmt: str) -> str:
    segments = result["segments"]
    if fmt == "txt":
        return result["text"] + "\n"
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "tsv":
        return "start\tend\ttext\n" + "".join(f"{int(s['start'] * 1000)}\t{int(s['end'] * 1000)}\t{s['text']}\n"
                                              for s in segments)
    if fmt == "srt":
        return "".join(f"{index!s}\n{stamp(s['start'], True)} --> {stamp(s['end'], True)}\n{s['text']}\n\n"
                       for index, s in enumerate(segments, 1))
    return "WEBVTT\n\n" + "".join(f"{stamp(s['start'], False)} --> {stamp(s['end'], False)}\n{s['text']}\n\n"
                                  for s in segments)


def from_server(args, path: str) -> dict:
    model = args.model or (None if args.engine in (None, "faster-whisper") else args.engine)
    data = ve.server_transcription(args.server, path, model, None if args.lang == "auto" else args.lang,
                                   "verbose_json", args.prompt, args.task)
    try:
        answer = json.loads(data)
    except ValueError:
        answer = {"text": data.decode("utf-8", "replace").strip()}
    segments = [{"start": s.get("start", 0.0), "end": s.get("end", 0.0), "text": s.get("text", "").strip()}
                for s in answer.get("segments") or []] or [{"start": 0.0, "end": answer.get("duration", 0.0),
                                                            "text": answer.get("text", "").strip()}]
    return {"file": path, "engine": "server", "model": model or "whisper-1", "language": answer.get("language"),
            "duration": answer.get("duration"), "took": None, "rtf": None, "text": answer.get("text", "").strip(),
            "segments": segments, "server": args.server}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="transcribe", description="Speech to text, offline.")
    parser.add_argument("inputs", nargs="+", help="audio or video files (any format FFmpeg reads); - for stdin")
    parser.add_argument("-e", "--engine", default="faster-whisper", choices=(*ve.STT_ENGINES,))
    parser.add_argument("-m", "--model", help="faster-whisper: base (default), tiny, small, medium, large-v3, turbo, "
                                              "distil-large-v3, a HF repo or folder; whisper-cpp: a size or a ggml "
                                              ".bin; sherpa, vosk: a folder (or its name in the cache)")
    parser.add_argument("-l", "--lang", default="auto", help="de, en, fr ... (default: detected)")
    parser.add_argument("-f", "--format", choices=(*FORMATS, "all"), default="txt")
    parser.add_argument("-o", "--output", help="a file, or a folder (ends in /, or several inputs): NAME.FORMAT")
    parser.add_argument("--task", choices=("transcribe", "translate"), default="transcribe")
    parser.add_argument("--vad", action="store_true", help="skip silence first (Silero VAD)")
    parser.add_argument("--words", action="store_true", help="word times (json carries them)")
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument("--prompt", help="text that came before, or names and terms to expect")
    parser.add_argument("--threads", type=int, default=0, help="CPU threads (0: the engine's default)")
    parser.add_argument("--compute-type", default="int8", help="faster-whisper: int8 (default), float32 ...")
    parser.add_argument("--server", help="an OpenAI-compatible speech server (http://HOST:PORT): it transcribes")
    parser.add_argument("--offline", action="store_true", help="never fetch anything")
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.offline:
        vc.set_offline()
    formats = FORMATS if args.format == "all" else (args.format,)
    many = len(args.inputs) > 1 or len(formats) > 1 or (args.output or "").endswith("/") or \
        bool(args.output and Path(args.output).is_dir())
    if many and args.output:
        Path(args.output).mkdir(parents=True, exist_ok=True)
    for path in args.inputs:
        if args.server:
            result = from_server(args, path)
        else:
            samples = vc.read_audio(path)
            result = {"file": path, **ve.recognize(samples, args.engine, args.model, args.lang, args.task, args.words,
                                                   args.vad, args.beam_size, args.prompt, args.threads,
                                                   args.compute_type)}
        if not args.quiet:
            where = f"server {args.server}" if args.server else \
                f"{result['took']} s (RTF {result['rtf']}), {result['engine']} {result['model']}"
            print(f"transcribe: {path!s}: {result['duration']} s, language {result['language']}, {where!s}",
                  file=sys.stderr)
        for fmt in formats:
            text = rendered(result, fmt)
            if not args.output:
                sys.stdout.write(text if fmt != "json" or len(args.inputs) == 1 else json.dumps(result) + "\n")
            elif many:
                stem = "stdin" if path == "-" else Path(path).stem
                Path(args.output, f"{stem!s}.{fmt!s}").write_text(text, encoding="utf-8")
            else:
                Path(args.output).write_text(text, encoding="utf-8")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(vc.run_cli(main))
