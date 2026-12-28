#!/bin/sh
# sandbox-ai-mcp toolchain music: midi-render (spessasynth_core, GeneralUser GS, ffmpeg) on the toolchain node.
P={prefix}
NODE=/opt/toolchains/node/bin/node
if [ ! -x "$NODE" ]; then
  echo "midi-render: needs the toolchain node (attached with music)" >&2
  exit 127
fi
exec "$NODE" "$P/lib/midi-render/midi-render.mjs" "$@"
