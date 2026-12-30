#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Shared filesystem helpers, workspace/Cargo/Go-work registration utilities, OpenMFE Web
Component bundle builder, multi-stage Docker/CI/Makefile common file generator, and BDD
specification emitter for Bastien-Antigravity microservice scaffolding.

DATA FLOW:
1. Input: Target service directory, service slug, language, port, layer, and brain path.
2. Logic: Resolves workspace boundaries, renders portable Dockerfiles/workflows/CMakeLists,
   emits Gherkin BDD specs, and updates domain standalone.yaml + inventory registries.
3. Output: Standardized cross-language repository infrastructure files.

KEY PARAMETERS:
- target_dir: Destination repository directory for the scaffolded microservice.
- name: Kebab-case microservice identifier.
- lang: Target implementation language ('go', 'python', 'rust', 'cpp').
"""

from os import symlink as osSymlink
from os.path import relpath as osPathRelpath
from pathlib import Path as pathPath
from typing import Any as typeAny, Dict as typeDict

from .mfe_bdd_templates import generate_bdd_spec_impl, generate_openmfe_component_js
from .workspace_wiring import (
    _discover_rust_library_crates,
    _is_core_workspace,
    _is_external_domain_workspace,
    _register_in_cargo_config,
    _register_in_go_work,
    _resolve_brain_name,
    _to_pascal_case,
    ensure_git_repo_initialized,
    register_sandbox_service,
    resolve_workspace_root,
)

# -----------------------------------------------------------------------------------------------

_logger: typeAny = None


def _get_logger() -> typeAny:
    """Lazily resolves the 08-Squad-Agent UniLog singleton from src.bootstrap."""
    global _logger
    if _logger is None:
        import src.bootstrap as bootstrap
        _logger = bootstrap.logger
    return _logger


# -----------------------------------------------------------------------------------------------

_DEFAULT_FFI_SHAS: typeDict[str, str] = {
    "SAFE_SOCKET_SHA": "01b0b0980b2d160af3e2a85829a6bc3c6bf64d8e",
    "DISTRIBUTED_CONFIG_SHA": "457847d269834b46ac058049743065c5d0f1dd39",
    "FLEXIBLE_LOGGER_SHA": "aa17cb8f150ec323f7af0008b8b77c6d1c40f9ec",
    "UNIVERSAL_LOGGER_SHA": "8659b458a0d764a51295cd3c2cdcff7bc1c88786",
    "MICROSERVICE_TOOLBOX_SHA": "b272e2fb1211f93908d68a5f771755cdbcde17f5",
}


def load_fleet_ffi_shas() -> typeDict[str, str]:
    """Loads canonical 40-char library commit SHAs from 08-Squad-Agent/fleet-ffi.lock with pinned defaults."""
    shas = dict(_DEFAULT_FFI_SHAS)
    lock_path = pathPath(__file__).resolve().parents[3] / "fleet-ffi.lock"
    try:
        raw_text = lock_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return shas
    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        key = key.strip()
        val = val.strip()
        if key in shas and len(val) == 40:
            shas[key] = val
    return shas


# -----------------------------------------------------------------------------------------------


def render_fleet_ffi_lock(shas: typeDict[str, str]) -> str:
    """Renders canonical fleet-ffi.lock contents for scaffolded Python/C++ services."""
    lines = ["# Canonical pinned FFI & cross-repo library revisions (auto-synced by FleetCommander)"]
    for key in _DEFAULT_FFI_SHAS:
        lines.append(f"{key}={shas.get(key, _DEFAULT_FFI_SHAS[key])}")
    return "\n".join(lines) + "\n"


# -----------------------------------------------------------------------------------------------

def create_file(path: pathPath, content: str, dry_run: bool = False) -> None:
    """Creates a file with parent directory creation, respecting dry-run mode."""
    if dry_run:
        _get_logger().info(f"Scaffolder : [DRY-RUN] Would create file: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    _get_logger().info(f"Scaffolder : ✅ Created: {path}")
# -----------------------------------------------------------------------------------------------

def create_symlink(target_path: pathPath, link_target: str, dry_run: bool = False) -> None:
    """Creates a symbolic link, respecting dry-run mode."""
    if dry_run:
        _get_logger().info(f"Scaffolder : [DRY-RUN] Would symlink: {target_path} -> {link_target}")
        return
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.is_symlink() or target_path.exists():
        target_path.unlink()
    osSymlink(link_target, target_path)
    _get_logger().info(f"Scaffolder : 🔗 Symlinked: {target_path} -> {link_target}")
# -----------------------------------------------------------------------------------------------

def generate_common_files(
    target_dir: pathPath,
    name: str,
    lang: str,
    port: int,
    desc: str,
    dry_run: bool,
    layer: str = "L3",
    fleet_mode: str = "local"
) -> None:
    """Generates files mandatory across all languages: Dockerfile, compose, AGENTS.md, etc."""
    cap_name = name.replace("-", "_")
    workspace_root = resolve_workspace_root()

    # Resolve standalone.yaml symlink target dynamically so external L3/L4/L5 repos never get dangling links
    brain_root_candidate = target_dir.parent.parent if target_dir.parent.name == "06-Microservices" else None
    parent_standalone = target_dir.parent / "standalone.yaml"
    if brain_root_candidate and (
        (brain_root_candidate / "standalone.yaml").exists()
        or (brain_root_candidate / "standalone.yaml").is_symlink()
    ):
        standalone_link_target = "../../standalone.yaml"
    elif (
        parent_standalone.is_file()
        and not parent_standalone.is_symlink()
        and not _is_core_workspace(target_dir, workspace_root)
    ):
        standalone_link_target = "../standalone.yaml"
    else:
        if fleet_mode == "docker":
            cfg_rel_parts = ("docker-deployment", "modes", "docker", "config", "host-bridge.yaml")
            fallback_rel_target = "../docker-deployment/modes/docker/config/host-bridge.yaml"
        else:
            cfg_rel_parts = ("docker-deployment", "modes", "local", "config", "native.yaml")
            fallback_rel_target = "../docker-deployment/modes/local/config/native.yaml"
        fleet_cfg_candidates = [
            workspace_root.joinpath(*cfg_rel_parts),
            target_dir.parent.joinpath(*cfg_rel_parts),
        ]
        fleet_cfg = next((c for c in fleet_cfg_candidates if c.is_file()), None)
        if fleet_cfg is not None:
            try:
                standalone_link_target = osPathRelpath(str(fleet_cfg), str(target_dir.resolve()))
            except ValueError:
                standalone_link_target = str(fleet_cfg.resolve())
        else:
            standalone_link_target = fallback_rel_target

    # 1. Dockerfile (Multi-stage lockfile-reproducible build compliant with 12-Docker-Deployment-Standards.md)
    ffi_shas = load_fleet_ffi_shas()
    if lang == "go":
        dockerfile = f"""# === BUILD STAGE ===
