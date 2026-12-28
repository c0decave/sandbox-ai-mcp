"""voice-serve: a local OpenAI-compatible speech server on the engines of the toolchain voice (standard library
HTTP; one model of each kind kept loaded). Bound to 127.0.0.1 unless --host says otherwise.

    voice-serve [--port 8880] [--tts piper] [--stt faster-whisper:base]
    POST /v1/audio/speech          {"model": "tts-1" | ENGINE | ENGINE:MODEL, "input": TEXT, "voice": VOICE,
                                    "response_format": "mp3|opus|aac|flac|wav|pcm", "speed": 1.0, "language": "de"}
    POST /v1/audio/transcriptions  multipart: file, model ("whisper-1" | ENGINE | ENGINE:MODEL), language,
                                    response_format (json|text|srt|vtt|verbose_json), prompt
    POST /v1/audio/translations    the same, into English
    GET  /v1/models                the engines and models it can use
    GET  /health
ENGINE:MODEL - piper:de_DE-thorsten-medium, kokoro, kitten, sherpa:FOLDER, chatterbox,
faster-whisper:small, whisper-cpp:base, sherpa:FOLDER, vosk:FOLDER; MODEL may be a path. OpenAI's voice names (alloy,
nova ...) take the default voice of the text's language.
"""

from __future__ import annotations

import argparse
import email.parser
import email.policy
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import voice_common as vc
import voice_engines as ve
import voice_models as vm

OPENAI_TTS = ("tts-1", "tts-1-hd", "gpt-4o-mini-tts", "default", "")
OPENAI_STT = ("whisper-1", "gpt-4o-transcribe", "gpt-4o-mini-transcribe", "default", "")
OPENAI_VOICES = ("alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse",
                 "default")
TYPES = {"mp3": "audio/mpeg", "opus": "audio/ogg", "aac": "audio/aac", "flac": "audio/flac", "wav": "audio/wav",
         "pcm": "audio/L16", "ogg": "audio/ogg"}
MAX_BODY = 200 << 20
SETTINGS = {"tts": "piper", "stt": "faster-whisper:base", "key": None, "threads": 2}
_busy = threading.Semaphore(int(os.environ.get("VOICE_SERVE_JOBS", "2")))


def split(spec: str, kinds) -> tuple[str, str | None]:
    engine, _, model = spec.partition(":")
    if engine not in kinds:  # a bare model or path: the default engine's
        default_engine, _, _ = SETTINGS["tts" if kinds is not ve.STT_ENGINES else "stt"].partition(":")
        return default_engine, spec
    return engine, model or None


def speech(request: dict) -> tuple[bytes, str]:
    text = str(request.get("input") or "").strip()
    if not text:
        vc.fail("input: no text")
    spec = str(request.get("model") or "")
    spec = SETTINGS["tts"] if spec in OPENAI_TTS else spec
    engine, model = split(spec, (*ve.TTS_ENGINES, *ve.torch_engines()))
    voice = request.get("voice")
    voice = None if voice in OPENAI_VOICES else voice
    fmt = str(request.get("response_format") or "mp3").lower()
    if fmt not in TYPES:
        vc.fail(f"response_format {fmt!s}: one of {', '.join(TYPES)}")
    samples, rate, facts = ve.synthesize(text, engine, model, voice, request.get("language"),
                                         float(request.get("speed") or 1.0), request.get("speaker"), 0.0,
                                         SETTINGS["threads"], request.get("reference"))
    log(f"speech {facts['engine']} {facts['voice']}: {facts['seconds']} s in {facts['took']} s")
    return vc.encoded(samples, rate, fmt), TYPES[fmt]


def transcription(fields: dict, upload: bytes, task: str) -> tuple[bytes, str]:
    spec = fields.get("model", "")
    spec = SETTINGS["stt"] if spec in OPENAI_STT else spec
    engine, model = split(spec, ve.STT_ENGINES)
    with tempfile.NamedTemporaryFile(suffix="-" + Path(fields.get("filename") or "audio").name) as tmp:
        tmp.write(upload)
        tmp.flush()
        samples = vc.decode(tmp.name)
    result = ve.recognize(samples, engine, model, fields.get("language") or None, task,
                          fields.get("timestamp_granularities[]") == "word", False, 5, fields.get("prompt"))
    log(f"transcription {result['engine']} {result['model']}: {result['duration']} s in {result['took']} s")
    fmt = fields.get("response_format") or "json"
    if fmt == "text":
        return (result["text"] + "\n").encode(), "text/plain; charset=utf-8"
    if fmt in ("srt", "vtt"):
        import transcribe
        return transcribe.rendered(result, fmt).encode(), "text/plain; charset=utf-8"
    if fmt == "verbose_json":
        body = {"task": task, "language": result["language"], "duration": result["duration"], "text": result["text"],
                "segments": [{"id": index, **segment} for index, segment in enumerate(result["segments"])],
                "engine": result["engine"], "model": result["model"]}
        return json.dumps(body, ensure_ascii=False).encode(), "application/json"
    return json.dumps({"text": result["text"]}, ensure_ascii=False).encode(), "application/json"


