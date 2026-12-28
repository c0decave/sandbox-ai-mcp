#!/bin/sh
# sandbox-ai-mcp toolchain voice: Piper's own command line (python3 -m piper_tts) on the toolchain python 3.14.
# Its voices: {prefix}/models/piper (piper -m de_DE-thorsten-medium finds them) and ~/.cache/voice-models/piper.
P={prefix}
PY=/opt/toolchains/python/bin/python3.14
if [ ! -x "$PY" ]; then
  echo "piper: needs the toolchain python 3.14 (attached with voice; the libraries of voice are built for 3.14)" >&2
  exit 127
fi
PYTHONPATH=$P/python
export PYTHONPATH
exec "$PY" -s -m piper_tts --data-dir "$P/models/piper" --data-dir "${VOICE_MODELS:-$HOME/.cache/voice-models}/piper" "$@"