FROM golang:1.26-alpine AS builder

LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/{name}"

RUN apk add --no-cache git ca-certificates tzdata

ENV GOPRIVATE="github.com/Bastien-Antigravity/*" \\
    GOWORK=off

WORKDIR /src
COPY go.mod go.sum ./
RUN --mount=type=secret,id=fleet_token \\
    set -eu; \\
    if [ -s /run/secrets/fleet_token ]; then \\
      export GIT_CONFIG_GLOBAL=/tmp/fleet.gitconfig; \\
      TOKEN=$(tr -d '[:space:]' < /run/secrets/fleet_token); \\
      git config --file "$GIT_CONFIG_GLOBAL" url."https://x-access-token:${{TOKEN}}@github.com/Bastien-Antigravity/".insteadOf "https://github.com/Bastien-Antigravity/"; \\
    fi; \\
    trap 'rm -f /tmp/fleet.gitconfig' EXIT; \\
    retry() {{ n=0; until "$@"; do n=$((n + 1)); [ "$n" -ge 4 ] && return 1; echo "Download failed (attempt $n/4), retrying in $((n * 5))s..." >&2; sleep $((n * 5)); done; }}; \\
    retry go mod download && \\
    go mod verify

COPY . .

RUN VERSION=$(tr -d '[:space:]' < VERSION.txt) && test -n "${{VERSION}}" && \\
    CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w -X 'github.com/Bastien-Antigravity/microservice-toolbox/go/pkg/version.BuildVersion=${{VERSION}}'" -o /{name}-bin ./cmd/{name}

# === RUNTIME STAGE ===
FROM alpine:3.20

LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/{name}"

RUN apk add --no-cache ca-certificates tzdata

WORKDIR /{name}

COPY --from=builder /{name}-bin /{name}/{name}
COPY --from=builder /src/VERSION.txt ./VERSION.txt

ENTRYPOINT ["/{name}/{name}"]
"""
    elif lang == "rust":
        dockerfile = f"""# === BUILD STAGE ===
FROM rust:1.91-alpine AS builder

LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/{name}"

RUN apk add --no-cache musl-dev gcc git

WORKDIR /workspace/{name}
COPY . .

RUN set -eu; \\
    retry() {{ n=0; until "$@"; do n=$((n + 1)); [ "$n" -ge 4 ] && return 1; echo "Download failed (attempt $n/4), retrying in $((n * 5))s..." >&2; sleep $((n * 5)); done; }}; \\
    if [ -f Cargo.lock ]; then retry cargo fetch --locked && cargo build --release --locked; else retry cargo fetch && cargo build --release; fi

# === RUNTIME STAGE ===
FROM alpine:3.20

LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/{name}"

RUN apk add --no-cache ca-certificates tzdata

WORKDIR /{name}

COPY --from=builder /workspace/{name}/target/release/{name} /{name}/{name}
COPY --from=builder /workspace/{name}/VERSION.txt ./VERSION.txt

ENTRYPOINT ["/{name}/{name}"]
"""
    elif lang == "cpp":
        create_file(target_dir / "fleet-ffi.lock", render_fleet_ffi_lock(ffi_shas), dry_run)
        dockerfile = f"""# === BUILD STAGE (Compile CGO shared libraries + C++ binary) ===
FROM golang:1.26-alpine AS go-builder

LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/{name}"

WORKDIR /workspace
RUN apk add --no-cache git gcc musl-dev libc-dev ca-certificates

ENV GOPRIVATE="github.com/Bastien-Antigravity/*" \\
    GOWORK=off

COPY fleet-ffi.lock /workspace/fleet-ffi.lock
RUN --mount=type=secret,id=fleet_token \\
    set -eu; \\
    if [ -s /run/secrets/fleet_token ]; then \\
      export GIT_CONFIG_GLOBAL=/tmp/fleet.gitconfig; \\
      TOKEN=$(tr -d '[:space:]' < /run/secrets/fleet_token); \\
      git config --file "$GIT_CONFIG_GLOBAL" url."https://x-access-token:${{TOKEN}}@github.com/Bastien-Antigravity/".insteadOf "https://github.com/Bastien-Antigravity/"; \\
    fi; \\
    trap 'rm -f /tmp/fleet.gitconfig' EXIT; \\
    . /workspace/fleet-ffi.lock; \\
    test -n "${{MICROSERVICE_TOOLBOX_SHA}}" && test -n "${{DISTRIBUTED_CONFIG_SHA}}" && test -n "${{UNIVERSAL_LOGGER_SHA}}"; \\
    retry() {{ n=0; until "$@"; do n=$((n + 1)); [ "$n" -ge 4 ] && return 1; echo "Download failed (attempt $n/4), retrying in $((n * 5))s..." >&2; sleep $((n * 5)); done; }}; \\
    git init /workspace/microservice-toolbox && \\
    retry git -C /workspace/microservice-toolbox fetch --depth 1 https://github.com/Bastien-Antigravity/microservice-toolbox.git "${{MICROSERVICE_TOOLBOX_SHA}}" && \\
    git -C /workspace/microservice-toolbox checkout FETCH_HEAD && \\
    git init /workspace/distributed-config && \\
    retry git -C /workspace/distributed-config fetch --depth 1 https://github.com/Bastien-Antigravity/distributed-config.git "${{DISTRIBUTED_CONFIG_SHA}}" && \\
    git -C /workspace/distributed-config checkout FETCH_HEAD && \\
    git init /workspace/universal-logger && \\
    retry git -C /workspace/universal-logger fetch --depth 1 https://github.com/Bastien-Antigravity/universal-logger.git "${{UNIVERSAL_LOGGER_SHA}}" && \\
    git -C /workspace/universal-logger checkout FETCH_HEAD && \\
    cd /workspace/distributed-config && retry go mod download && go mod verify && CGO_ENABLED=1 go build -buildmode=c-shared -o /workspace/libdistconf.so ./cmd/libdistconf && \\
    cd /workspace/universal-logger && retry go mod download && go mod verify && CGO_ENABLED=1 go build -buildmode=c-shared -o /workspace/libunilog.so ./src/cgo_bridge

