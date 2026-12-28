#!/bin/sh
# sandbox-ai-mcp toolchain voice-torch: Chatterbox on the toolchain python 3.14, with its own libraries (site/).
P={prefix}
PY=/opt/toolchains/python/bin/python3.14
if [ ! -x "$PY" ]; then
  echo "voice-torch-tts: needs the toolchain python 3.14 (attached with voice-torch; its libraries are built for 3.14)" >&2
  exit 127
fi
PYTHONPATH=$P/site
export PYTHONPATH
exec "$PY" -s "$P/libexec/voice_torch_tts.py" "$@"
