"""The speech engines of the toolchain voice behind one interface: say, transcribe and voice-serve use it.

Text to speech: synthesize(text, engine, model, voice, lang, speed, ...) -> (float32 samples, rate, facts)
    piper       Piper voices (piper_tts, espeak-ng inside: any language Piper has a voice for)
    kokoro      Kokoro (sherpa-onnx; English with sherpa-onnx's lexicon)
    kitten      KittenTTS (sherpa-onnx; English)
    sherpa      any other sherpa-onnx TTS model folder (VITS, Matcha, MeloTTS ...)
    chatterbox  ... the PyTorch engines of the toolchain voice-torch, when it is attached (its voice-torch-tts)
    server      an OpenAI-compatible speech server (--server URL)
Speech to text: recognize(samples16k, engine, model, lang, ...) -> {"language", "segments", "text"}
    faster-whisper  Whisper on CTranslate2 (base in the toolchain; tiny ... large-v3, turbo, distil-*, local folders)
    whisper-cpp     whisper.cpp (pywhispercpp; ggml files: base fetched on demand, or your own)
    sherpa          a sherpa-onnx ASR folder: Whisper, Moonshine, SenseVoice, NeMo Parakeet/Canary, Zipformer ...
    vosk            Vosk (Kaldi) model folders
    server          an OpenAI-compatible server
Every engine takes a local model (a path, or a name found in $VOICE_MODELS_DIR, the cache or the HF cache).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import voice_common as vc

TTS_ENGINES = ("piper", "kokoro", "kitten", "sherpa")
STT_ENGINES = ("faster-whisper", "whisper-cpp", "sherpa", "vosk")
# Kokoro v0.19 (sherpa-onnx's kokoro-int8-en-v0_19): its voices in the order of voices.bin.
KOKORO = "kokoro-int8-en-v0_19"
KOKORO_VOICES = ("af", "af_bella", "af_nicole", "af_sarah", "af_sky", "am_adam", "am_michael", "bf_emma",
                 "bf_isabella", "bm_george", "bm_lewis")
KITTEN = "kitten-nano-en-v0_8-int8"
GERMAN = re.compile(r"[äöüßÄÖÜ]|\b(der|die|das|und|ist|nicht|ich|wir|sie|ein|eine|mit|auf|für|guten|bitte|"
                    r"danke|heute|morgen|hallo|wie|geht|es)\b", re.IGNORECASE)
_loaded: dict = {}
_lock = threading.Lock()


def guess_language(text: str) -> str:
    return "de" if GERMAN.search(text) else "en"


def loaded(key, make):
    """One instance of a model per process (voice-serve answers many requests with it)."""
    with _lock:
        if key not in _loaded:
            _loaded[key] = make()
        return _loaded[key]


# --- the toolchain voice-torch: its voice-torch-tts ---------------------------------------------------------------


_TORCH_ENGINES: list[list[str]] = []


def torch_engines() -> list[str]:
    """The engines voice-torch-tts runs (its --engines); asked once a process."""
    if not _TORCH_ENGINES:
        runner = vc.TORCH / "bin" / "voice-torch-tts"
        done = subprocess.run([str(runner), "--engines"], capture_output=True, text=True, timeout=120) \
            if runner.exists() else None
        _TORCH_ENGINES.append(done.stdout.split() if done and done.returncode == 0 else [])
    return _TORCH_ENGINES[0]


def torch_synthesize(engine, text, model, voice, lang, speed, reference):
    runner = vc.TORCH / "bin" / "voice-torch-tts"
    if not runner.exists():
        vc.fail(f"engine {engine!s}: it is in the toolchain voice-torch, which is not attached here "
                "(sandbox-ai toolchain attach RUN voice-torch, or start with --toolchain voice-torch)")
    with tempfile.TemporaryDirectory(prefix="voice-torch-") as tmp:
        out = Path(tmp, "out.wav")
        command = [str(runner), "--engine", engine, "--lang", lang, "--speed", str(speed), "-o", str(out)]
        command += ["--model", str(model)] if model else []
        command += ["--voice", voice] if voice else []
        command += ["--ref", str(reference)] if reference else []
        done = subprocess.run([*command, "--", text], capture_output=True, text=True)
        if done.returncode or not out.exists():
            vc.fail(f"engine {engine!s}: {done.stderr.strip()[-600:] or 'no audio'}")
        import soundfile as sf
        samples, rate = sf.read(str(out), dtype="float32", always_2d=False)
        return samples, rate


# --- text to speech -------------------------------------------------------------------------------------------


def piper_voices() -> dict:
    """{name: path of its .onnx}: the toolchain's, the cache's, then the local folders' (the later wins)."""
    found = {}
    for folder in reversed(vc.search_dirs("piper")):
        if folder.is_dir():
            for model in sorted(folder.glob("*.onnx")):
                if model.with_name(model.name + ".json").is_file():
                    found[model.stem] = model
    return found


