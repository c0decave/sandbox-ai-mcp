# x64dbg: the MCP plugin for the Windows debugger x64dbg (duty1g/x64dbg-mcp-server, MIT, Zig), built here from the
# reviewed tag with our patch (patches/: no fallback to every interface for a mistyped bind address, the token compared
# in constant time, upstream's own later fixes of the JSON writer and of the single-threaded build). x64dbg and the
# plugin run on Windows, in a VM of yours: this image only CARRIES the two plugin files, each with its SHA-256
# (/opt/x64dbg-mcp/x64dbg-MCP-Server.dp64 for x64dbg, .dp32 for x32dbg) - what `sandbox-ai mcp endpoint x64dbg files`
# hands you - and src/server.py, which lists the plugin's tools and refuses every call. The prebuilt zips of upstream's
# releases are never used. See PROVENANCE.md for the audit.
ARG DEBIAN_IMAGE=docker.io/library/debian:trixie-slim@sha256:62bd423aeee912639ca8ee681c2b762cb3e25137e0a92b20be455898a9f034ad

# --- the plugin, our build ---
FROM ${DEBIAN_IMAGE} AS build
# Zig 0.14.1 (2025-05-21; upstream's build.zig.zon names 0.14.0 as its minimum, its CI uses 0.14.0): the Zig project's
# own wheel on PyPI (ziglang/zig-pypi repackages the tarballs of ziglang.org, which was not reachable where this pin
# was made), by the SHA-256 PyPI publishes - the way toolchains/zig pins Zig. Only its zig and lib/ are used.
ARG ZIG_WHEEL_URL=https://files.pythonhosted.org/packages/9d/ef/494f128ea7ec3345850bbd75d2cb7b987006fb5601c37543e8fa83e5e3d4/ziglang-0.14.1-py3-none-manylinux_2_12_x86_64.manylinux2010_x86_64.musllinux_1_1_x86_64.whl
ARG ZIG_WHEEL_SHA256=6eb9d4d759b292c83810dbee2e9e8e3fbfbf01d864e6e9811bae711fd74e1c2f
# Tag v1.7 of duty1g/x64dbg-mcp-server, 2026-11-03 ("fix(bookmark): use correct bookmarkset command, bump v1.7"): 23
# days old on 2026-11-26. v1.8 (2026-11-15) and v1.9 (2026-11-22) are younger than 14 days and fix no security
# problem (PROVENANCE.md); the two of their fixes that matter for robustness are in our patch.
ARG X64DBG_MCP_COMMIT=e26dc6a639b39b6c8e1e9551ef9a75d59b0e248a
RUN apt-get update \
 && apt-get install -y --no-install-recommends git=1:2.47.3-0+deb13u1 ca-certificates=20250419+deb13u1 \
      python3=3.13.5-1 \
 && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:${ZIG_WHEEL_SHA256} ${ZIG_WHEEL_URL} /build/ziglang-0.14.1.whl
COPY x64dbg-mcp-files.sha256 tools_from_source.py plugin-tools.json check_plugin.py /build/
COPY patches/ /build/patches/
ENV HOME=/build/home ZIG_GLOBAL_CACHE_DIR=/build/zig-global ZIG_LOCAL_CACHE_DIR=/build/zig-local
RUN python3 -I -c "import sys, zipfile; z = zipfile.ZipFile(sys.argv[1]); [z.extract(n, sys.argv[2]) for n in z.namelist() if n.startswith(('ziglang/zig', 'ziglang/lib/', 'ziglang/LICENSE'))]" \
      /build/ziglang-0.14.1.whl /build/zig-0.14.1 \
 && rm /build/ziglang-0.14.1.whl \
 && chmod 0755 /build/zig-0.14.1/ziglang/zig \
 && mkdir -p /build/home \
 && test "$(/build/zig-0.14.1/ziglang/zig version)" = "0.14.1"
