# The toolchain voice-torch

Resemble AI's Chatterbox (MIT, weights MIT) on PyTorch's CPU build: text to speech with voice cloning, English and 23
languages. It adds the engines `chatterbox` and `chatterbox-turbo` to the toolchain `voice` (required with it):
`say`, `voice-serve` and `say --list` find it at `/opt/toolchains/voice-torch`. Its libraries are in `site/` (their
pins differ from voice's); `voice-torch-tts` runs them in a process of its own. No telemetry.

```bash
say -e chatterbox -o hi.wav "Hello, this is Chatterbox."               # English
say -e chatterbox -l de -o hallo.wav "Guten Morgen, wie geht es dir?"   # the multilingual model
say -e chatterbox --ref me.wav -o me2.wav "Cloned from five seconds of me."   # voice cloning (5-10 s of speech)
say -e chatterbox-turbo -o fast.wav "Faster, English only."
voice-torch-tts -e chatterbox -l en --exaggeration 0.7 --cfg-weight 0.3 -o out.wav -- "More expressive."
voice-torch-tts -e chatterbox --fetch -l de          # fetch the weights now (else on first use)
voice-torch-tts --check ; voice-torch-tts --engines  # the code loads (no weights); the engines
curl -s localhost:8880/v1/audio/speech -d '{"model":"chatterbox","input":"Hi.","language":"en"}' -o hi.mp3   # voice-serve
```

| engine | model | languages | weights |
|---|---|---|---|
| `chatterbox` with `-l en` | Chatterbox (0.5B) | English | ~3 GB |
| `chatterbox` with another `-l` | Chatterbox multilingual | ar da de el en es fi fr he hi it ja ko ms nl no pl pt ru sv sw tr zh | ~3 GB |
| `chatterbox-turbo` | Chatterbox Turbo (350M) | English | ~2.8 GB |

- Weights come on first use from huggingface.co into the Hugging Face cache (`$HF_HOME`, `~/.cache/huggingface`),
  at pinned revisions; `--offline` / `HF_HUB_OFFLINE=1` uses only what is there; `--model FOLDER` (or `say -m
  FOLDER -e chatterbox`) takes a checkpoint folder of your own (the files of the engine's Hugging Face repository).
- Slow on a CPU (several seconds of work per second of speech) and ~4 GB of memory a model. `VOICE_THREADS` sets the
  threads (default: the CPUs, at most 8).
- Every output carries Resemble AI's inaudible Perth watermark, as the library adds it.
- Measured (aarch64, 4 CPUs): English and cloning are good (Whisper hears them back word for word), ~20 s to load,
  RTF 6-9. The multilingual model sometimes runs on past the sentence (German: extra words or minutes of babble):
  check the length, try again, or use Piper's Thorsten (`say -l de`) for German you need to rely on.
- Japanese in the multilingual model needs pykakasi, which is not here (sandbox-ai takes at most 64 sources a
  toolchain, and voice-torch has 64): the other 22 languages work.

Python:

```python
# PYTHONPATH=/opt/toolchains/voice-torch/site python3
from chatterbox.tts import ChatterboxTTS
import soundfile
tts = ChatterboxTTS.from_pretrained(device="cpu")      # or .from_local(FOLDER, "cpu")
wav = tts.generate("Hello from Python.", audio_prompt_path="me.wav")
soundfile.write("py.wav", wav.squeeze().numpy(), tts.sr)
```
