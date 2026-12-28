# The toolchain voice

Speech apps on the CPU, offline: text to speech, speech to text, voice activity detection, who spoke when, and a
local OpenAI-compatible speech server. All in `/opt/toolchains/voice` (read-only). Models you fetch or import go to
`~/.cache/voice-models` (`$VOICE_MODELS`). Nothing is fetched unless you ask for a model that is not here. No
telemetry, no update check. Needs the toolchain `python` (3.14); its libraries are on `PYTHONPATH` for `python3`.

## Engines

| | engine | here | on demand (`voice-models fetch`) |
|---|---|---|---|
| TTS | `piper` (piper-tts, espeak-ng inside) | Thorsten (de), LJSpeech (en) | any rhasspy/piper-voices voice |
| TTS | `kokoro` (sherpa-onnx) | | `kokoro-en`: 11 English voices |
| TTS | `kitten` (sherpa-onnx, KittenTTS) | | `kitten-en`: 8 English voices |
| TTS | `sherpa`: any sherpa-onnx VITS/Matcha/Kokoro folder | | `sherpa:tts-models/FILE` |
| TTS | `chatterbox` (voice cloning, 23 languages incl. German), `chatterbox-turbo` (English, faster) | the toolchain `voice-torch` | weights on first use (~3 GB a model) |
| STT | `faster-whisper` (default) | Whisper base | `whisper:tiny/small/medium/large-v3/turbo/distil-large-v3` |
| STT | `whisper-cpp` (pywhispercpp) | ggml base q5_1 | `whisper-cpp:SIZE` |
| STT | `sherpa`: Whisper, Moonshine, SenseVoice, Parakeet, Canary, Zipformer, Paraformer | | `canary`, `parakeet`, `moonshine-en`, `sensevoice`, `sherpa:asr-models/FILE` |
| STT | `vosk` | | `vosk-de`, `vosk-en` |
| VAD | Silero (sherpa-onnx) | yes | |
| who spoke when | pyannote 3.0 + 3D-Speaker (sherpa-onnx) | | `diarization` |

## Commands

```bash
say "Hello there."                                  # -> say.wav (language guessed: German or English)
say -l de -o gruss.wav "Guten Morgen, wie geht es dir?"   # Thorsten (German)
say -l en -o hi.mp3 --speed 1.1 "Speech, offline."  # LJSpeech; .mp3/.ogg/.opus/.flac/.m4a via FFmpeg
say -e kokoro -v af_bella "Hi there."               # another engine (after: voice-models fetch kokoro-en)
say -e chatterbox -l de --ref me.wav -o me.wav "Hallo, das bin ich."   # clone a voice (5-10 s reference)
say -f chapter.txt --pause 0.4 -o chapter.ogg       # a text file, a pause after each sentence
echo "Text" | say -l en -o - > out.wav              # WAV on stdout
say --list ; say --json ...                         # the voices; {"seconds", "took", "rtf", ...} on stdout

transcribe talk.wav                                 # text on stdout, language detected (faster-whisper base)
transcribe -l de -f srt -o talk.srt talk.mp3        # -f txt|srt|vtt|json|tsv|all
transcribe -f json --words a.ogg                    # segments + word times
transcribe --vad long-recording.m4a                 # skip silence first
transcribe -m small -l de talk.wav                  # a larger model (fetched once into the cache)
transcribe -e whisper-cpp talk.wav                  # whisper.cpp; -e vosk -l de; -e sherpa -m canary-folder
transcribe --task translate interview.wav           # into English
transcribe -f srt -o subs/ *.mp4                    # many files: subs/NAME.srt

vad talk.wav                                        # speech segments: start end (s), then a summary
vad --json talk.wav ; vad --split parts/ talk.wav ; vad --trim speech.wav talk.wav
diarize --transcribe --speakers 2 meeting.wav       # who spoke when, with each turn's text; --json

piper -m de_DE-thorsten-medium -f out.wav -- "Hallo"   # Piper's own command line
sherpa-onnx-offline --help ...                      # sherpa-onnx's programs (14, all sherpa-onnx-*)
ffmpeg / ffprobe                                    # FFmpeg 9.1: convert, resample, loudnorm, silenceremove ...
```