FROM alpine:3.20 AS cpp-builder
RUN apk add --no-cache g++ make
WORKDIR /workspace
COPY --from=go-builder /workspace/microservice-toolbox /workspace/microservice-toolbox
COPY --from=go-builder /workspace/libdistconf.so /usr/local/lib/libdistconf.so
COPY --from=go-builder /workspace/distributed-config/distconf/libdistconf /workspace/distributed-config/distconf/libdistconf
WORKDIR /workspace/{name}
COPY . .
RUN VERSION=$(tr -d '[:space:]' < VERSION.txt) && test -n "${{VERSION}}" && \\
    g++ -std=c++17 -O2 -Wall -Wextra -DAPP_VERSION=\\"${{VERSION}}\\" -Isrc -I/workspace/microservice-toolbox/cpp/include -I/workspace/distributed-config/distconf/libdistconf src/main.cpp -o /{name}-bin -L/usr/local/lib -ldistconf

# === RUNTIME STAGE ===
FROM alpine:3.20
LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/{name}"
RUN apk add --no-cache ca-certificates tzdata libstdc++
WORKDIR /{name}
COPY --from=go-builder /workspace/libdistconf.so /usr/local/lib/libdistconf.so
COPY --from=go-builder /workspace/libunilog.so /usr/local/lib/libunilog.so
COPY --from=cpp-builder /{name}-bin /{name}/{name}
COPY --from=cpp-builder /workspace/{name}/VERSION.txt ./VERSION.txt
ENTRYPOINT ["/{name}/{name}"]
"""
    else:
        create_file(target_dir / "fleet-ffi.lock", render_fleet_ffi_lock(ffi_shas), dry_run)
        dockerfile = f"""# === BUILD STAGE (Compile CGO libunilog.so) ===
FROM golang:1.26-alpine AS go-builder

LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/{name}"

WORKDIR /workspace

RUN apk add --no-cache git gcc musl-dev libc-dev ca-certificates

ENV GOPRIVATE="github.com/Bastien-Antigravity/*" \\
    GOWORK=off

COPY fleet-ffi.lock /workspace/fleet-ffi.lock

RUN --mount=type=secret,id=fleet_token \\
    set -eu; \\
    if [ -s /run/secrets/fleet_token ]; then \\
      export GIT_CONFIG_GLOBAL=/tmp/fleet.gitconfig; \\
      TOKEN=$(tr -d '[:space:]' < /run/secrets/fleet_token); \\
      git config --file "$GIT_CONFIG_GLOBAL" url."https://x-access-token:${{TOKEN}}@github.com/Bastien-Antigravity/".insteadOf "https://github.com/Bastien-Antigravity/"; \\
    fi; \\
    trap 'rm -f /tmp/fleet.gitconfig' EXIT; \\
    . /workspace/fleet-ffi.lock; \\
    test -n "${{UNIVERSAL_LOGGER_SHA}}" && test -n "${{MICROSERVICE_TOOLBOX_SHA}}"; \\
    retry() {{ n=0; until "$@"; do n=$((n + 1)); [ "$n" -ge 4 ] && return 1; echo "Download failed (attempt $n/4), retrying in $((n * 5))s..." >&2; sleep $((n * 5)); done; }}; \\
    git init /workspace/universal-logger && \\
    retry git -C /workspace/universal-logger fetch --depth 1 https://github.com/Bastien-Antigravity/universal-logger.git "${{UNIVERSAL_LOGGER_SHA}}" && \\
    git -C /workspace/universal-logger checkout FETCH_HEAD && \\
    git init /workspace/microservice-toolbox && \\
    retry git -C /workspace/microservice-toolbox fetch --depth 1 https://github.com/Bastien-Antigravity/microservice-toolbox.git "${{MICROSERVICE_TOOLBOX_SHA}}" && \\
    git -C /workspace/microservice-toolbox checkout FETCH_HEAD && \\
    cd /workspace/universal-logger && \\
    retry go mod download && \\
    go mod verify && \\
    CGO_ENABLED=1 go build -buildmode=c-shared -o /workspace/libunilog.so ./src/cgo_bridge && \\
    cp /workspace/universal-logger/VERSION.txt /workspace/universal-logger/unilog/python/VERSION.txt && \\
    cp /workspace/libunilog.so /workspace/universal-logger/unilog/python/unilog/libunilog.so && \\
    cp /workspace/libunilog.h /workspace/universal-logger/unilog/python/unilog/libunilog.h

# === PYTHON RUNTIME STAGE ===
FROM python:3.12-alpine

LABEL org.opencontainers.image.source="https://github.com/Bastien-Antigravity/{name}"

RUN apk add --no-cache ca-certificates tzdata git build-base

WORKDIR /{name}

ENV VIRTUAL_ENV="/{name}/.venv" \\
    PATH="/{name}/.venv/bin:${{PATH}}"

# Install compiled libunilog.so and pinned ecosystem Python packages from builder stage
COPY --from=go-builder /workspace/libunilog.so /usr/local/lib/libunilog.so
COPY --from=go-builder /workspace/microservice-toolbox/python /tmp/microservice-toolbox/python
COPY --from=go-builder /workspace/universal-logger/unilog/python /tmp/unilog-python

# Create isolated local .venv and install service + pinned ecosystem packages via python -m pip
COPY requirements.txt .
RUN python3 -m venv "$VIRTUAL_ENV" && \\
    grep -v "git+https://github.com/Bastien-Antigravity" requirements.txt > /tmp/requirements.txt && \\
    "$VIRTUAL_ENV/bin/python" -m pip install --no-cache-dir --upgrade pip setuptools wheel && \\
    "$VIRTUAL_ENV/bin/python" -m pip install --no-cache-dir --retries 5 --timeout 60 -r /tmp/requirements.txt && \\
    "$VIRTUAL_ENV/bin/python" -m pip install --no-cache-dir /tmp/microservice-toolbox/python /tmp/unilog-python && \\
    rm -rf /tmp/requirements.txt /tmp/microservice-toolbox /tmp/unilog-python

# Copy service source
COPY . .

ENTRYPOINT ["/{name}/.venv/bin/python", "main.py"]
"""
    create_file(target_dir / "Dockerfile", dockerfile, dry_run)
    if lang == "python":
        dockerignore = """.git
.github
.gitignore
.dockerignore
Dockerfile
docker-compose.yml
.DS_Store
.env
.env.*
.venv/
venv/
__pycache__/
*.py[cod]
.pytest_cache/
.ruff_cache/
*.egg-info/
*.log
dist/
build/
target/
"""
        create_file(target_dir / ".dockerignore", dockerignore, dry_run)

    # 2. docker-compose.yml (Local fragment)
    compose_yml = f"""services:
  {name}:
    build:
      context: .
      dockerfile: Dockerfile
    image: ghcr.io/bastien-antigravity/{name}:${{TAG:-latest}}
    container_name: {name}
    restart: unless-stopped
    ports:
      - "${{HOST_IP:-127.0.0.1}}:{port}:{port}"
    volumes:
      - ./standalone.yaml:/{name}/standalone.yaml:ro
    networks:
      - teleremote-network