def models() -> dict:
    data = [{"id": "tts-1", "object": "model", "owned_by": "voice", "default": SETTINGS["tts"]},
            {"id": "whisper-1", "object": "model", "owned_by": "voice", "default": SETTINGS["stt"]}]
    data += [{"id": engine, "object": "model", "owned_by": "voice", "kind": "tts"}
             for engine in (*ve.TTS_ENGINES, *ve.torch_engines())]
    data += [{"id": engine, "object": "model", "owned_by": "voice", "kind": "stt"} for engine in ve.STT_ENGINES
             if engine not in {item["id"] for item in data}]  # sherpa does both: listed once
    for item in vm.entries():
        engine = {"piper": "piper", "whisper": "faster-whisper", "whisper-cpp": "whisper-cpp", "vosk": "vosk",
                  "sherpa-onnx": "sherpa"}.get(item["kind"])
        if engine and (engine != "sherpa" or Path(item["path"]).is_dir()):
            data.append({"id": f"{engine!s}:{item['name']}", "object": "model", "owned_by": item["where"],
                         "path": item["path"]})
    return {"object": "list", "data": data}


def log(message: str) -> None:
    print(f"voice-serve {time.strftime('%H:%M:%S')} {message!s}", file=sys.stderr, flush=True)


def form(content_type: str, body: bytes) -> tuple[dict, bytes]:
    """The fields and the uploaded file of a multipart/form-data body."""
    message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body)
    fields, upload = {}, b""
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if part.get_filename() is not None or name == "file":
            upload = part.get_payload(decode=True) or b""
            fields["filename"] = part.get_filename() or "audio"
        elif name:
            fields[name] = part.get_content().strip() if part.get_content_maintype() == "text" else \
                (part.get_payload(decode=True) or b"").decode("utf-8", "replace").strip()
    return fields, upload


class Handler(BaseHTTPRequestHandler):
    server_version = "voice-serve"

    def log_message(self, fmt, *args):  # noqa: D102 - quiet: log() says what was done
        pass

    def answer(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, status: int, message: str) -> None:
        self.answer(status, json.dumps({"error": {"message": message, "type": "invalid_request_error"}}).encode())

    def allowed(self) -> bool:
        if SETTINGS["key"] and self.headers.get("Authorization", "") != f"Bearer {SETTINGS['key']}":
            self.error(401, "a key is needed (Authorization: Bearer KEY)")
            return False
        return True

    def do_GET(self):  # noqa: N802 - http.server's name
        if not self.allowed():
            return
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            self.answer(200, json.dumps(models()).encode())
        elif self.path.rstrip("/") in ("/health", ""):
            self.answer(200, b'{"status": "ok"}')
        else:
            self.error(404, f"no {self.path}")

    def do_POST(self):  # noqa: N802
        if not self.allowed():
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self.error(413, "the body is larger than 200 MiB")
            return
        body = self.rfile.read(length)
        path = self.path.split("?")[0].rstrip("/")
        try:
            with _busy:
                if path in ("/v1/audio/speech", "/audio/speech"):
                    data, content_type = speech(json.loads(body or b"{}"))
                elif path in ("/v1/audio/transcriptions", "/v1/audio/translations", "/audio/transcriptions"):
                    fields, upload = form(self.headers.get("Content-Type", ""), body)
                    if not upload:
                        raise vc.Failed("file: no audio uploaded")
                    data, content_type = transcription(fields, upload,
                                                       "translate" if path.endswith("translations") else "transcribe")
                else:
                    self.error(404, f"no {self.path}")
                    return
        except vc.Failed as exc:
            self.error(400, str(exc))
            return
        except (ValueError, KeyError) as exc:
            self.error(400, f"bad request: {exc!s}")
            return
        except Exception as exc:  # noqa: BLE001 - the server stays up; the client hears why
            self.error(500, f"{type(exc).__name__}: {exc!s}")
            return
        self.answer(200, data, content_type)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="voice-serve", description="An OpenAI-compatible local speech server.")
    parser.add_argument("--host", default="127.0.0.1", help="the address to listen on (default 127.0.0.1: only this "
                                                            "sandbox; 0.0.0.0 for others, with --key)")
    parser.add_argument("--port", type=int, default=8880)
    parser.add_argument("--tts", default="piper", help="the default for model tts-1: ENGINE[:MODEL]")
    parser.add_argument("--stt", default="faster-whisper:base", help="the default for model whisper-1: ENGINE[:MODEL]")
    parser.add_argument("--key", default=os.environ.get("VOICE_SERVE_KEY"), help="require Authorization: Bearer KEY")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--offline", action="store_true", help="never fetch a model")
    parser.add_argument("--preload", action="store_true", help="load the default models at the start")
    args = parser.parse_args(argv)
    if args.offline:
        vc.set_offline()
    SETTINGS.update(tts=args.tts, stt=args.stt, key=args.key, threads=args.threads)
    if args.preload:
        speech({"input": "Hallo.", "response_format": "wav"})
        transcription({"model": ""}, vc.wav_bytes(__import__("numpy").zeros(16000, "float32"), 16000), "transcribe")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    log(f"listening on http://{args.host}:{args.port} (tts {args.tts}, stt {args.stt}); OpenAI clients: "
        f"base_url=http://{args.host}:{args.port}/v1")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(vc.run_cli(main))