def sherpa_folder(name: str) -> Path | None:
    return vc.find(name, "sherpa-onnx")


def sherpa_tts_kind(folder: Path) -> str:
    names = " ".join(path.name for path in folder.iterdir()).lower()
    if (folder / "voices.bin").exists():
        return "kitten" if "kitten" in folder.name.lower() else "kokoro"
    if "vocos" in names or "hifigan" in names or "vocoder" in names:
        return "matcha"
    return "vits"


def choose_tts(engine, model, voice, lang, text):
    """(engine, model path or None, voice) for what was asked."""
    if engine in (None, "", "auto"):
        engine = None
        if model:
            path = vc.find(str(model), "piper", ("", ".onnx")) or vc.find(str(model), "sherpa-onnx")
            if path and path.is_file() and path.suffix == ".onnx":
                engine = "piper"
            elif path and path.is_dir():
                engine = sherpa_tts_kind(path) if any(path.glob("*.onnx")) else None
            if not engine:
                vc.fail(f"model {model!s}: no Piper voice (.onnx + .onnx.json) or sherpa-onnx folder there; give "
                        "--engine for another engine's model")
        elif voice in KOKORO_VOICES:
            engine = "kokoro"
        else:
            engine = "piper"
    if engine == "piper":
        if model:
            path = vc.find(str(model), "piper", ("", ".onnx"))
            if not path or path.suffix != ".onnx" or not path.with_name(path.name + ".json").is_file():
                vc.fail(f"model {model!s}: a Piper voice is NAME.onnx with NAME.onnx.json beside it")
            return "piper", path, voice
        voices = piper_voices()
        if voice and voice not in ("default",) and voice in voices:
            return "piper", voices[voice], voice
        if voice and voice not in ("default",) and Path(voice).suffix == ".onnx" and Path(voice).is_file():
            return "piper", Path(voice), None
        language = (lang or guess_language(text)).lower().replace("-", "_")
        family = language.split("_")[0]
        default = vc.DEFAULT_VOICES.get(family)
        if default in voices and (language == family or default.lower().startswith(language)):
            return "piper", voices[default], None
        for name, path in voices.items():
            if name.lower().startswith(language) or name.lower().startswith(family + "_"):
                return "piper", path, None
        if voice and voice != "default":
            vc.fail(f"no Piper voice {voice!s}: voice-models fetch piper:{voice!s} (names: "
                    "https://huggingface.co/rhasspy/piper-voices), or --model PATH")
        vc.fail(f"no voice for {language!s}: voice-models fetch piper:VOICE (fr_FR-siwis-medium ...), or --model PATH")
    if engine in ("kokoro", "kitten", "sherpa", "vits", "matcha"):
        default = {"kokoro": KOKORO, "kitten": KITTEN}.get(engine)
        folder = sherpa_folder(str(model or default or ""))
        if not folder or not folder.is_dir():
            what = f"voice-models fetch {engine!s}-en" if default else "voice-models fetch sherpa:tts-models/NAME"
            vc.fail(f"engine {engine!s}: no model {model or default} here - {what!s}, or --model FOLDER")
        return ("sherpa" if engine == "sherpa" else engine), folder, voice
    return engine, model, voice


def lexicon_for(folder: Path) -> str:
    own = sorted(folder.glob("lexicon*.txt"))
    if own:
        return ",".join(str(path) for path in own)
    shared = vc.find("lexicon-en-us.txt", "sherpa-onnx")
    return str(shared) if shared else ""


def rules_for(folder: Path) -> str:
    own = sorted(folder.glob("*.fst"))
    if own:
        return ",".join(str(path) for path in own)
    shared = vc.find("english-tn/english_tn.fst", "sherpa-onnx")
    return str(shared) if shared else ""


