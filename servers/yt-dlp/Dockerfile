# yt-dlp: an MCP server of sandbox-ai-mcp (src/server.py: metadata and subtitles through yt-dlp 2026.10.26 as a
# library, one worker process per call), MCP over stdio. Nothing is downloaded or written. YouTube's JavaScript
# challenges are solved locally: deno (pinned below), run by yt-dlp without any permission, on the solver scripts of
# the yt-dlp-ejs package (pinned by hash in requirements.txt).
ARG DEBIAN_IMAGE=docker.io/library/debian:trixie-slim@sha256:62bd423aeee912639ca8ee681c2b762cb3e25137e0a92b20be455898a9f034ad
FROM ${DEBIAN_IMAGE}
LABEL org.opencontainers.image.source="https://github.com/c0decave/sandbox-ai-mcp" \
      org.opencontainers.image.title="sandbox-ai-mcp-yt-dlp" \
      org.opencontainers.image.description="Metadata, subtitles and YouTube search with yt-dlp 2026.10.26 (no downloads, no plugins, no remote components, public addresses only; YouTube's challenges are solved by a local deno 2.9.8 without permissions), an MCP server of sandbox-ai-mcp (stdio)" \
      org.opencontainers.image.licenses="MIT AND Unlicense AND ISC"
# tini: the image's init (its ENTRYPOINT); ca-certificates: the system CA store yt-dlp verifies the sites with (its
# compat option no-certifi) and pip's download
RUN apt-get update \
 && apt-get install -y --no-install-recommends tini=0.19.0-3+b8 python3=3.13.5-1 python3-venv=3.13.5-1 \
      ca-certificates=20250419+deb13u1 \
 && rm -rf /var/lib/apt/lists/*
# deno 2.9.8 (denoland/deno, MIT; released 2026-10-21, 55 days before this pin; 2.9.9 of 2026-12-09 is too new), the
# official linux x86_64 release zip by SHA-256 (the images are linux/amd64 only). yt-dlp 2026.10.26 asks for deno
# >= 2.9.8 and runs it as `deno run --no-prompt --no-remote --no-lock --no-config ... -` without any allow flag: the
# solver script gets no file, network, environment or subprocess access, and reads its input from stdin only. The
# zip is unpacked with the image's Python (no unzip package). No update check, no prompt (ENV below), a cache folder
# below /tmp.
ARG DENO_VERSION=2.9.8
ARG DENO_SHA256=e890975bc2549807bbcc0b584ffafda72cc7c93349dd99c80483dd784f6c4609
ADD --checksum=sha256:${DENO_SHA256} https://github.com/denoland/deno/releases/download/v${DENO_VERSION}/deno-x86_64-unknown-linux-gnu.zip /opt/deno/deno.zip
RUN python3 -I -m zipfile -e /opt/deno/deno.zip /opt/deno \
 && rm -f /opt/deno/deno.zip \
 && chmod 0755 /opt/deno /opt/deno/deno \
 && /opt/deno/deno --version | grep -q '^deno 2.9.8 ' \
 && test "$(echo 'console.log(6 * 7)' | /opt/deno/deno run --ext=js --no-prompt --no-remote --no-lock --no-config -)" = 42
ENV DENO_NO_UPDATE_CHECK=1 DENO_NO_PROMPT=1 DENO_DIR=/tmp/deno
COPY requirements.txt /opt/mcp/requirements.txt
# The shared MCP SDK lock, yt-dlp's wheel (pure Python, without extras: no dependency) and the solver scripts YouTube's
# challenges run on: yt-dlp-ejs 0.8.0 (PyPI, released 2026-03-17; the version yt-dlp 2026.10.26 pins; 0.9.0 of 2026-12-05
# is too new; a pure wheel, no dependency), all by hash. pip is removed from the venv and the venv tooling is purged:
# nothing installs Python packages at run time. yt-dlp's command line entry point (its self-update lives there) is
# removed; the server imports the library in its worker only.
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir --disable-pip-version-check --require-hashes \
      --only-binary=:all: -r /opt/mcp/requirements.txt \
 && /opt/venv/bin/python -m pip uninstall -y -q pip \
 && rm -f /opt/venv/bin/yt-dlp \
 && rm -rf /opt/venv/share/doc/yt_dlp /opt/venv/share/man/man1/yt-dlp.1 /opt/venv/share/bash-completion \
      /opt/venv/share/fish /opt/venv/share/zsh \
 && apt-get purge -y -q python3-venv python3.13-venv python3-pip-whl python3-setuptools-whl \
 && rm -rf /var/cache/apt /var/log/apt /var/log/dpkg.log
COPY src/server.py /opt/mcp/server.py
COPY LICENSES/ /usr/share/doc/sandbox-ai-mcp-yt-dlp/
# The worker imports yt-dlp and answers (a refused request, before any network use) before anything ships.
RUN /opt/venv/bin/python -m compileall -q /opt/mcp \
 && echo '{"op": "nothing"}' | /opt/venv/bin/python -I /opt/mcp/server.py --worker | grep -q '"ok": false' \
 && /opt/venv/bin/python -I -c 'import yt_dlp.version as v, yt_dlp_ejs; assert v.__version__ == "2026.10.26", v.__version__; assert yt_dlp_ejs.version == "0.8.0"' \
 && useradd --uid 10001 --user-group --no-create-home --home-dir /tmp --shell /usr/sbin/nologin mcp
ENV HOME=/tmp
# /etc/hosts of its own (a COPY: a build mounts its own over the image's; Podman and Docker mount theirs at run
# time): the Bubblewrap form has the file, and resolvers that read it find it there.
COPY hosts /etc/hosts
# The usual mount targets exist in every image (a read-only rootfs under Bubblewrap cannot create them).
RUN mkdir -p -m 0755 /work /work_ro /work_rw /app /srv
USER 10001:10001
WORKDIR /tmp
# tini is PID 1 where nothing else is (Podman without the host's catatonit: sandbox-ai then starts the image
# without --init) and reaps what the server leaves (its workers); -s: also where it is not PID 1 (Podman's --init,
# Bubblewrap).
ENTRYPOINT ["/usr/bin/tini", "-s", "--", "/opt/venv/bin/python", "-I", "-u", "/opt/mcp/server.py"]
