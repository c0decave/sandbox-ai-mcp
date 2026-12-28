"""vad: where the speech is in an audio file - Silero VAD through sherpa-onnx, offline.

    vad talk.wav                         one line per speech segment: start end (seconds), then a summary
    vad --json talk.mp3                  the segments as JSON
    vad --split parts/ talk.wav          each segment as parts/talk-001.wav ...
    vad --trim speech-only.wav talk.wav  the speech alone, the silence cut out
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import voice_common as vc

RATE = 16000


def segments(samples, args) -> list[tuple[float, float]]:
    import sherpa_onnx
    config = sherpa_onnx.VadModelConfig()
    config.silero_vad.model = str(vc.SILERO_VAD)
    config.silero_vad.threshold = args.threshold
    config.silero_vad.min_silence_duration = args.min_silence
    config.silero_vad.min_speech_duration = args.min_speech
    config.silero_vad.max_speech_duration = args.max_speech
    config.sample_rate = RATE
    config.num_threads = 1
    config.provider = "cpu"
    if not config.validate():
        vc.fail(f"{vc.SILERO_VAD}: the VAD model is not usable")
    window = config.silero_vad.window_size
    detector = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=len(samples) / RATE + 2)
    found = []

    def drain():
        while not detector.empty():
            start = detector.front.start
            found.append((start / RATE, (start + len(detector.front.samples)) / RATE))
            detector.pop()

    for offset in range(0, len(samples), window):
        detector.accept_waveform(samples[offset:offset + window])
        drain()
    detector.flush()
    drain()
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="vad", description="Speech segments of an audio file (Silero VAD).")
    parser.add_argument("input", help="audio or video file (any format FFmpeg reads); - for stdin")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--split", metavar="DIR", help="write each speech segment as a WAV file into DIR")
    parser.add_argument("--trim", metavar="OUT", help="write the speech alone (silence cut out) to OUT")
    parser.add_argument("--pad", type=float, default=0.1, help="seconds kept around each segment (split, trim)")
    parser.add_argument("--threshold", type=float, default=0.5, help="speech probability (0-1, default 0.5)")
    parser.add_argument("--min-silence", type=float, default=0.25, help="seconds of silence that end a segment")
    parser.add_argument("--min-speech", type=float, default=0.25, help="shortest segment in seconds")
    parser.add_argument("--max-speech", type=float, default=30.0, help="longest segment in seconds")
    args = parser.parse_args(argv)
    import numpy as np
    samples = vc.read_audio(args.input, RATE)
    found = segments(samples, args)
    total = len(samples) / RATE
    speech = sum(end - start for start, end in found)
    pad = int(args.pad * RATE)
    pieces = [samples[max(0, int(start * RATE) - pad):int(end * RATE) + pad] for start, end in found]
    if args.split:
        folder = Path(args.split)
        folder.mkdir(parents=True, exist_ok=True)
        stem = "stdin" if args.input == "-" else Path(args.input).stem
        for index, piece in enumerate(pieces, 1):
            vc.write_audio(piece, RATE, str(folder / f"{stem!s}-{index:03d}.wav"))
    if args.trim:
        vc.write_audio(np.concatenate(pieces) if pieces else np.zeros(0, np.float32), RATE, args.trim)
    if args.json:
        print(json.dumps({"file": args.input, "duration": round(total, 3), "speech": round(speech, 3),
                          "segments": [{"start": round(s, 3), "end": round(e, 3)} for s, e in found]}))
    else:
        for start, end in found:
            print(f"{start:9.3f} {end:9.3f}")
        print(f"{len(found)} speech segments, {speech:.2f} s of speech in {total:.2f} s")
    return 0


if __name__ == "__main__":
    sys.exit(vc.run_cli(main))
