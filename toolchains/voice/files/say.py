"""say: text to speech, offline. Engines: piper (German Thorsten and US English LJSpeech in the toolchain, any Piper
voice after `voice-models fetch piper:NAME` or your own .onnx), kokoro and kitten (English, `voice-models fetch
kokoro-en` / `kitten-en`), sherpa (a sherpa-onnx TTS folder), chatterbox and chatterbox-turbo (the toolchain
voice-torch, when attached: cloning with --ref, 23 languages), or an OpenAI-compatible speech server (--server URL).

    say [-l de|en|LANG] [-v VOICE] [-o OUT.wav|.mp3|.ogg|.opus|.flac|.m4a|-] [--speed 1.0] TEXT ...
    say --model ~/models/my-voice.onnx "Text"          a local model (a Piper voice of your own, a folder ...)
    say --server http://127.0.0.1:8880 -o a.mp3 "Hi"   a speech server
    say --list
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import voice_common as vc
import voice_engines as ve


def list_voices() -> None:
    for name, path in ve.piper_voices().items():
        default = [code for code, voice in vc.DEFAULT_VOICES.items() if voice == name]
        print(f"piper   {name:36s} {path!s}" + (f"  (default for -l {default[0]})" if default else ""))
    for engine, folder in (("kokoro", ve.KOKORO), ("kitten", ve.KITTEN)):
        found = ve.sherpa_folder(folder)
        if found:
            voices = ", ".join(ve.KOKORO_VOICES) if engine == "kokoro" else "--speaker 0-7"
            print(f"{engine:7s} {folder:36s} {found!s}  ({voices!s})")
        else:
            print(f"{engine:7s} not here: voice-models fetch {engine!s}-en")
    for engine in ve.torch_engines():
        print(f"{engine:7s} (voice-torch; weights on first use)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="say", description="Text to speech, offline.")
    parser.add_argument("text", nargs="*", help="what to say (else -f FILE, else standard input)")
    parser.add_argument("-f", "--file", help="read the text from FILE")
    parser.add_argument("-o", "--output", default="say.wav",
                        help="WAV, or MP3/OGG/OPUS/FLAC/M4A by the extension (FFmpeg); - for WAV on stdout")
    parser.add_argument("-l", "--lang", help="de, en, en_GB, fr ... (default: guessed from the text, de or en)")
    parser.add_argument("-v", "--voice", help="a Piper voice name, a Kokoro voice (af_bella ...), or what the "
                                              "engine or server calls a voice")
    parser.add_argument("-m", "--model", help="a local model: Piper .onnx (+ .onnx.json), a sherpa-onnx folder, a "
                                              "Chatterbox checkpoint folder; or a name in $VOICE_MODELS_DIR or the cache")
    parser.add_argument("-e", "--engine", default="auto",
                        help="auto, piper, kokoro, kitten, sherpa, chatterbox, chatterbox-turbo (voice-torch)")
    parser.add_argument("--ref", help="a reference recording to clone the voice of (engines that can: chatterbox)")
    parser.add_argument("--server", help="an OpenAI-compatible speech server (http://HOST:PORT): it speaks")
    parser.add_argument("--speed", type=float, default=1.0, help="1.0 normal, 1.2 faster, 0.8 slower")
    parser.add_argument("--speaker", type=int, help="speaker id of a voice with several")
    parser.add_argument("--pause", type=float, default=0.0, help="seconds of silence after each sentence (piper)")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--offline", action="store_true", help="never fetch anything")
    parser.add_argument("--list", action="store_true", help="the voices here, then exit")
    parser.add_argument("--json", action="store_true", help="print what was made as JSON (stdout)")
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.offline:
        vc.set_offline()
    if args.list:
        list_voices()
        return 0
    if args.speed <= 0:
        vc.fail("--speed must be above 0")
    if args.text:
        text = " ".join(args.text)
    elif args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    else:
        text = sys.stdin.read()
    text = text.strip()
    if not text:
        vc.fail("nothing to say (give TEXT, -f FILE or standard input)")
    if args.server:
        fmt = "wav" if args.output == "-" else (Path(args.output).suffix.lstrip(".").lower() or "wav")
        engine_model = args.model or (None if args.engine == "auto" else args.engine)
        data = ve.server_speech(args.server, text, engine_model, args.voice, fmt, args.speed, args.lang)
        if args.output == "-":
            sys.stdout.buffer.write(data)
        else:
            Path(args.output).write_bytes(data)
        facts = {"output": args.output, "server": args.server, "bytes": len(data)}
    else:
        samples, rate, facts = ve.synthesize(text, args.engine, args.model, args.voice, args.lang, args.speed,
                                             args.speaker, args.pause, args.threads, args.ref)
        vc.write_audio(samples, rate, args.output)
        facts = {"output": args.output, **facts}
    if args.json:
        print(json.dumps(facts))
    elif not args.quiet:
        if args.server:
            print(f"say: {facts['bytes']} bytes from {args.server} -> {args.output}", file=sys.stderr)
        else:
            print(f"say: {facts['seconds']} s of speech ({facts['engine']} {facts['voice']}, {facts['sample_rate']} "
                  f"Hz) in {facts['took']} s (RTF {facts['rtf']}) -> {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(vc.run_cli(main))