def sherpa_tts(kind: str, folder: Path, threads: int):
    import sherpa_onnx

    def pick(patterns):
        for pattern in patterns:
            found = sorted(folder.glob(pattern))
            if found:
                return str(found[0])
        return ""
    model = sherpa_onnx.OfflineTtsModelConfig(num_threads=threads, provider="cpu")
    tokens, lexicon = str(folder / "tokens.txt"), lexicon_for(folder)
    if kind == "kokoro":
        model.kokoro = sherpa_onnx.OfflineTtsKokoroModelConfig(
            model=pick(["model.int8.onnx", "model*.onnx", "*.onnx"]), voices=str(folder / "voices.bin"),
            tokens=tokens, lexicon=lexicon)
    elif kind == "kitten":
        model.kitten = sherpa_onnx.OfflineTtsKittenModelConfig(
            model=pick(["model*.onnx", "*.onnx"]), voices=str(folder / "voices.bin"), tokens=tokens, lexicon=lexicon)
    elif kind == "matcha":
        model.matcha = sherpa_onnx.OfflineTtsMatchaModelConfig(
            acoustic_model=pick(["model-steps-3.onnx", "model*.onnx"]), vocoder=pick(["*vocos*.onnx", "*hifigan*.onnx",
                                                                                      "*vocoder*.onnx"]),
            tokens=tokens, lexicon=lexicon)
    else:
        model.vits = sherpa_onnx.OfflineTtsVitsModelConfig(model=pick(["*.int8.onnx", "model*.onnx", "*.onnx"]),
                                                           tokens=tokens, lexicon=lexicon)
    config = sherpa_onnx.OfflineTtsConfig(model=model, rule_fsts=rules_for(folder), max_num_sentences=1)
    if not config.validate():
        vc.fail(f"{folder!s}: not a complete sherpa-onnx {kind!s} model (tokens.txt, the .onnx, a lexicon?)")
    return sherpa_onnx.OfflineTts(config)


def synthesize(text, engine=None, model=None, voice=None, lang=None, speed=1.0, speaker=None, pause=0.0,
               threads=2, reference=None):
    """(float32 samples, sample rate, facts) of TEXT."""
    import numpy as np
    engine, model, voice = choose_tts(engine, model, voice, lang, text)
    started = time.monotonic()
    if engine == "piper":
        from piper_tts import PiperVoice, SynthesisConfig
        piper = loaded(("piper", str(model)), lambda: PiperVoice.load(model))
        chunks = list(piper.synthesize(text, syn_config=SynthesisConfig(speaker_id=speaker, length_scale=1.0 / speed)))
        rate = chunks[0].sample_rate if chunks else piper.config.sample_rate
        gap = np.zeros(int(rate * pause), dtype=np.float32)
        parts = []
        for index, chunk in enumerate(chunks):
            parts += [gap] if index and len(gap) else []
            parts.append(np.asarray(chunk.audio_float_array, dtype=np.float32).reshape(-1))
        samples = np.concatenate(parts) if parts else np.zeros(0, np.float32)
        name = Path(model).stem
    elif engine in ("kokoro", "kitten", "sherpa"):
        kind = sherpa_tts_kind(model) if engine == "sherpa" else engine
        tts = loaded(("sherpa-tts", str(model), threads), lambda: sherpa_tts(kind, model, threads))
        sid = speaker or 0
        if engine == "kokoro" and voice in KOKORO_VOICES:
            sid = KOKORO_VOICES.index(voice)
        generation = __import__("sherpa_onnx").GenerationConfig()
        generation.sid = int(sid)
        generation.speed = speed
        generation.silence_scale = 0.2
        audio = tts.generate(text, generation)
        samples, rate = np.asarray(audio.samples, dtype=np.float32), audio.sample_rate
        name = f"{model.name}#{sid!s}"
    else:
        samples, rate = torch_synthesize(engine, text, model, voice, lang or guess_language(text), speed, reference)
        name = str(model or voice or "default")
    took = time.monotonic() - started
    if not len(samples):
        vc.fail("the engine made no audio of this text")
    seconds = len(samples) / rate
    return samples, rate, {"engine": engine, "voice": name, "sample_rate": rate, "seconds": round(seconds, 2),
                           "took": round(took, 2), "rtf": round(took / seconds, 3)}