`say` and `transcribe` print the time and RTF (seconds of work per second of audio; < 1 is faster than real time)
on stderr. Kokoro and Kitten read English through a lexicon: words not in it are skipped.

## Models: shipped, fetched, your own

```bash
voice-models list                    # shipped, local ($VOICE_MODELS_DIR), fetched, HF cache, fetchable - with paths
voice-models fetch whisper:small kokoro-en piper:en_GB-alba-medium hf:OWNER/REPO
voice-models import ~/models/my-voice.onnx          # link into the cache (--copy to copy, --as NAME)
voice-models path NAME ; voice-models remove NAME   # remove: the cache only
```

Your own models, without fetching anything:

- `--model PATH` on `say`, `transcribe`, `diarize`: a Piper `.onnx` (with its `.onnx.json` beside it), a sherpa-onnx
  folder, a CTranslate2 Whisper folder, a ggml `.bin`, a Vosk folder, a Hugging Face folder, a voice-torch
  checkpoint; `say --ref voice.wav` for a reference recording (cloning engines).
- `VOICE_MODELS_DIR=/mnt/models:/other` (a colon list) is searched before the cache, by name: `say -m my-voice`
  finds `/mnt/models/piper/my-voice.onnx` or `/mnt/models/my-voice.onnx`; kinds are `piper`, `whisper`,
  `whisper-cpp`, `vosk`, `sherpa-onnx`, `torch`, `references`. A read-only host folder mounted into the sandbox works.
- The standard Hugging Face cache (`$HF_HOME`, `~/.cache/huggingface/hub`) is used as it is, no second download.
- `--offline` (or `VOICE_OFFLINE=1` / `HF_HUB_OFFLINE=1`) never touches the network: a missing model is an error.

Fetching reaches huggingface.co, *.hf.co, github.com, release-assets.githubusercontent.com and alphacephei.com (the
toolchain names them). Check a voice's MODEL_CARD before you pass its audio on: some Piper voices are
non-commercial or of unclear licence. Shipped: Thorsten (CC0 data, rdh base CC0), LJSpeech (public domain),
Whisper base (MIT), Silero VAD (MIT).

## Server

```bash
voice-serve                       # 127.0.0.1:8880; --port, --tts ENGINE[:MODEL], --stt ENGINE[:MODEL], --preload
voice-serve --host 0.0.0.0 --key SECRET             # for others: Authorization: Bearer SECRET
curl -s localhost:8880/v1/audio/speech -H 'Content-Type: application/json' \
  -d '{"model":"tts-1","input":"Hallo Welt.","voice":"alloy","response_format":"mp3"}' -o hallo.mp3
curl -s localhost:8880/v1/audio/transcriptions -F file=@hallo.mp3 -F model=whisper-1 -F response_format=srt
curl -s localhost:8880/v1/models                    # engines and models; also /v1/audio/translations, /health
```

`model` is `tts-1`/`whisper-1` (the defaults) or `ENGINE[:MODEL]` (`kokoro`, `piper:de_DE-thorsten-medium`,
`whisper-cpp:base`, `vosk:vosk-model-small-de-0.15`, a path); `voice` is a voice of the engine, OpenAI's names
(alloy, nova ...) take the default voice of the text's language. OpenAI clients work with
`base_url="http://127.0.0.1:8880/v1"`. `VOICE_SERVE_JOBS` (2) limits parallel jobs.

Clients: `say --server URL ...` and `transcribe --server URL ...` use any OpenAI-compatible speech server
(`VOICE_SERVER_KEY` for its key). A server on the host (e.g. a GPU box) needs the sandbox started with
`sandbox-ai ... --allow-host-port PORT` (or mode open); otherwise the connection is refused.

## Python

