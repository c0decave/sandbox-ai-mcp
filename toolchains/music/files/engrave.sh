#!/bin/sh
# sandbox-ai-mcp toolchain music: engrave (Verovio, svglib, pypdfium2; LilyPond on x86_64) on the toolchain python 3.14.
P={prefix}
PY=/opt/toolchains/python/bin/python3.14
if [ ! -x "$PY" ]; then
  echo "engrave: needs the toolchain python 3.14 (attached with music; the libraries of music are built for 3.14)" >&2
  exit 127
fi
PYTHONPATH=$P/python
export PYTHONPATH
exec "$PY" -s "$P/libexec/engrave.py" "$@"
