"""voice-torch-tts: the PyTorch text-to-speech engines (the toolchain voice-torch, its libraries in site/). say -e
chatterbox and voice-serve of the toolchain voice start it; it can be run alone too.

  voice-torch-tts --engines                         the engines, one a line
  voice-torch-tts -e chatterbox -l de -o out.wav -- "Guten Morgen."
  voice-torch-tts -e chatterbox --ref me.wav -o out.wav -- "Cloned from a reference recording."
  voice-torch-tts -e chatterbox --fetch [-l de]     fetch the weights only
  voice-torch-tts --check                           load the engines' code, no weights

Engines (Resemble AI, MIT, weights MIT on Hugging Face, fetched on first use into the Hugging Face cache, pinned
to a revision; --model FOLDER takes a local checkpoint folder instead):
  chatterbox        English (0.5B, ~3 GB of weights); with --lang other than en: the multilingual model (23
                    languages: ar da de el en es fi fr he hi it ja ko ms nl no pl pt ru sv sw tr zh; ~3 GB)
  chatterbox-turbo  English, 350M, faster (~2.8 GB)
Each output carries Resemble AI's Perth watermark (inaudible), as the library adds it.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

# (repository, revision, files) of each model: the revision is pinned, as the toolchain's other models are.
MODELS = {
    "chatterbox": ("ResembleAI/chatterbox", "5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18",
                   ["ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors", "tokenizer.json", "conds.pt"]),
    "chatterbox-multilingual": ("ResembleAI/chatterbox", "5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18",
                                ["ve.pt", "t3_mtl23ls_v2.safetensors", "s3gen.pt",
                                 "grapheme_mtl_merged_expanded_v1.json", "conds.pt", "Cangjie5_TC.json"]),
    "chatterbox-turbo": ("ResembleAI/chatterbox-turbo", "749d1c1a46eb10492095d68fbcf55691ccf137cd",
                         ["ve.safetensors", "t3_turbo_v1.safetensors", "t3_turbo_v1.yaml", "s3gen_meanflow.safetensors",
                          "conds.pt", "added_tokens.json", "merges.txt",
                          "special_tokens_map.json", "tokenizer_config.json", "vocab.json"]),
}
ENGINES = ("chatterbox", "chatterbox-turbo")


def say(message: str) -> None:
    print(f"voice-torch-tts: {message!s}", file=sys.stderr, flush=True)


def offline() -> bool:
    return any(os.environ.get(name, "") not in ("", "0", "false") for name in ("VOICE_OFFLINE", "HF_HUB_OFFLINE"))


def model_for(engine: str, lang: str) -> str:
    if engine == "chatterbox" and lang and lang.split("_")[0].lower() != "en":
        return "chatterbox-multilingual"
    return engine


def weights(name: str) -> Path:
    """The folder of model NAME's files in the Hugging Face cache, fetched first unless it is there (offline: only
    what is there)."""
    from huggingface_hub import hf_hub_download
    repo, revision, files = MODELS[name]
    folder = None
    for file in files:
        try:
            path = hf_hub_download(repo, file, revision=revision, local_files_only=True)
        except Exception:  # noqa: BLE001 - not in the cache yet
            if offline():
                raise SystemExit(f"voice-torch-tts: offline: {repo!s} {file!s} is not in the Hugging Face cache "
                                 f"({os.environ.get('HF_HOME') or '~/.cache/huggingface'}); fetch it first") from None
            say(f"fetching {repo!s}/{file!s} (revision {revision[:12]!s})")
            path = hf_hub_download(repo, file, revision=revision)
        folder = Path(path).parent
    return folder


def read_audio(path, sr=22050, mono=True, offset=0.0, duration=None, **_ignored):
    """librosa.load without audioread (its aifc/sunau modules are not here: sandbox-ai's 64 sources): soundfile reads
    WAV, FLAC, OGG and MP3, soxr resamples. Chatterbox reads its reference recording with it."""
    import librosa
    import soundfile
    data, rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    data = data[int(offset * rate):][:int(duration * rate) if duration else None]
    data = data.mean(axis=1) if mono else data.T
    if sr and sr != rate:
        data = librosa.resample(data, orig_sr=rate, target_sr=sr)
    return data, (sr or rate)


def load(name: str, model: str | None):
    import librosa
    import torch
    librosa.load = read_audio
    torch.set_num_threads(int(os.environ.get("VOICE_THREADS") or min(os.cpu_count() or 4, 8)))
    folder = Path(model).expanduser() if model else weights(name)
    if not folder.is_dir():
        raise SystemExit(f"voice-torch-tts: --model {model!s}: not a folder of a {name!s} checkpoint")
    if name == "chatterbox-multilingual":
        from chatterbox import mtl_tts
        # chatterbox-tts 0.1.7's multilingual generate keeps speech tokens past the vocoder's 6561 (its English one
        # drops them): S3Gen then fails with "index out of range in self". Dropped here as tts.py does.
        if not getattr(mtl_tts.drop_invalid_tokens, "voice_wrapped", False):
            original = mtl_tts.drop_invalid_tokens

            def drop_invalid_tokens(tokens):
                tokens = original(tokens)
                return tokens[tokens < 6561]
            drop_invalid_tokens.voice_wrapped = True
            mtl_tts.drop_invalid_tokens = drop_invalid_tokens
        return mtl_tts.ChatterboxMultilingualTTS.from_local(folder, "cpu")
    if name == "chatterbox-turbo":
        from chatterbox.tts_turbo import ChatterboxTurboTTS
        return ChatterboxTurboTTS.from_local(folder, "cpu")
    from chatterbox.tts import ChatterboxTTS
    return ChatterboxTTS.from_local(folder, "cpu")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="voice-torch-tts", description="PyTorch text-to-speech engines (CPU).")
    parser.add_argument("--engines", action="store_true", help="list the engines, then exit")
    parser.add_argument("-e", "--engine", default="chatterbox", choices=ENGINES)
    parser.add_argument("-l", "--lang", default="en")
    parser.add_argument("-o", "--output", default="out.wav")
    parser.add_argument("-m", "--model", help="a local checkpoint folder (as the engine's Hugging Face repository)")
    parser.add_argument("-v", "--voice", help="(not used: the voice is the reference's, or the model's own)")
    parser.add_argument("--ref", help="a reference recording (5-10 s) to clone the voice of")
    parser.add_argument("--speed", type=float, default=1.0, help="(chatterbox has no speed: 1.0 only)")
    parser.add_argument("--exaggeration", type=float, default=0.5, help="emotion, 0.25-2 (chatterbox)")
    parser.add_argument("--cfg-weight", type=float, default=0.5, help="pace/adherence, 0-1 (chatterbox)")
    parser.add_argument("--fetch", action="store_true", help="fetch the weights, then exit")
    parser.add_argument("--check", action="store_true", help="load the engines' code (no weights), then exit")
    parser.add_argument("text", nargs="*")
    args = parser.parse_args(argv)
    if args.engines:
        print("\n".join(ENGINES))
        return 0
    if args.check:
        import torch
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS  # noqa: F401 - that it loads is the check
        from chatterbox.tts import ChatterboxTTS  # noqa: F401
        from chatterbox.tts_turbo import ChatterboxTurboTTS  # noqa: F401
        print(f"torch {torch.__version__!s}, {torch.get_num_threads()!s} threads, chatterbox loads; "
              f"{float((torch.ones(2, 2) @ torch.ones(2, 2)).sum())!s}")
        return 0
    name = model_for(args.engine, args.lang)
    if args.fetch:
        print(weights(name))
        return 0
    text = " ".join(args.text).strip()
    if not text:
        parser.error("no text")
    if args.speed != 1.0:
        say(f"--speed {args.speed}: {args.engine!s} has no speed setting; spoken at 1.0")
    started = time.time()
    tts = load(name, args.model)
    loaded = time.time()
    options = {"audio_prompt_path": args.ref} if args.ref else {}
    if name == "chatterbox-multilingual":
        wav = tts.generate(text, language_id=args.lang.split("_")[0].lower(), exaggeration=args.exaggeration,
                           cfg_weight=args.cfg_weight, **options)
    elif name == "chatterbox-turbo":
        wav = tts.generate(text, **options)
    else:
        wav = tts.generate(text, exaggeration=args.exaggeration, cfg_weight=args.cfg_weight, **options)
    import soundfile
    samples = wav.squeeze().detach().cpu().numpy()
    soundfile.write(args.output, samples, tts.sr)
    say(f"{name!s}: {len(samples) / tts.sr:.2f} s of audio; loaded in {loaded - started:.1f} s, spoken in "
        f"{time.time() - loaded:.1f} s (RTF {(time.time() - loaded) / max(len(samples) / tts.sr, 1e-6):.2f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