```python
# Text to speech: Piper (any language with a Piper voice)
import wave
from piper_tts import PiperVoice, SynthesisConfig
voice = PiperVoice.load("/opt/toolchains/voice/models/piper/de_DE-thorsten-medium.onnx")
with wave.open("hallo.wav", "wb") as out:
    voice.synthesize_wav("Hallo Welt, das ist ein Test.", out, syn_config=SynthesisConfig(length_scale=1.0))
for chunk in voice.synthesize("Ein Satz. Noch einer."):   # streaming: one chunk a sentence
    chunk.audio_float_array, chunk.sample_rate

# Speech to text: faster-whisper (pass a file path or a 16 kHz float32 array)
from faster_whisper import WhisperModel
model = WhisperModel("/opt/toolchains/voice/models/whisper/faster-whisper-base", device="cpu", compute_type="int8")
segments, info = model.transcribe("hallo.wav", beam_size=5, vad_filter=True, word_timestamps=True)
print(info.language, [(s.start, s.end, s.text) for s in segments])

# All engines through the toolchain's own layer (what say/transcribe use)
import sys; sys.path.insert(0, "/opt/toolchains/voice/libexec")
import voice_engines as ve, voice_common as vc
samples, rate, facts = ve.synthesize("Hello.", "kokoro", None, "af_bella", "en", 1.0, None, 0.0, 2, None)
vc.write_audio(samples, rate, "hello.mp3")

# Voice activity detection: sherpa-onnx (Silero)
import sherpa_onnx
from faster_whisper.audio import decode_audio          # any format -> float32 mono at 16 kHz (PyAV)
samples = decode_audio("talk.mp3", sampling_rate=16000)
config = sherpa_onnx.VadModelConfig()
config.silero_vad.model = "/opt/toolchains/voice/models/vad/silero_vad.onnx"
config.sample_rate = 16000
vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=60)
for i in range(0, len(samples), 512):
    vad.accept_waveform(samples[i:i + 512])
    while not vad.empty():
        print(vad.front.start / 16000, len(vad.front.samples) / 16000); vad.pop()

# whisper.cpp: from pywhispercpp.model import Model; Vosk: import vosk; audio files: soundfile, numpy, av
```

sherpa-onnx (`import sherpa_onnx`) also does streaming ASR, keyword spotting, language identification,
punctuation, audio tagging and denoising - see https://k2-fsa.github.io/sherpa/onnx/. Its C API
(`python/sherpa_onnx/include`, `python/sherpa_onnx/lib/libsherpa-onnx-c-api.so`) serves C, Go, Rust ... apps.
sherpa-onnx 2.x has no espeak-ng: its Piper/Kokoro voices need a lexicon; for other languages use `piper`.

## Chatterbox (PyTorch): the toolchain voice-torch

`say -e chatterbox` / `-e chatterbox-turbo` (and voice-serve with `model=chatterbox`) work when the toolchain
`voice-torch` is attached too (`--toolchain voice-torch`): Resemble AI's Chatterbox on PyTorch's CPU build, voice
cloning with `--ref`, 23 languages. `voice-torch-help` says more. It is a toolchain of its own because sandbox-ai
takes at most 64 sources an entry (voice has 56, Chatterbox needs 64 wheels of its own) and its pins differ.

## Not here, and why

- Licence forbids passing them on or commercial use: Coqui XTTS (CPML), F5-TTS (CC-BY-NC), Fish Speech
  (CC-BY-NC-SA), Spark-TTS (CC-BY-NC-SA), Meta MMS-TTS (CC-BY-NC).
- Too big or GPU-bound on a CPU: Orpheus (3B), Dia (1.6B), Sesame CSM (gated), Zonos (mamba kernels), Bark,
  CosyVoice; Parler-TTS and StyleTTS2 pin old libraries. Fetch them yourself in a venv if needed.
- Sherpa-onnx's own Thorsten voices: fine-tuned from lessac (unclear licence); rhasspy's CC0 retrained one is here.
- Playing audio: no sound device in a sandbox; write files.
