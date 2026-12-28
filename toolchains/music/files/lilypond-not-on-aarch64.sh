#!/bin/sh
# sandbox-ai-mcp toolchain music on aarch64: LilyPond publishes its Linux build for x86_64 only.
echo "$(basename "$0"): LilyPond is in the toolchain music on x86_64 only (upstream publishes no Linux build for aarch64)." >&2
echo "Engrave MusicXML, MEI, ABC or Humdrum instead: engrave score.musicxml --png (music21: score.write('musicxml', fp='score.musicxml')). music-help says more." >&2
exit 127
