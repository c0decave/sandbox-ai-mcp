"""audio-analyze: what an audio file holds - length, level, tempo, pitch, spectrum - the toolchain music.

    audio-analyze FILE [--json] [--pitch-seconds N]

Reads WAV, FLAC, OGG, MP3 (libsndfile of soundfile) and anything else ffmpeg decodes. Prints duration, sample rate,
channels, peak and RMS level (dBFS), tempo and beats (librosa.beat), the median pitch of the voiced part of the first
--pitch-seconds (default 30; librosa.pyin) as Hz and note name, spectral centroid and roll-off, and the strongest
frequencies of the first five minutes. librosa compiles its numba functions on the first call (cached in ~/.cache).
"""
# (A name in braces is written with spaces, { name }: the recipe's write step fills in names in braces.)

import argparse
import json
import os
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path


def load(path):
    import numpy as np
    import soundfile
    try:
        data, rate = soundfile.read(str(path), always_2d=True, dtype="float32")
    except Exception:  # noqa: BLE001 - not a format of libsndfile (AAC, M4A, video ...): ffmpeg decodes it
        with tempfile.TemporaryDirectory(prefix="audio-analyze-") as work:
            wav = os.path.join(work, "decoded.wav")
            result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
                                     "-vn", "-c:a", "pcm_f32le", wav])
            if result.returncode != 0:
                sys.exit(f"audio-analyze: neither libsndfile nor ffmpeg reads { path }")
            data, rate = soundfile.read(wav, always_2d=True, dtype="float32")
    return np.ascontiguousarray(data.T), rate


def note(hz):
    import librosa
    return librosa.hz_to_note(hz) if hz and hz > 0 else None


def analyse(path, pitch_seconds):
    import numpy as np
    import librosa
    channels, original = load(path)
    rate = min(original, 48000)  # pyin and the mel filters are made for up to 48 kHz (ffmpeg's loudnorm writes 192 kHz)
    if rate != original:
        channels = librosa.resample(channels, orig_sr=original, target_sr=rate, res_type="soxr_hq")
    mono = channels.mean(axis=0)
    if mono.size == 0:
        sys.exit(f"audio-analyze: { path } holds no samples")
    peak = float(np.max(np.abs(channels)))
    rms = float(np.sqrt(np.mean(np.square(mono, dtype=np.float64))))
    result = {"file": str(path), "duration_s": round(mono.size / rate, 3), "sample_rate": int(original),
              "channels": int(channels.shape[0]),
              "peak_dbfs": round(20 * np.log10(peak), 2) if peak > 0 else None,
              "rms_dbfs": round(20 * np.log10(rms), 2) if rms > 0 else None}
    tempo, beats = librosa.beat.beat_track(y=mono, sr=rate)
    # fewer than two beats is no tempo (a held tone: librosa says 0 or a guess from one beat)
    result["tempo_bpm"] = round(float(np.atleast_1d(tempo)[0]), 1) if len(beats) >= 2 else None
    result["beats"] = int(len(beats))
    result["onsets"] = int(len(librosa.onset.onset_detect(y=mono, sr=rate)))
    part = mono[: int(pitch_seconds * rate)]
    f0, voiced, _ = librosa.pyin(part, fmin=librosa.note_to_hz("C2"), fmax=librosa.note_to_hz("C7"), sr=rate)
    heard = f0[voiced] if voiced is not None else np.array([])
    median = float(np.nanmedian(heard)) if heard.size else None
    result["pitch"] = {"seconds": round(part.size / rate, 3), "voiced_fraction": round(float(np.mean(voiced)), 3)
                       if voiced is not None and voiced.size else 0.0,
                       "median_hz": round(median, 2) if median else None, "median_note": note(median)}
    result["spectral_centroid_hz"] = round(float(np.mean(librosa.feature.spectral_centroid(y=mono, sr=rate))), 1)
    result["spectral_rolloff_hz"] = round(float(np.mean(librosa.feature.spectral_rolloff(y=mono, sr=rate))), 1)
    window = mono[: int(300 * rate)]  # the first five minutes
    spectrum = np.abs(np.fft.rfft(window * np.hanning(window.size)))
    frequencies = np.fft.rfftfreq(window.size, 1 / rate)
    strongest, used = [], []
    for index in np.argsort(spectrum)[::-1]:
        hz = float(frequencies[index])
        if hz < 20 or any(abs(hz - other) < max(3.0, other * 0.03) for other in used):
            continue
        used.append(hz)
        strongest.append({"hz": round(hz, 2), "note": note(hz)})
        if len(strongest) == 5:
            break
    result["strongest_frequencies"] = strongest
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="audio-analyze", description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--json", action="store_true", help="one JSON object")
    parser.add_argument("--pitch-seconds", type=float, default=30.0, help="how much of the start pyin reads")
    opts = parser.parse_args(argv)
    if not opts.file.is_file():
        sys.exit(f"audio-analyze: {opts.file}: no such file")
    with warnings.catch_warnings():  # numba's "invalid value encountered in cast" where pyin hears nothing
        warnings.simplefilter("ignore", RuntimeWarning)
        result = analyse(opts.file, opts.pitch_seconds)
    if opts.json:
        print(json.dumps(result))
        return 0
    pitch = result["pitch"]
    print(f"file: {result['file']}")
    print(f"duration: {result['duration_s']} s, {result['sample_rate']} Hz, {result['channels']} channel(s)")
    print(f"level: peak {result['peak_dbfs']} dBFS, RMS {result['rms_dbfs']} dBFS")
    bpm = f"{result['tempo_bpm']} BPM" if result["tempo_bpm"] else "no steady beat"
    print(f"tempo: { bpm } ({result['beats']} beats, {result['onsets']} onsets)")
    print(f"pitch: median {pitch['median_hz']} Hz ({pitch['median_note']}), voiced {pitch['voiced_fraction']:.0%} "
          f"of the first {pitch['seconds']} s")
    print(f"spectrum: centroid {result['spectral_centroid_hz']} Hz, roll-off {result['spectral_rolloff_hz']} Hz")
    print("strongest: " + ", ".join(f"{item['hz']} Hz ({item['note']})" for item in result["strongest_frequencies"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
