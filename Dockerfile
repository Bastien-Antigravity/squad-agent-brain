# === BUILD STAGE (Compile CGO libunilog.so, libdistconf.so, libsafesocket.so) ===
FROM golang:1.26-bookworm AS go-builder

WORKDIR /workspace

RUN apt-get update && apt-get install -y --no-install-recommends git gcc libc6-dev ca-certificates && \
    rm -rf /var/lib/apt/lists/*

ENV GOPRIVATE="github.com/Bastien-Antigravity/*" \
    GOWORK=off

COPY fleet-ffi.lock /workspace/fleet-ffi.lock

RUN --mount=type=secret,id=fleet_token \
    set -eu; \
    if [ -s /run/secrets/fleet_token ]; then \
      export GIT_CONFIG_GLOBAL=/tmp/fleet.gitconfig; \
      TOKEN=$(tr -d '[:space:]' < /run/secrets/fleet_token); \
      git config --file "$GIT_CONFIG_GLOBAL" url."https://x-access-token:${TOKEN}@github.com/Bastien-Antigravity/".insteadOf "https://github.com/Bastien-Antigravity/"; \
    fi; \
    trap 'rm -f /tmp/fleet.gitconfig' EXIT; \
    . /workspace/fleet-ffi.lock; \
    test -n "${UNIVERSAL_LOGGER_SHA}" && test -n "${MICROSERVICE_TOOLBOX_SHA}" && test -n "${DISTRIBUTED_CONFIG_SHA}" && test -n "${SAFE_SOCKET_SHA}"; \
    retry() { n=0; until "$@"; do n=$((n + 1)); [ "$n" -ge 4 ] && return 1; echo "Download failed (attempt $n/4), retrying in $((n * 5))s..." >&2; sleep $((n * 5)); done; }; \
    git init /workspace/universal-logger && \
    retry git -C /workspace/universal-logger fetch --depth 1 https://github.com/Bastien-Antigravity/universal-logger.git "${UNIVERSAL_LOGGER_SHA}" && \
    git -C /workspace/universal-logger checkout FETCH_HEAD && \
    git init /workspace/distributed-config && \
    retry git -C /workspace/distributed-config fetch --depth 1 https://github.com/Bastien-Antigravity/distributed-config.git "${DISTRIBUTED_CONFIG_SHA}" && \
    git -C /workspace/distributed-config checkout FETCH_HEAD && \
    git init /workspace/safe-socket && \
    retry git -C /workspace/safe-socket fetch --depth 1 https://github.com/Bastien-Antigravity/safe-socket.git "${SAFE_SOCKET_SHA}" && \
    git -C /workspace/safe-socket checkout FETCH_HEAD && \
    git init /workspace/microservice-toolbox && \
    retry git -C /workspace/microservice-toolbox fetch --depth 1 https://github.com/Bastien-Antigravity/microservice-toolbox.git "${MICROSERVICE_TOOLBOX_SHA}" && \
    git -C /workspace/microservice-toolbox checkout FETCH_HEAD && \
    (cd /workspace/universal-logger && retry go mod download && go mod verify && CGO_ENABLED=1 CGO_CFLAGS="-D_GNU_SOURCE -std=gnu11" go build -v -buildmode=c-shared -o /workspace/libunilog.so ./src/cgo_bridge && cp /workspace/universal-logger/VERSION.txt /workspace/universal-logger/unilog/python/VERSION.txt && cp /workspace/libunilog.so /workspace/universal-logger/unilog/python/unilog/libunilog.so && cp /workspace/libunilog.h /workspace/universal-logger/unilog/python/unilog/libunilog.h) && \
    (cd /workspace/distributed-config && retry go mod download && go mod verify && CGO_ENABLED=1 CGO_CFLAGS="-D_GNU_SOURCE -std=gnu11" go build -v -buildmode=c-shared -o /workspace/libdistconf.so ./cmd/libdistconf) && \
    (cd /workspace/safe-socket && retry go mod download && go mod verify && CGO_ENABLED=1 CGO_CFLAGS="-D_GNU_SOURCE -std=gnu11" go build -v -buildmode=c-shared -o /workspace/libsafesocket.so ./cmd/libsafesocket)

# === RUST TOOLCHAIN STAGE ===
FROM rust:1.91-slim-bookworm AS rust-toolchain

# === PYTHON RUNTIME STAGE ===
FROM python:3.12-slim-bookworm

WORKDIR /app

LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/squad-agent-brain"

# Install polyglot system runtime & verification dependencies (Python, C/C++, Go, Rust, Protobuf, Cap'n Proto)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake git netcat-openbsd protobuf-compiler capnproto ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*'

# Copy Go and Rust toolchains so autonomous agents & AutoRepair can run go test / cargo check inside Docker
COPY --from=go-builder /usr/local/go /usr/local/go
COPY --from=rust-toolchain /usr/local/cargo /usr/local/cargo
COPY --from=rust-toolchain /usr/local/rustup /usr/local/rustup

ENV RUSTUP_HOME=/usr/local/rustup
ENV CARGO_HOME=/usr/local/cargo
ENV VIRTUAL_ENV=/app/.venv
ENV PATH="/app/.venv/bin:/usr/local/go/bin:/usr/local/cargo/bin:${PATH}"

# Install compiled FFI shared libraries and ecosystem Python packages from builder stage
COPY --from=go-builder /workspace/libunilog.so /usr/local/lib/libunilog.so
COPY --from=go-builder /workspace/libdistconf.so /usr/local/lib/libdistconf.so
COPY --from=go-builder /workspace/libsafesocket.so /usr/local/lib/libsafesocket.so
RUN ldconfig

COPY --from=go-builder /workspace/microservice-toolbox/python /tmp/microservice-toolbox-python
COPY --from=go-builder /workspace/universal-logger/unilog/python /tmp/unilog-python
COPY --from=go-builder /workspace/distributed-config/distconf/python /tmp/distconf-python
COPY --from=go-builder /workspace/safe-socket/safesock/python /tmp/safesock-python

# Create isolated local .venv and install service + pinned ecosystem packages via python -m pip
COPY requirements.txt .
RUN python3 -m venv "$VIRTUAL_ENV" && \
    grep -v "git+https://github.com/Bastien-Antigravity" requirements.txt > /tmp/requirements.txt && \
    "$VIRTUAL_ENV/bin/python" -m pip install --no-cache-dir --upgrade pip setuptools wheel && \
    "$VIRTUAL_ENV/bin/python" -m pip install --no-cache-dir --retries 5 --timeout 60 -r /tmp/requirements.txt && \
    "$VIRTUAL_ENV/bin/python" -m pip install --no-cache-dir /tmp/microservice-toolbox-python /tmp/unilog-python /tmp/distconf-python /tmp/safesock-python && \
    rm -rf /tmp/requirements.txt /tmp/microservice-toolbox-python /tmp/unilog-python /tmp/distconf-python /tmp/safesock-python

# Copy service source code (including VERSION.txt)
COPY . .

# Preload libunilog.so to prevent static TLS block exhaustion in glibc dlopen; export FFI paths
ENV LD_PRELOAD=/usr/local/lib/libunilog.so
ENV LIBUNILOG_PATH=/usr/local/lib/libunilog.so
ENV LIBDISTCONF_PATH=/usr/local/lib/libdistconf.so
ENV LIBSAFESOCKET_PATH=/usr/local/lib/libsafesocket.so

# Set entrypoint
ENTRYPOINT ["/app/.venv/bin/python", "main.py"]
CMD ["squad-agent", "--daemon"]