# --- speech to text -------------------------------------------------------------------------------------------


def whisper_location(name):
    """The folder of a faster-whisper model NAME: a folder given, the toolchain's base, a local folder, the cache, the
    standard HF cache - fetched once into the cache unless offline."""
    name = str(name or "base")
    if name in ("base", "whisper-base", "faster-whisper-base", "whisper-1"):
        return str(vc.WHISPER_BASE)
    found = vc.find(name, "whisper", ("", f"/faster-whisper-{name!s}")) or \
        vc.find(f"faster-whisper-{name!s}", "whisper")
    if found and found.is_dir():
        return str(found)
    from faster_whisper.utils import download_model
    for cache_dir in (str(vc.cache() / "whisper"), None):  # ours, then the standard HF cache
        try:
            return download_model(name, cache_dir=cache_dir, local_files_only=True)
        except Exception:  # noqa: BLE001 - not there
            pass
    if vc.offline():
        vc.fail(f"Whisper {name!s}: not here, and offline (the toolchain has base)")
    print(f"voice: fetching Whisper {name!s} into {vc.cache() / 'whisper'} (once)", file=sys.stderr)
    try:
        return download_model(name, cache_dir=str(vc.cache() / "whisper"))
    except Exception as exc:  # noqa: BLE001 - say why
        vc.fail(f"Whisper {name!s}: could not fetch it ({exc!s}); the toolchain has base")


def ggml_location(name):
    """A whisper.cpp ggml model: a file given, ggml-NAME.bin in a local folder or the cache, else fetched from
    huggingface.co/ggerganov/whisper.cpp into the cache (unless offline)."""
    name = str(name or "base")
    found = vc.find(name, "whisper-cpp", ("", ".bin")) or vc.find(f"ggml-{name!s}", "whisper-cpp", (".bin",))
    if not found and name == "base":  # the toolchain's: base, quantized (q5_1)
        found = vc.find("ggml-base-q5_1.bin", "whisper-cpp")
    if found and found.is_file():
        return found
    if vc.offline() or "/" in name:
        vc.fail(f"whisper.cpp model {name!s}: not here (a ggml .bin file, or a size: base, small ...)")
    import voice_models
    return voice_models.fetch(f"whisper-cpp:{name!s}")


def sherpa_asr(folder: Path, lang, task, threads):
    import sherpa_onnx
    files = {path.name: path for path in folder.glob("*.onnx")}

    def pick(*words, required=True):
        for prefer_int8 in (True, False):
            for file, path in sorted(files.items()):
                if all(word in file for word in words) and (".int8." in file) == prefer_int8:
                    return str(path)
        if required:
            vc.fail(f"{folder!s}: no *{'*'.join(words)}*.onnx")
        return ""
    tokens = sorted(folder.glob("*tokens.txt"))
    tokens = str(tokens[0]) if tokens else ""
    name = folder.name.lower()
    common = {"num_threads": threads, "provider": "cpu"}
    if "whisper" in name:
        return sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=pick("encoder"), decoder=pick("decoder"), tokens=tokens, language=lang or "", task=task, **common)
    if "moonshine" in name:
        return sherpa_onnx.OfflineRecognizer.from_moonshine(
            preprocessor=pick("preprocess"), encoder=pick("encode"), uncached_decoder=pick("uncached"),
            cached_decoder=pick("cached_decode"), tokens=tokens, **common)
    if "sense" in name:
        return sherpa_onnx.OfflineRecognizer.from_sense_voice(model=pick("model"), tokens=tokens,
                                                              language=lang or "auto", use_itn=True, **common)
    if "canary" in name:
        return sherpa_onnx.OfflineRecognizer.from_nemo_canary(
            encoder=pick("encoder"), decoder=pick("decoder"), tokens=tokens, src_lang=lang or "en",
            tgt_lang=("en" if task == "translate" else lang or "en"), **common)
    if any("joiner" in file for file in files):
        return sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=pick("encoder"), decoder=pick("decoder"), joiner=pick("joiner"), tokens=tokens,
            model_type="nemo_transducer" if ("nemo" in name or "parakeet" in name) else "", **common)
    if "nemo" in name or "parakeet" in name:
        return sherpa_onnx.OfflineRecognizer.from_nemo_ctc(model=pick("model"), tokens=tokens, **common)
    if "paraformer" in name:
        return sherpa_onnx.OfflineRecognizer.from_paraformer(paraformer=pick("model"), tokens=tokens, **common)
    vc.fail(f"{folder!s}: which sherpa-onnx model this is shows in its folder name (whisper, moonshine, sense-voice, "
            "canary, parakeet/nemo, zipformer, paraformer)")