networks:
  teleremote-network:
    name: teleremote-network
    external: true
"""
    create_file(target_dir / "docker-compose.yml", compose_yml, dry_run)

    # 3. AGENTS.md
    if lang == "go":
        commands_block = f"""# Build binary
go build -o bin/{name} ./cmd/{name}

# Run tests
go test -v ./...

# Run service locally
./bin/{name}"""
    elif lang == "python":
        commands_block = """# Create local .venv, stage FFI libraries, and install dependencies
make setup

# Run unit tests using local .venv only
make test

# Run lint, compliance, and unit tests
make verify

# Run service locally using local .venv
make run"""
    elif lang == "cpp":
        commands_block = f"""# Build binary
make build

# Run tests
make test

# Run service locally
./bin/{name}"""
    else:
        commands_block = f"""# Build binary
cargo build

# Run tests
cargo test

# Run service locally
./target/debug/{name}"""

    agents_md = f"""# AGENTS.md: {name}

## Service Mission & Architecture Role
`{name}` is responsible for: {desc}.

- **Exposed Capability**: `{cap_name}` (Port: `{port}`)
- **Architecture Layer**: `{layer}`
- **Shared Libraries**: `microservice-toolbox`, `universal-logger`, `distributed-config`, `safe-socket`
- **Configuration Link**: `standalone.yaml -> {standalone_link_target}`

## Key Build & Test Commands
```bash
{commands_block}
```

## AI Development & Integration Guidelines
1. **Authoritative Coding Standards**: Follow `07-Core-KMS/Role-Prompts/03-Developer/Squad/` (for Python: `Python-Integration-Specialist.md` — granular camelCase external imports, local `.venv` via `make setup`/`make verify`, and `pathlib.Path` / `.as_posix()` / `PureWindowsPath` for portable filesystem paths without manual `.replace("\\\\", "/")` or `os.sep`).
2. **Bootstrap Ritual & Cold-Path Fail-Fast Validation**: Initialized using `toolbox_bootstrap.BootstrapService("{name}")` (Go), `bootstrap_microservice` / `load_config` (Python), `load_config` (Rust), or `LoadConfig` (C++). Validate configuration and `VERSION.txt` once at boot and fail fast on missing requirements; downstream hot paths MUST trust pre-validated `AppConfig` string values without redundant re-checks or locks.
3. **Dynamic Port Resolution & Zero Silent Fallback**: Always use `appConfig.GetListenAddr("{cap_name}")` / `GetCapability("{cap_name}", &cap)`. NEVER hardcode IPs (`127.0.0.1`, `0.0.0.0`), port numbers, or `"0.0.1"` fallbacks (`VERSION.txt` is the sole version source).
4. **Encrypted Secrets**: Sensitive values stored in configurations must remain encrypted as `ENC(...)` tokens until runtime decryption via `appConfig.DecryptSecret()`.
5. **Canonical Log Levels (`flexible-logger`)**: Use only the 12 canonical levels (`NOTSET`, `DEBUG`, `STREAM`, `INFO`, `LOGON`, `LOGOUT`, `TRADE`, `SCHEDULE`, `REPORT`, `WARNING`, `ERROR`, `CRITICAL`); only `ERROR`/`CRITICAL` persist to TimescaleDB via `watchdog-agent`.
6. **Header Ritual & Section Dividers**: Begin all non-test source files with the Triple-Block header (`ESSENTIAL PROCESS`, `DATA FLOW`, `KEY PARAMETERS`) and separate methods/sections with standard horizontal dividers.
7. **Dynamic Fleet Hot-Reloading, ServiceSpec, Exchange Contracts & WireTap**: Register `OnLiveConfUpdate` / `on_live_conf_update`, publish declarative `ServiceSpec` + `Contracts` via `PublishWithLifecycle` / `publish_with_lifecycle`, expose `GET /api/v1/contracts`, and wire `wiretap` transport telemetry via `microservice-toolbox`.
"""
    create_file(target_dir / "AGENTS.md", agents_md, dry_run)

    # 4. AI-Init.md
    init_md = f"""---
microservice: {name}
type: governance
status: active
---

# ⚡ AI Initialization: {name}

> [!IMPORTANT] MANDATORY INITIALIZATION
> Copy and paste this prompt when starting a new session in this repository:
> 
> "1. Read the ecosystem map in **[[Ecosystem-Map-MOC]]**."
> "2. Load project constraints from **[[AI-Project-DNA]]**."
> "3. Restore session state from **[[AI-Session-State]]**."
> "4. **Sentinel Audit**: Run `python3 08-Squad-Agent/main.py preflight-check` and resolve any drift."
> "5. **Squad Protocol**: You are now the **Lead Developer**. Identify and hire the required **Specialists** from `07-Core-KMS/Role-Prompts/03-Developer/Squad/`."
"""
    create_file(target_dir / "AI-Init.md", init_md, dry_run)

    # 5. AI-Project-DNA.md
    dna_md = f"""# Metadata
- Version: 0.0.1
- Classification: {layer} Microservice

---
microservice: {name}
type: note
status: active
tags:
- '#service/{name}'
- '#type/note'
- '#state/active'
- '#tier/{layer.lower()}'
- '#zone/3-fleet'
---

# 🧬 Project DNA: {name}

## 🎯 High-Level Intent (BDD)
- **Goal**: {desc}
- **Behavioral Source of Truth**: [[02-Business-BDD/02-Behavior-Specs/{name}/FEAT-001-Initialization.md]]

## 🛠️ Role Specifics
- **Architect**: Ensure sovereign configuration resolution via microservice-toolbox and adherence to ecosystem networking.
- **QA**: Validate unit test coverage and integration scenarios in sandbox-testing.
- **Developer**: Fulfill the capability contract defined in AGENTS.md.

## 🚦 Lifecycle & Versioning
- **Primary Branch**: `develop`
- **Protected Branches**: `main`, `master`
- **Versioning Strategy**: Semantic Versioning (v0.0.1).
- **Version Source of Truth**: `VERSION.txt`.
"""
    create_file(target_dir / "AI-Project-DNA.md", dna_md, dry_run)

    # 6. AI-Session-State.md
    session_md = f"""---
microservice: {name}
type: session-state
status: active
tags:
  - '#service/{name}'
  - '#type/session-state'
  - '#state/active'
  - '#zone/3-fleet'
---

# AI Session State: {name}

Mission-ID: MISSION-SCAFFOLD-001
Status: Initialized / Ready
"""
    create_file(target_dir / "AI-Session-State.md", session_md, dry_run)

    # 7. TODO.md
    todo_md = f"""# TODO: {name}

