#!/bin/sh
# sandbox-ai-mcp toolchain voice: transcribe on the toolchain python 3.14 (the libraries of voice are built for 3.14).
P={prefix}
PY=/opt/toolchains/python/bin/python3.14
if [ ! -x "$PY" ]; then
  echo "transcribe: needs the toolchain python 3.14 (attached with voice; the libraries of voice are built for 3.14)" >&2
  exit 127
fi
PYTHONPATH=$P/python
export PYTHONPATH
exec "$PY" -s "$P/libexec/transcribe.py" "$@"
