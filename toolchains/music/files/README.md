# The toolchain music (sandbox-ai)

Read-only at `/opt/toolchains/music`, its commands on PATH. Everything works without a display and without network.
`music-help` prints this file.

| task | command |
|---|---|
| write a score | Python with music21 (below), or a LilyPond `.ly` file (x86_64) |
| engrave to PDF / PNG | `engrave score.musicxml --png` (Verovio, both architectures), `engrave song.ly --png` (LilyPond, x86_64), `lilypond song.ly` |
| make a MIDI file | music21 `score.write("midi", fp="song.mid")`, mido, pretty_midi, LilyPond's `\midi {}` |
| MIDI to audio | `midi-render song.mid song.wav` (also .flac .mp3 .ogg .opus .m4a; `--soundfont FILE.sf2`) |
| effects, normalise, convert | pedalboard (Python), `ffmpeg -i in.wav -af loudnorm out.mp3`, pydub |
| analyse audio | `audio-analyze song.wav [--json]` (tempo, pitch, spectrum), librosa in Python |

`python3` is the toolchain python 3.14 (attached with music); `PYTHONPATH` puts the libraries of this toolchain on
it: music21, mido, pretty_midi, numpy, scipy, librosa (numba), soundfile (libsndfile with MP3/FLAC/OGG), pedalboard,
pydub, verovio, svglib/reportlab, pypdfium2, matplotlib. Nothing to install. LilyPond is x86_64 only (upstream
publishes no aarch64 Linux build): on aarch64 `lilypond` says so; engrave MusicXML there.

## Write a score and engrave it

```python
from music21 import stream, note, chord, meter, key, tempo, metadata
s = stream.Score()
s.insert(0, metadata.Metadata(title="Etude", composer="agent"))
p = stream.Part()
p.append([meter.TimeSignature("3/4"), key.Key("D"), tempo.MetronomeMark(number=96)])
for pitch in ["D4", "F#4", "A4", "D5", "A4", "F#4"]:
    p.append(note.Note(pitch, quarterLength=1))
p.append(chord.Chord(["D3", "A3", "D4"], quarterLength=3))
s.append(p)
s.write("musicxml", fp="etude.musicxml")
s.write("midi", fp="etude.mid")
```

```sh
engrave etude.musicxml --png      # etude.pdf, etude-1.png (look at the PNG to check it)
engrave etude.mid                 # a MIDI file, quantised by music21, engraved by Verovio
lilypond -dno-point-and-click --png song.ly    # x86_64: song.pdf, song.png, song.midi with \midi {}
musicxml2ly etude.musicxml        # x86_64: MusicXML to LilyPond (also midi2ly, abc2ly, convert-ly, etf2ly)
```

music21 does not find MuseScore or LilyPond by itself: use `engrave` (not `score.show()` or `write("musicxml.pdf")`).

## MIDI to audio

```sh
midi-render etude.mid etude.wav                       # GeneralUser GS 2.0.3 (GM/GS, 261 instruments)
midi-render etude.mid etude.mp3 --rate 48000 --tail 3
midi-render etude.mid etude.flac --soundfont my.sf2   # any SoundFont 2/3 or DLS
```

`/opt/toolchains/music/share/soundfonts/GeneralUser-GS.sf2` is the default (`default.sf2`). The synthesizer is
spessasynth_core on the toolchain node; ffmpeg writes the format. pretty_midi's `fluidsynth()` needs FluidSynth,
which is not here: use `midi-render` (or pretty_midi's `synthesize()`, plain sine waves).

## Effects, levels, conversion

```python
import soundfile as sf
from pedalboard import Pedalboard, Compressor, Reverb, HighpassFilter, Gain, Limiter
from pedalboard.io import AudioFile
with AudioFile("etude.wav") as f:
    audio, rate = f.read(f.frames), f.samplerate
board = Pedalboard([HighpassFilter(80), Compressor(threshold_db=-18, ratio=3), Reverb(room_size=0.4), Limiter()])
with AudioFile("etude-fx.wav", "w", rate, audio.shape[0]) as f:
    f.write(board(audio, rate))
```

```sh
ffmpeg -i etude-fx.wav -af loudnorm=I=-16:TP=-1.5 -ar 44100 etude-master.mp3   # EBU R128 (loudnorm works at 192 kHz: -ar)
ffmpeg -i in.wav -af rubberband=tempo=1.1 out.wav        # 10 % faster, same pitch (Rubber Band)
ffmpeg -i in.wav -af rubberband=pitch=1.122462 out.wav   # two semitones up, same tempo
ffprobe -hide_banner in.mp3
```

## Analyse audio

```sh
audio-analyze etude.wav           # duration, peak/RMS dBFS, tempo, beats, median pitch + note, centroid, peaks
audio-analyze etude.wav --json
```

```python
import librosa, numpy as np
y, sr = librosa.load("etude.wav", sr=None)
tempo, beats = librosa.beat.beat_track(y=y, sr=sr)
f0, voiced, _ = librosa.pyin(y, fmin=65, fmax=2093, sr=sr)
chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
S = np.abs(librosa.stft(y))
```

The first librosa call compiles its numba functions (some seconds; cached in `~/.cache`). `librosa.ex()` would
download example audio: there is none here, use your own files.

## What is where

`lilypond/` LilyPond 2.26.0 (x86_64), `ffmpeg/` FFmpeg 9.1 (BtbN's GPL build), `python/` the Python libraries,
`lib/midi-render/` spessasynth_core, `share/soundfonts/` GeneralUser GS, `licenses/` and `NOTICE.txt` the licences.