- [ ] Implement core business logic controllers
- [ ] Connect inter-service dependencies via microservice-toolbox
- [ ] Implement end-to-end integration tests in sandbox-testing
"""
    create_file(target_dir / "TODO.md", todo_md, dry_run)

    # 8. README.md
    readme_md = f"""# {name}

{desc}

## Architecture & Integration
See [AGENTS.md](AGENTS.md) for technical specifications, capability ports, and AI development rules.
"""
    create_file(target_dir / "README.md", readme_md, dry_run)

    # 6. VERSION.txt
    create_file(target_dir / "VERSION.txt", "0.0.1\n", dry_run)

    # 7. Makefile (Dynamic Versioning Standard - Go, Rust, C++ compiled projects)
    if lang == "go":
        makefile = f"""VERSION ?= $(shell cat VERSION.txt)
export GOPRIVATE=github.com/Bastien-Antigravity/*
LDFLAGS := -s -w -X 'github.com/Bastien-Antigravity/microservice-toolbox/go/pkg/version.BuildVersion=$(VERSION)'

.PHONY: all build test race vet version clean run

all: build

version:
\t@echo $(VERSION)

build:
\t@echo "Building {name} (version $(VERSION))..."
\t@mkdir -p bin
\tgo build -ldflags="$(LDFLAGS)" -o bin/{name} ./cmd/{name}

test:
\t@echo "Running tests for {name} (version $(VERSION))..."
\tgo test -v ./...

race:
\t@echo "Running race detector (version $(VERSION))..."
\tgo test -race -v ./...

vet:
\t@echo "Running go vet..."
\tgo vet ./...

run:
\t./bin/{name}

clean:
\t@echo "Cleaning build artifacts..."
\t@rm -rf bin/ dist/ build/
"""
        create_file(target_dir / "Makefile", makefile, dry_run)
    elif lang == "rust":
        makefile = f"""VERSION ?= $(shell cat VERSION.txt)

.PHONY: all build test version clean run

all: build

version:
\t@echo $(VERSION)

build:
\t@echo "Building {name} (version $(VERSION))..."
\tcargo build --release

test:
\t@echo "Running tests for {name} (version $(VERSION))..."
\tcargo test

run:
\tcargo run

clean:
\t@echo "Cleaning build artifacts..."
\tcargo clean
"""
        create_file(target_dir / "Makefile", makefile, dry_run)
    elif lang == "cpp":
        is_core_cpp = _is_core_workspace(target_dir, workspace_root)
        core_rel_candidates = ""
        if is_core_cpp:
            core_rel_candidates = """list(APPEND _BASTIEN_TOOLBOX_CANDIDATES
    "${CMAKE_CURRENT_SOURCE_DIR}/../microservice-toolbox/cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/../../microservice-toolbox/cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/../../../microservice-toolbox/cpp"
)
"""
        cmake_lists = f"""cmake_minimum_required(VERSION 3.20)

file(STRINGS "${{CMAKE_CURRENT_SOURCE_DIR}}/VERSION.txt" APP_VERSION LIMIT_COUNT 1)
string(STRIP "${{APP_VERSION}}" APP_VERSION)

project({name} LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# -----------------------------------------------------------------------------
# Local-First Workspace Resolution with GitHub FetchContent Fallback
# -----------------------------------------------------------------------------
set(_BASTIEN_TOOLBOX_CANDIDATES)
if(DEFINED ENV{{BASTIEN_CORE_ROOT}} AND NOT "$ENV{{BASTIEN_CORE_ROOT}}" STREQUAL "")
    list(APPEND _BASTIEN_TOOLBOX_CANDIDATES "$ENV{{BASTIEN_CORE_ROOT}}/microservice-toolbox/cpp")
endif()
if(DEFINED ENV{{BASTIEN_WORKSPACE_ROOT}} AND NOT "$ENV{{BASTIEN_WORKSPACE_ROOT}}" STREQUAL "")
    list(APPEND _BASTIEN_TOOLBOX_CANDIDATES "$ENV{{BASTIEN_WORKSPACE_ROOT}}/microservice-toolbox/cpp")
endif()
{core_rel_candidates}set(_CANDIDATE_TOOLBOX_CPP "")
foreach(_cand IN LISTS _BASTIEN_TOOLBOX_CANDIDATES)
    if(EXISTS "${{_cand}}/CMakeLists.txt")
        get_filename_component(_CANDIDATE_TOOLBOX_CPP "${{_cand}}" ABSOLUTE)
        break()
    endif()
endforeach()

set(_WORKSPACE_ROOT "")
set(_LOCAL_DISTCONF_HINTS)
if(EXISTS "${{_CANDIDATE_TOOLBOX_CPP}}/CMakeLists.txt")
    set(FETCHCONTENT_SOURCE_DIR_MICROSERVICE_TOOLBOX "${{_CANDIDATE_TOOLBOX_CPP}}" CACHE PATH "Local workspace microservice-toolbox/cpp override" FORCE)
    get_filename_component(_TOOLBOX_REPO_DIR "${{_CANDIDATE_TOOLBOX_CPP}}" DIRECTORY)
    get_filename_component(_WORKSPACE_ROOT "${{_TOOLBOX_REPO_DIR}}" DIRECTORY)
    list(APPEND _LOCAL_DISTCONF_HINTS
        "${{_WORKSPACE_ROOT}}/distributed-config/distconf/libdistconf"
        "${{_WORKSPACE_ROOT}}/universal-logger/libunilog"
        "${{_WORKSPACE_ROOT}}/notif-server/notif/libnotif"
    )
    message(STATUS "{name}: using local workspace microservice-toolbox at ${{_CANDIDATE_TOOLBOX_CPP}}")
endif()

# Auto-discover sibling custom *-toolbox/cpp/CMakeLists.txt in local workspace(s)
get_filename_component(_PARENT_WS_DIR "${{CMAKE_CURRENT_SOURCE_DIR}}/.." ABSOLUTE)
set(_TOOLBOX_SCAN_ROOTS "${{_PARENT_WS_DIR}}")
if(_WORKSPACE_ROOT)
    list(APPEND _TOOLBOX_SCAN_ROOTS "${{_WORKSPACE_ROOT}}")
endif()
if(DEFINED ENV{{BASTIEN_WORKSPACE_ROOT}} AND NOT "$ENV{{BASTIEN_WORKSPACE_ROOT}}" STREQUAL "")
    list(APPEND _TOOLBOX_SCAN_ROOTS "$ENV{{BASTIEN_WORKSPACE_ROOT}}")
endif()
list(REMOVE_DUPLICATES _TOOLBOX_SCAN_ROOTS)

foreach(_scan_root IN LISTS _TOOLBOX_SCAN_ROOTS)
    file(GLOB _SIBLING_TOOLBOXES LIST_DIRECTORIES true "${{_scan_root}}/*-toolbox/cpp")
    foreach(_tb_cpp IN LISTS _SIBLING_TOOLBOXES)
        if(EXISTS "${{_tb_cpp}}/CMakeLists.txt")
            get_filename_component(_tb_repo "${{_tb_cpp}}" DIRECTORY)
            get_filename_component(_tb_name "${{_tb_repo}}" NAME)
            string(TOUPPER "${{_tb_name}}" _tb_upper)
            string(REPLACE "-" "_" _tb_upper "${{_tb_upper}}")
            if(NOT DEFINED FETCHCONTENT_SOURCE_DIR_${{_tb_upper}})
                set(FETCHCONTENT_SOURCE_DIR_${{_tb_upper}} "${{_tb_cpp}}" CACHE PATH "Local workspace ${{_tb_name}}/cpp override" FORCE)
            endif()
        endif()
    endforeach()
endforeach()

include(FetchContent)
FetchContent_Declare(
    microservice_toolbox
    GIT_REPOSITORY https://github.com/Bastien-Antigravity/microservice-toolbox.git
    GIT_TAG        develop
    SOURCE_SUBDIR  cpp
)
FetchContent_MakeAvailable(microservice_toolbox)

find_library(DISTCONF_LIB
    NAMES distconf
    HINTS
        "${{LIBDISTCONF_PATH}}"
        "$ENV{{LIBDISTCONF_PATH}}"
        ${{_LOCAL_DISTCONF_HINTS}}
        "$ENV{{HOME}}/.bastien/lib"
        "/usr/local/lib"
)
find_path(DISTCONF_INCLUDE_DIR
    NAMES libdistconf.h
    HINTS
        "${{LIBDISTCONF_PATH}}"
        "$ENV{{LIBDISTCONF_PATH}}"
        ${{_LOCAL_DISTCONF_HINTS}}
        "$ENV{{HOME}}/.bastien/include"
        "$ENV{{HOME}}/.bastien/lib"
        "/usr/local/include"
)
if(NOT DISTCONF_LIB)
    message(FATAL_ERROR "libdistconf not found. Set -DLIBDISTCONF_PATH=... or install to ~/.bastien/lib or /usr/local/lib")
endif()

get_filename_component(DISTCONF_LIB_DIR "${{DISTCONF_LIB}}" DIRECTORY)

add_executable({name} src/main.cpp)
target_include_directories({name} PRIVATE src)
if(DISTCONF_INCLUDE_DIR)
    target_include_directories({name} PRIVATE "${{DISTCONF_INCLUDE_DIR}}")
endif()
target_compile_definitions({name} PRIVATE APP_VERSION="${{APP_VERSION}}")
target_link_libraries({name} PRIVATE microservice_toolbox::toolbox "${{DISTCONF_LIB}}")
set_target_properties({name} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${{CMAKE_CURRENT_SOURCE_DIR}}/bin"
    BUILD_RPATH "${{DISTCONF_LIB_DIR}}"
    INSTALL_RPATH "${{DISTCONF_LIB_DIR}}"
)

enable_testing()
add_executable(test_basic tests/test_basic.cpp)
target_include_directories(test_basic PRIVATE src)
if(DISTCONF_INCLUDE_DIR)
    target_include_directories(test_basic PRIVATE "${{DISTCONF_INCLUDE_DIR}}")
endif()
target_compile_definitions(test_basic PRIVATE APP_VERSION="${{APP_VERSION}}")
target_link_libraries(test_basic PRIVATE microservice_toolbox::toolbox "${{DISTCONF_LIB}}")
set_target_properties(test_basic PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${{CMAKE_CURRENT_SOURCE_DIR}}/bin"
    BUILD_RPATH "${{DISTCONF_LIB_DIR}}"
    INSTALL_RPATH "${{DISTCONF_LIB_DIR}}"
)
add_test(NAME test_basic COMMAND test_basic)
"""
        create_file(target_dir / "CMakeLists.txt", cmake_lists, dry_run)

        if _is_core_workspace(target_dir, workspace_root):
            try:
                cpp_ws_rel = osPathRelpath(str(workspace_root.resolve()), str(target_dir.resolve()))
            except ValueError:
                cpp_ws_rel = ".."
            makefile = f"""VERSION ?= $(shell cat VERSION.txt)
CXX ?= g++
DISTCONF_DIR ?= {cpp_ws_rel}/distributed-config/distconf/libdistconf
TOOLBOX_CPP_INC ?= {cpp_ws_rel}/microservice-toolbox/cpp/include
CXXFLAGS ?= -std=c++17 -Wall -Wextra -Isrc -I$(TOOLBOX_CPP_INC) -I$(DISTCONF_DIR) -DAPP_VERSION=\\"$(VERSION)\\"
LDFLAGS ?= -L$(DISTCONF_DIR) -ldistconf -Wl,-rpath,$(DISTCONF_DIR)

.PHONY: all build test version clean run

all: build

version:
\t@echo $(VERSION)

build:
\t@echo "Building {name} (version $(VERSION))..."
\t@mkdir -p bin
\t$(CXX) $(CXXFLAGS) src/main.cpp -o bin/{name} $(LDFLAGS)

test:
\t@echo "Running C++ tests for {name} (version $(VERSION))..."
\t@mkdir -p bin
\t$(CXX) $(CXXFLAGS) tests/test_basic.cpp -o bin/test_basic $(LDFLAGS)
\tDYLD_LIBRARY_PATH="$(DISTCONF_DIR):$$DYLD_LIBRARY_PATH" LD_LIBRARY_PATH="$(DISTCONF_DIR):$$LD_LIBRARY_PATH" ./bin/test_basic

run:
\tDYLD_LIBRARY_PATH="$(DISTCONF_DIR):$$DYLD_LIBRARY_PATH" ./bin/{name}

clean:
\t@echo "Cleaning build artifacts..."
\t@rm -rf bin/ build/
"""
        else:
            makefile = f"""VERSION ?= $(shell cat VERSION.txt)
CXX ?= g++
CXXFLAGS ?= -std=c++17 -Wall -Wextra
BUILD_DIR ?= build
LIBDISTCONF_PATH ?=

.PHONY: all configure build test version clean run

all: build

version:
\t@echo $(VERSION)

configure:
\tcmake -S . -B $(BUILD_DIR) -DCMAKE_CXX_COMPILER="$(CXX)" -DCMAKE_CXX_FLAGS="$(CXXFLAGS)" -DLIBDISTCONF_PATH="$(LIBDISTCONF_PATH)"

build: configure
\t@echo "Building {name} (version $(VERSION))..."
\tcmake --build $(BUILD_DIR) --target {name}

test: configure
\t@echo "Running C++ tests for {name} (version $(VERSION))..."
\tcmake --build $(BUILD_DIR) --target test_basic
\tctest --test-dir $(BUILD_DIR) --output-on-failure

run:
\t./bin/{name}

clean:
\t@echo "Cleaning build artifacts..."
\t@rm -rf bin/ $(BUILD_DIR)/
"""
        create_file(target_dir / "Makefile", makefile, dry_run)

    elif lang == "python":
        makefile = f"""VERSION := $(strip $(shell cat VERSION.txt))
$(if $(VERSION),,$(error VERSION.txt is missing or empty))

VENV_DIR := .venv
REQ_FILE ?= requirements.txt
ifeq ($(OS),Windows_NT)
\tVENV_PYTHON := $(VENV_DIR)/Scripts/python.exe
\tSYS_PYTHON ?= python
else
\tVENV_PYTHON := $(VENV_DIR)/bin/python
\tSYS_PYTHON ?= python3
endif

.PHONY: all version setup build-lib check-venv test run verify clean

all: verify

version:
\t@echo $(VERSION)

check-venv:
\t@if [ ! -f "$(VENV_PYTHON)" ]; then \\
\t\techo "ERROR: Local virtual environment (.venv) not found in $(CURDIR). Run 'make setup' first." >&2; \\
\t\texit 1; \\
\tfi
\t@"$(VENV_PYTHON)" -c "import pathlib, sys; expected = pathlib.Path('$(VENV_DIR)').resolve(); active = pathlib.Path(sys.prefix).resolve(); assert active == expected, f'Expected venv {{expected}}, active {{active}}'" || {{ \\
\t\techo "ERROR: Interpreter '$(VENV_PYTHON)' is not bound to $(CURDIR)/$(VENV_DIR). Run 'make setup' to recreate it." >&2; \\
\t\texit 1; \\
\t}}

setup: build-lib
\t@echo "Setting up local virtual environment for {name} (version $(VERSION))..."
\t@if [ ! -f "$(VENV_PYTHON)" ]; then \\
\t\t$(SYS_PYTHON) -m venv "$(VENV_DIR)"; \\
\tfi
\t"$(VENV_PYTHON)" -m pip install --upgrade pip setuptools wheel
\t"$(VENV_PYTHON)" -m pip install -r "$(REQ_FILE)"

build-lib:
\t@echo "Ensuring shared ecosystem CGO libraries in $(HOME)/.bastien/lib..."
\t@mkdir -p "$(HOME)/.bastien/lib"
\t@OS=$$(uname -s); \\
\tcase "$$OS" in \\
\t\tDarwin) EXT="dylib" ;; \\
\t\tMINGW*|MSYS*|CYGWIN*|Windows_NT) EXT="dll" ;; \\
\t\t*) EXT="so" ;; \\
\tesac; \\
\tif [ -f "fleet-ffi.lock" ]; then \\
\t\tset -a; . ./fleet-ffi.lock; set +a; \\
\tfi; \\
\tensure_lib() {{ \\
\t\trepo="$$1"; lib="$$2"; pkg="$$3"; sibdir="$$4"; sha="$$5"; \\
\t\tdest="$(HOME)/.bastien/lib/$${{lib}}.$${{EXT}}"; \\
\t\tif [ -f "$$dest" ]; then \\
\t\t\techo "  [OK] $$dest already present"; \\
\t\t\treturn 0; \\
\t\tfi; \\
\t\tfor prefix in ".." "../.."; do \\
\t\t\tif [ -d "$${{prefix}}/$$repo" ]; then \\
\t\t\t\tif [ ! -f "$${{prefix}}/$$sibdir/$${{lib}}.$${{EXT}}" ] && [ -f "$${{prefix}}/$$repo/Makefile" ]; then \\
\t\t\t\t\t$(MAKE) -C "$${{prefix}}/$$repo" build-lib; \\
\t\t\t\tfi; \\
\t\t\t\tif [ -f "$${{prefix}}/$$sibdir/$${{lib}}.$${{EXT}}" ]; then \\
\t\t\t\t\tcp -f "$${{prefix}}/$$sibdir/$${{lib}}.$${{EXT}}" "$$dest"; \\
\t\t\t\t\t[ -f "$${{prefix}}/$$sibdir/$${{lib}}.h" ] && cp -f "$${{prefix}}/$$sibdir/$${{lib}}.h" "$(HOME)/.bastien/lib/$${{lib}}.h" || true; \\
\t\t\t\t\techo "  [OK] Staged $$dest from sibling $${{prefix}}/$$repo"; \\
\t\t\t\t\treturn 0; \\
\t\t\t\tfi; \\
\t\t\tfi; \\
\t\tdone; \\
\t\tif [ -z "$$sha" ]; then \\
\t\t\techo "ERROR: missing pinned SHA for $$repo in fleet-ffi.lock" >&2; \\
\t\t\texit 1; \\
\t\tfi; \\
\t\ttmp_dir=$$(mktemp -d); \\
\t\ttrap 'rm -rf "$$tmp_dir"' EXIT; \\
\t\techo "  [CI] Building $$lib from Bastien-Antigravity/$$repo@$$sha..."; \\
\t\tgit init "$$tmp_dir/$$repo"; \\
\t\tgit -C "$$tmp_dir/$$repo" fetch --depth 1 "https://github.com/Bastien-Antigravity/$${{repo}}.git" "$$sha"; \\
\t\tgit -C "$$tmp_dir/$$repo" checkout FETCH_HEAD; \\
\t\t(cd "$$tmp_dir/$$repo" && GOWORK=off CGO_ENABLED=1 CGO_CFLAGS="-D_GNU_SOURCE -std=gnu11" go build -buildmode=c-shared -o "$$dest" "$$pkg"); \\
\t\tif [ "$$OS" = "Darwin" ]; then \\
\t\t\tinstall_name_tool -id "@rpath/$${{lib}}.dylib" "$$dest" 2>/dev/null || true; \\
\t\tfi; \\
\t\trm -rf "$$tmp_dir"; \\
\t\ttrap - EXIT; \\
\t}}; \\
\tensure_lib "universal-logger" "libunilog" "./src/cgo_bridge" "universal-logger/libunilog" "$$UNIVERSAL_LOGGER_SHA"; \\
\tensure_lib "distributed-config" "libdistconf" "./cmd/libdistconf" "distributed-config/distconf/libdistconf" "$$DISTRIBUTED_CONFIG_SHA"

test: check-venv
\t@echo "Running tests for {name} (version $(VERSION))..."
\t"$(VENV_PYTHON)" -m pytest tests/

run: check-venv
\t"$(VENV_PYTHON)" main.py

verify: check-venv
\t@echo "Verifying {name} (lint, compliance, unit tests)..."
\t@if "$(VENV_PYTHON)" -c "import ruff" 2>/dev/null; then \\
\t\t"$(VENV_PYTHON)" -m ruff check --select F811,F821 .; \\
\telse \\
\t\tRUFF_BIN=$$$$("$(VENV_PYTHON)" -c "import pathlib, shutil, sys; b = pathlib.Path(sys.base_prefix) / ('Scripts/ruff.exe' if sys.platform == 'win32' else 'bin/ruff'); sys.stdout.write(str(b) if b.is_file() else (shutil.which('ruff') or ''))"); \\
\t\tif [ -z "$$RUFF_BIN" ]; then \\
\t\t\techo "ERROR: ruff is not installed in $(VENV_DIR). Run 'make setup' first." >&2; \\
\t\t\texit 1; \\
\t\tfi; \\
\t\t"$$RUFF_BIN" check --select F811,F821 .; \\
\tfi
\t@for cand in "../obsidian-brain/08-Squad-Agent" "../../obsidian-brain/08-Squad-Agent" "../08-Squad-Agent"; do \\
\t\tif [ -f "$$cand/src/auditing/validate_compliance.py" ]; then \\
\t\t\tif [ -f "$$cand/.venv/Scripts/python.exe" ]; then SQ_PY="$$cand/.venv/Scripts/python.exe"; \\
\t\t\telif [ -f "$$cand/.venv/bin/python" ]; then SQ_PY="$$cand/.venv/bin/python"; \\
\t\t\telse echo "ERROR: Missing Squad Agent .venv at $$cand/.venv. Run 'make -C $$cand setup' first." >&2; exit 1; fi; \\
\t\t\tPYTHONPATH="$$cand" "$$SQ_PY" "$$cand/src/auditing/validate_compliance.py" --strict-imports --strict-lean .; \\
\t\t\tbreak; \\
\t\tfi; \\
\tdone
\t$(MAKE) test

clean:
\t@echo "Cleaning cache and bytecode..."
\t@rm -rf __pycache__ src/**/__pycache__ tests/__pycache__ .pytest_cache .ruff_cache dist/ build/ *.egg-info
"""
        create_file(target_dir / "Makefile", makefile, dry_run)

    # 7. quick-overview/ human onboarding
    qo_dir = target_dir / "quick-overview"
    create_file(qo_dir / "Architecture-Overview.md", f"# Architecture Overview: {name}\n\nHigh-level component overview for human readers.\n", dry_run)
    create_file(qo_dir / "Features-Behavior.md", f"# Features & Behavior: {name}\n\nKey features and behavioral specifications for human readers.\n", dry_run)
    create_file(qo_dir / "Testing-Playbook.md", f"# Testing Playbook: {name}\n\nTesting procedures for human developers.\n", dry_run)
    create_file(qo_dir / "General-Misc.md", f"# General & Miscellaneous: {name}\n\nOperational guidelines and tips.\n", dry_run)
    create_file(qo_dir / ".geminiignore", "*\n", dry_run)
    create_file(qo_dir / ".mcpignore", "*\n", dry_run)
    create_file(qo_dir / ".aiignore", "*\n", dry_run)

    # 8. standalone.yaml symlink
    create_symlink(target_dir / "standalone.yaml", standalone_link_target, dry_run)

    # 9. .github CI/CD Workflows and Dependabot (from 05-Fleet-Operation/04-Templates)
    templates_dir = workspace_root / "obsidian-brain" / "05-Fleet-Operation" / "04-Templates"

    ci_template_path = templates_dir / "Microservice" / "ci.yml"
    try:
        ci_content = ci_template_path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        ci_content = """# [FLEET-ARCHITECT] Continuous Integration