# The commit, then every file the build reads by its reviewed SHA-256 (and nothing else under src/); the tools the
# source registers must be plugin-tools.json (what tools.json, the smoke spec and sandbox-ai's rules rest on). The
# unpatched tree is kept for the compare stage below.
RUN git init --quiet /src \
 && git -C /src fetch --quiet --depth 1 https://github.com/duty1g/x64dbg-mcp-server.git ${X64DBG_MCP_COMMIT} \
 && git -C /src checkout --quiet FETCH_HEAD \
 && test "$(git -C /src rev-parse HEAD)" = "${X64DBG_MCP_COMMIT}" \
 && cd /src \
 && sha256sum --check --strict --quiet /build/x64dbg-mcp-files.sha256 \
 && find src -type f | sort > /tmp/found \
 && awk '{print $2}' /build/x64dbg-mcp-files.sha256 | grep '^src/' | sort > /tmp/reviewed \
 && diff -u /tmp/reviewed /tmp/found \
 && python3 -I /build/tools_from_source.py src/mcp/tools.zig | diff -u /build/plugin-tools.json - \
 && rm -rf .git .github logo.png SKILL.md README.md .gitignore \
 && cp -a /src /src-upstream
# Our build: patched, ReleaseSafe (Zig's safety checks on: a sample's malformed PE headers end in a panic, never in
# memory corruption inside x64dbg), twice from clean caches and compared (a reproducible build), each DLL checked
# (machine, exports, imports), each file with its SHA-256.
RUN cd /src \
 && git apply --whitespace=nowarn /build/patches/0001-sandbox-ai-mcp.patch \
 && /build/zig-0.14.1/ziglang/zig build test \
 && /build/zig-0.14.1/ziglang/zig build -Doptimize=ReleaseSafe --prefix /build/out \
 && rm -rf /build/zig-global /build/zig-local /src/.zig-cache /src/zig-out \
 && /build/zig-0.14.1/ziglang/zig build -Doptimize=ReleaseSafe --prefix /build/again \
 && cmp /build/out/x64/plugins/x64dbg-MCP-Server.dp64 /build/again/x64/plugins/x64dbg-MCP-Server.dp64 \
 && cmp /build/out/x32/plugins/x64dbg-MCP-Server.dp32 /build/again/x32/plugins/x64dbg-MCP-Server.dp32 \
 && python3 -I /build/check_plugin.py /build/out/x64/plugins/x64dbg-MCP-Server.dp64 x64 \
      /build/out/x32/plugins/x64dbg-MCP-Server.dp32 x86 \
 && mkdir -p /build/plugin \
 && cp /build/out/x64/plugins/x64dbg-MCP-Server.dp64 /build/out/x32/plugins/x64dbg-MCP-Server.dp32 /build/plugin/ \
 && cd /build/plugin \
 && sha256sum x64dbg-MCP-Server.dp64 > x64dbg-MCP-Server.dp64.sha256 \
 && sha256sum x64dbg-MCP-Server.dp32 > x64dbg-MCP-Server.dp32.sha256

# --- not part of the image: the unpatched tag as upstream may have built it (upstream's CI: ReleaseFast with Zig
# 0.14.0; its zip's sizes look like ReleaseSafe or Debug), each mode with Zig 0.14.0 and 0.14.1, in /compare, for the
# comparison with the plugin files of upstream's release zip (the workflow builds this stage on its own: docker
# buildx build --target compare; the zip is data there, hashed, never run) ---
FROM ${DEBIAN_IMAGE} AS compare
ARG ZIG_0140_WHEEL_URL=https://files.pythonhosted.org/packages/43/6b/351deeaec1dc94fa2e8a51a20c77ab71738209d0f8b929b0dd1621dcefb9/ziglang-0.14.0-py3-none-manylinux_2_12_x86_64.manylinux2010_x86_64.musllinux_1_1_x86_64.whl
ARG ZIG_0140_WHEEL_SHA256=cd7ae02ac7b320937e920ea37f05194fbf3ac354faa7116a561f8118fb9c0210
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3=3.13.5-1 \
 && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:${ZIG_0140_WHEEL_SHA256} ${ZIG_0140_WHEEL_URL} /build/ziglang-0.14.0.whl