def speech_spans(samples, rate=16000, longest=28.0):
    """[(start, end)] in samples of the speech in SAMPLES (Silero VAD), each at most LONGEST seconds."""
    import sherpa_onnx
    config = sherpa_onnx.VadModelConfig()
    config.silero_vad.model = str(vc.SILERO_VAD)
    config.silero_vad.min_silence_duration = 0.3
    config.silero_vad.max_speech_duration = longest
    config.sample_rate = rate
    detector = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=len(samples) / rate + 2)
    window, spans = config.silero_vad.window_size, []
    for offset in range(0, len(samples), window):
        detector.accept_waveform(samples[offset:offset + window])
        while not detector.empty():
            spans.append((detector.front.start, detector.front.start + len(detector.front.samples)))
            detector.pop()
    detector.flush()
    while not detector.empty():
        spans.append((detector.front.start, detector.front.start + len(detector.front.samples)))
        detector.pop()
    return spans


def recognize(samples, engine=None, model=None, lang=None, task="transcribe", words=False, vad=False, beam_size=5,
              prompt=None, threads=0, compute_type="int8"):
    """{"engine", "model", "language", "segments": [{"start", "end", "text"[, "words"]}], "text", "took"} of 16 kHz
    mono float32 SAMPLES."""
    import numpy as np
    engine = engine or "faster-whisper"
    lang = None if lang in (None, "", "auto") else lang
    started = time.monotonic()
    language, segments = lang, []
    if engine == "faster-whisper":
        from faster_whisper import WhisperModel
        location = whisper_location(model)
        whisper = loaded(("faster-whisper", location, threads, compute_type),
                         lambda: WhisperModel(location, device="cpu", compute_type=compute_type, cpu_threads=threads,
                                              local_files_only=True))
        found, info = whisper.transcribe(samples, language=lang, task=task, beam_size=beam_size, vad_filter=vad,
                                         word_timestamps=words, initial_prompt=prompt,
                                         condition_on_previous_text=False)
        for segment in found:
            item = {"start": round(segment.start, 3), "end": round(segment.end, 3), "text": segment.text.strip()}
            if words and segment.words:
                item["words"] = [{"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word.strip(),
                                  "probability": round(w.probability, 3)} for w in segment.words]
            segments.append(item)
        language = info.language
        model = model or "base"
    elif engine == "whisper-cpp":
        from pywhispercpp.model import Model
        path = ggml_location(model)
        count = threads or min(8, os.cpu_count() or 4)  # more threads than that only wait on each other
        whisper = loaded(("whisper-cpp", str(path), count),
                         lambda: Model(str(path), n_threads=count, print_progress=False, print_realtime=False,
                                       redirect_whispercpp_logs_to=None))
        language = lang or whisper.auto_detect_language(samples)[0][0]
        found = whisper.transcribe(samples, language=language, translate=(task == "translate"),
                                   initial_prompt=prompt or "")
        segments = [{"start": round(s.t0 / 100, 3), "end": round(s.t1 / 100, 3), "text": s.text.strip()}
                    for s in found if s.text.strip()]
        model = path.name
    elif engine == "sherpa":
        folder = vc.find(str(model or ""), "sherpa-onnx")
        if not folder or not folder.is_dir():
            vc.fail(f"engine sherpa: no model folder {model or '(none given)'} - voice-models fetch "
                    "sherpa:asr-models/NAME.tar.bz2, or --model FOLDER")
        recognizer = loaded(("sherpa-asr", str(folder), lang, task, threads),
                            lambda: sherpa_asr(folder, lang, task, threads or 2))
        for start, end in (speech_spans(samples) if len(samples) > 16000 * 28 or vad else [(0, len(samples))]):
            stream = recognizer.create_stream()
            stream.accept_waveform(16000, samples[start:end])
            recognizer.decode_stream(stream)
            text = stream.result.text.strip()
            if text:
                segments.append({"start": round(start / 16000, 3), "end": round(end / 16000, 3), "text": text})
            language = language or (getattr(stream.result, "lang", "") or "").strip("<|>") or None
        model = folder.name
    elif engine == "vosk":
        import vosk
        vosk.SetLogLevel(-1)
        folder = vc.find(str(model or ""), "vosk")
        if not folder and not model:
            for name in (f"vosk-model-small-{'de-0.15' if lang == 'de' else 'en-us-0.15'}",):
                folder = vc.find(name, "vosk")
        if not folder or not folder.is_dir():
            vc.fail(f"engine vosk: no model {model or ''} here - voice-models fetch vosk:vosk-model-small-de-0.15 "
                    "(or -en-us-0.15), or --model FOLDER")
        kaldi = loaded(("vosk", str(folder)), lambda: vosk.Model(str(folder)))
        recognizer = vosk.KaldiRecognizer(kaldi, 16000)
        recognizer.SetWords(True)
        pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        results = []
        for offset in range(0, len(pcm), 8000):
            if recognizer.AcceptWaveform(pcm[offset:offset + 8000]):
                results.append(json.loads(recognizer.Result()))
        results.append(json.loads(recognizer.FinalResult()))
        for result in results:
            found = result.get("result") or []
            if result.get("text"):
                item = {"start": round(found[0]["start"], 3) if found else 0.0,
                        "end": round(found[-1]["end"], 3) if found else 0.0, "text": result["text"]}
                if words:
                    item["words"] = [{"start": w["start"], "end": w["end"], "word": w["word"],
                                      "probability": round(w.get("conf", 1.0), 3)} for w in found]
                segments.append(item)
        model = folder.name
    else:
        vc.fail(f"no speech-to-text engine {engine!s}: {', '.join(STT_ENGINES)} (or --server URL)")
    took = time.monotonic() - started
    seconds = len(samples) / 16000
    return {"engine": engine, "model": str(model), "language": language, "duration": round(seconds, 2),
            "took": round(took, 2), "rtf": round(took / seconds, 3) if seconds else None,
            "text": " ".join(s["text"] for s in segments).strip(), "segments": segments}