# Sync-ID: 2026-11-23-GLOBAL-001
name: Fleet CI
on:
  push:
    branches: [ develop ]
  pull_request:
    branches: [ develop ]

jobs:
  fleet-ci:
    uses: Bastien-Antigravity/fleet-operation-brain/.github/workflows/master-ci.yml@develop
    secrets: inherit
"""
    create_file(target_dir / ".github" / "workflows" / "ci.yml", ci_content, dry_run)

    docker_pub_template_path = templates_dir / "Microservice" / "docker-publish.yml"
    try:
        docker_pub_content = docker_pub_template_path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        docker_pub_content = """# [FLEET-ARCHITECT] Centralized GHCR Container Image Build & Publish
# Sync-ID: 2026-11-23-GHCR-001
name: Publish Docker Image

on:
  workflow_run:
    workflows: ["Fleet CI"]
    types: [completed]
    branches: [develop]
  workflow_dispatch:

jobs:
  docker-publish:
    if: ${{ github.event_name == 'workflow_dispatch' || github.event.workflow_run.conclusion == 'success' }}
    uses: Bastien-Antigravity/fleet-operation-brain/.github/workflows/master-docker-publish.yml@develop
    secrets: inherit
"""
    create_file(target_dir / ".github" / "workflows" / "docker-publish.yml", docker_pub_content, dry_run)

    dep_template_path = templates_dir / "Microservice" / "dependabot.yml"
    try:
        dep_content = dep_template_path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        dep_content = """# [FLEET-ARCHITECT] Standardized Dependabot
# Sync-ID: 2026-12-24-GLOBAL-002
version: 2
updates:
  - package-ecosystem: "github-actions"
    directory: "/"
    schedule:
      interval: "monthly"
"""
    create_file(target_dir / ".github" / "dependabot.yml", dep_content, dry_run)

    # 10. .gitignore
    gitignore_template = templates_dir / "gitignore-global"
    try:
        gi_content = gitignore_template.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        gi_content = """# System Files
.DS_Store
*.log
__pycache__/
*.py[cod]
.venv/
.pytest_cache/
.ruff_cache/
*.egg-info/
target/
bin/
dist/
build/
"""
    create_file(target_dir / ".gitignore", gi_content, dry_run)
# -----------------------------------------------------------------------------------------------

def generate_bdd_spec(brain_dir: pathPath, name: str, desc: str, dry_run: bool) -> None:
    """Generates the initial BDD behavior specification note in 02-Business-BDD and service spec in 06-Microservices."""
    generate_bdd_spec_impl(
        brain_dir=brain_dir,
        name=name,
        desc=desc,
        dry_run=dry_run,
        create_file_fn=create_file,
    )
