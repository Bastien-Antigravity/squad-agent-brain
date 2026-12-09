# === BUILD STAGE (Compile CGO libunilog.so) ===
FROM golang:1.25-bookworm AS go-builder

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
    test -n "${UNIVERSAL_LOGGER_SHA}" && test -n "${MICROSERVICE_TOOLBOX_SHA}"; \
    git init /workspace/universal-logger && \
    git -C /workspace/universal-logger fetch --depth 1 https://github.com/Bastien-Antigravity/universal-logger.git "${UNIVERSAL_LOGGER_SHA}" && \
    git -C /workspace/universal-logger checkout FETCH_HEAD && \
    git init /workspace/microservice-toolbox && \
    git -C /workspace/microservice-toolbox fetch --depth 1 https://github.com/Bastien-Antigravity/microservice-toolbox.git "${MICROSERVICE_TOOLBOX_SHA}" && \
    git -C /workspace/microservice-toolbox checkout FETCH_HEAD && \
    cd /workspace/universal-logger && \
    go mod download && \
    go mod verify && \
    CGO_ENABLED=1 CGO_CFLAGS="-D_GNU_SOURCE -std=gnu11" go build -v -buildmode=c-shared -o /workspace/libunilog.so ./src/cgo_bridge

# === PYTHON RUNTIME STAGE ===
FROM python:3.12-slim-bookworm

WORKDIR /app

LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/squad-agent-brain"

# Install system runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential git netcat-openbsd \
    && rm -rf /var/lib/apt/lists/*

# Install compiled libunilog.so and ecosystem Python packages from builder stage
COPY --from=go-builder /workspace/libunilog.so /usr/local/lib/libunilog.so
RUN ldconfig

COPY --from=go-builder /workspace/microservice-toolbox/python /tmp/microservice-toolbox-python
COPY --from=go-builder /workspace/universal-logger/unilog/python /tmp/unilog-python

# Install service dependencies (filter private git URLs) and local ecosystem packages
COPY requirements.txt .
RUN grep -v "git+https://github.com/Bastien-Antigravity" requirements.txt > /tmp/requirements.txt && \
    pip install --no-cache-dir -r /tmp/requirements.txt && \
    pip install --no-cache-dir /tmp/microservice-toolbox-python /tmp/unilog-python && \
    rm -rf /tmp/requirements.txt /tmp/microservice-toolbox-python /tmp/unilog-python

# Copy service source code (including VERSION.txt)
COPY . .

# Preload libunilog.so to prevent static TLS block exhaustion in glibc dlopen
ENV LD_PRELOAD=/usr/local/lib/libunilog.so
ENV LIBUNILOG_PATH=/usr/local/lib/libunilog.so

# Set entrypoint
ENTRYPOINT ["python", "main.py"]
CMD ["squad-agent", "--daemon"]