COPY --from=build /build/zig-0.14.1/ /build/zig-0.14.1/
COPY --from=build /src-upstream/ /src/
ENV HOME=/build/home ZIG_GLOBAL_CACHE_DIR=/build/zig-global ZIG_LOCAL_CACHE_DIR=/build/zig-local
RUN python3 -I -c "import sys, zipfile; z = zipfile.ZipFile(sys.argv[1]); [z.extract(n, sys.argv[2]) for n in z.namelist() if n.startswith(('ziglang/zig', 'ziglang/lib/'))]" \
      /build/ziglang-0.14.0.whl /build/zig-0.14.0 \
 && chmod 0755 /build/zig-0.14.0/ziglang/zig \
 && mkdir -p /build/home \
 && cd /src \
 && for version in 0.14.0 0.14.1; do for mode in ReleaseFast ReleaseSafe Debug; do \
      rm -rf /build/zig-global /build/zig-local .zig-cache zig-out \
      && /build/zig-${version}/ziglang/zig build -Doptimize=${mode} --prefix /compare/${version}-${mode} || exit 1; \
    done; done

# --- the image: the plugin files, server.py ---
FROM ${DEBIAN_IMAGE}
LABEL org.opencontainers.image.source="https://github.com/c0decave/sandbox-ai-mcp" \
      org.opencontainers.image.title="sandbox-ai-mcp-x64dbg" \
      org.opencontainers.image.description="The x64dbg MCP plugin (duty1g/x64dbg-mcp-server 1.7, patched, built from source) for x64dbg in your Windows VM; this image only carries it (MCP over stdio refuses every call)" \
      org.opencontainers.image.licenses="MIT"
RUN apt-get update \
 && apt-get install -y --no-install-recommends tini=0.19.0-3+b8 python3=3.13.5-1 \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log
COPY --from=build /build/plugin/ /opt/x64dbg-mcp/
COPY patches/0001-sandbox-ai-mcp.patch plugin-tools.json /opt/x64dbg-mcp/
COPY src/server.py /opt/x64dbg-mcp/server.py
COPY LICENSES/ /usr/share/doc/sandbox-ai-mcp-x64dbg/
# The checksum files name the plugin where it is now; the server starts and lists the plugin's tools.
RUN cd /opt/x64dbg-mcp \
 && sed -i 's#  #  /opt/x64dbg-mcp/#' x64dbg-MCP-Server.dp64.sha256 x64dbg-MCP-Server.dp32.sha256 \
 && sha256sum --check --strict x64dbg-MCP-Server.dp64.sha256 x64dbg-MCP-Server.dp32.sha256 \
 && python3 -I -m py_compile /opt/x64dbg-mcp/server.py && rm -rf /opt/x64dbg-mcp/__pycache__ \
 && printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | python3 -I /opt/x64dbg-mcp/server.py \
      | grep -q '"ExecuteDebuggerCommand"' \
 && useradd --uid 10001 --user-group --no-create-home --home-dir /tmp --shell /usr/sbin/nologin mcp
ENV HOME=/tmp
# No network, so no /etc/hosts of its own; the usual mount targets exist in every image (a read-only rootfs under
# Bubblewrap cannot create them).
RUN mkdir -p -m 0755 /work /work_ro /work_rw /app /srv
USER 10001:10001
WORKDIR /tmp
# tini is PID 1 where nothing else is (no host init needed) and reaps; -s: also where it is not PID 1. The program by
# its absolute path: sandbox-ai's Bubblewrap form takes no PATH lookup.
ENTRYPOINT ["/usr/bin/tini", "-s", "--", "/usr/bin/python3", "-I", "-u", "/opt/x64dbg-mcp/server.py"]