# --- an OpenAI-compatible speech server elsewhere ------------------------------------------------------------------


def _post(url, body, content_type, timeout=600):
    request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": content_type})
    key = os.environ.get("VOICE_SERVER_KEY")
    if key:
        request.add_header("Authorization", f"Bearer {key!s}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:  # noqa: S310 - the URL the user gave
            return answer.read(), answer.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        vc.fail(f"{url!s}: HTTP {exc.code!s} {exc.read()[:400].decode('utf-8', 'replace')}")
    except OSError as exc:
        vc.fail(f"{url!s}: {getattr(exc, 'reason', None) or exc} (a port of the host needs sandbox-ai's "
                "--allow-host-port PORT, or the mode open)")


def server_speech(server, text, model=None, voice=None, fmt="wav", speed=1.0, lang=None) -> bytes:
    body = {"model": model or "tts-1", "input": text, "voice": voice or "default", "response_format": fmt,
            "speed": speed}
    if lang:
        body["language"] = lang
    data, _ = _post(server.rstrip("/") + "/v1/audio/speech", json.dumps(body).encode(), "application/json")
    return data


def multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary!s}\r\nContent-Disposition: form-data; name="{name!s}"\r\n\r\n{value!s}\r\n'.encode())
    for name, (filename, data) in files.items():
        parts.append(f'--{boundary!s}\r\nContent-Disposition: form-data; name="{name!s}"; filename="{filename!s}"\r\n'
                     f"Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n")
    parts.append(f"--{boundary!s}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary!s}"


def server_transcription(server, path, model=None, lang=None, fmt="verbose_json", prompt=None, task="transcribe"):
    fields = {"model": model or "whisper-1", "response_format": fmt}
    if lang:
        fields["language"] = lang
    if prompt:
        fields["prompt"] = prompt
    body, content_type = multipart(fields, {"file": (Path(path).name, Path(path).read_bytes())})
    endpoint = "/v1/audio/translations" if task == "translate" else "/v1/audio/transcriptions"
    data, _ = _post(server.rstrip("/") + endpoint, body, content_type)
    return data
