#!/bin/sh
# sandbox-ai-mcp toolchain music: audio-analyze (librosa, soundfile; ffmpeg for other formats) on the toolchain python 3.14.
P={prefix}
PY=/opt/toolchains/python/bin/python3.14
if [ ! -x "$PY" ]; then
  echo "audio-analyze: needs the toolchain python 3.14 (attached with music; the libraries of music are built for 3.14)" >&2
  exit 127
fi
PYTHONPATH=$P/python
export PYTHONPATH
exec "$PY" -s "$P/libexec/audio-analyze.py" "$@"
