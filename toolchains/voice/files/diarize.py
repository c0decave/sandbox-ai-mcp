"""diarize: who spoke when - sherpa-onnx's speaker diarization (pyannote segmentation 3.0 + a speaker embedding
model), offline. Its models: `voice-models fetch diarization` once (40 MiB), or --segmentation/--embedding PATH.

    diarize meeting.wav                  start end speaker, one line a turn
    diarize --speakers 2 --json call.mp3
    diarize --transcribe -l de talk.wav  each turn with its text (faster-whisper)
"""

from __future__ import annotations

import argparse
import json
import sys

import voice_common as vc
import voice_engines as ve

SEGMENTATION = "sherpa-onnx-pyannote-segmentation-3-0"
EMBEDDING = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"


def model(path, name, what):
    found = vc.find(path or name, "sherpa-onnx")
    if not found:
        vc.fail(f"no {what!s} model ({path or name}): voice-models fetch diarization, or --{what!s} PATH")
    if found.is_dir():
        candidates = sorted(found.glob("model.int8.onnx")) or sorted(found.glob("*.onnx"))
        if not candidates:
            vc.fail(f"{found!s}: no .onnx")
        found = candidates[0]
    return str(found)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="diarize", description="Who spoke when (sherpa-onnx).")
    parser.add_argument("input", help="audio or video file (any format FFmpeg reads)")
    parser.add_argument("--speakers", type=int, default=-1, help="how many speakers, if known")
    parser.add_argument("--threshold", type=float, default=0.5, help="clustering threshold when the number is "
                                                                     "unknown (smaller: more speakers)")
    parser.add_argument("--segmentation", help="pyannote segmentation .onnx or folder")
    parser.add_argument("--embedding", help="speaker embedding .onnx")
    parser.add_argument("--transcribe", action="store_true", help="add each turn's text (faster-whisper)")
    parser.add_argument("-l", "--lang", default="auto")
    parser.add_argument("-m", "--model", help="the faster-whisper model of --transcribe (default base)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args(argv)
    import sherpa_onnx
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=model(args.segmentation, SEGMENTATION, "segmentation")), num_threads=args.threads),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=model(args.embedding, EMBEDDING, "embedding"), num_threads=args.threads),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=args.speakers, threshold=args.threshold),
        min_duration_on=0.3, min_duration_off=0.5)
    if not config.validate():
        vc.fail("the diarization models are not usable")
    diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
    samples = vc.read_audio(args.input, diarizer.sample_rate)
    turns = []
    for segment in diarizer.process(samples).sort_by_start_time():
        turn = {"start": round(segment.start, 3), "end": round(segment.end, 3), "speaker": int(segment.speaker)}
        if args.transcribe:
            piece = samples[int(segment.start * 16000):int(segment.end * 16000)]
            turn["text"] = ve.recognize(piece, "faster-whisper", args.model, args.lang)["text"]
        turns.append(turn)
    if args.json:
        print(json.dumps({"file": args.input, "speakers": len({t["speaker"] for t in turns}), "turns": turns},
                         ensure_ascii=False))
    else:
        for turn in turns:
            print(f"{turn['start']:9.3f} {turn['end']:9.3f} speaker_{turn['speaker']:02d}" +
                  (f"  {turn['text']}" if "text" in turn else ""))
    return 0


if __name__ == "__main__":
    sys.exit(vc.run_cli(main))
