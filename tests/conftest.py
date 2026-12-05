#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Pytest session fixture and Zone-1 standalone CI environment initializer for 08-Squad-Agent.
Provisions self-contained CONFIG_PATH, LOG_DIR, and BASTIEN_CORE_ROOT fixtures whenever
single-repo GitHub Actions checkouts lack sibling directories or native.yaml symlink targets.

DATA FLOW:
1. Detects missing/dangling standalone.yaml or missing sibling docker-deployment.
2. Materializes ephemeral YAML/core-root fixtures in a temp directory cleaned up at exit.
3. Exports CONFIG_PATH, LOG_DIR, APP_LOGGER_PROFILE, and BASTIEN_CORE_ROOT before test imports.

KEY PARAMETERS:
- None (Pytest conftest).
"""

from atexit import register as atexitRegister
from os import environ as osEnviron
from pathlib import Path as pathlibPath
from shutil import rmtree as shutilRmtree
from tempfile import mkdtemp as tempfileMkdtemp


# -----------------------------------------------------------------------------------------------

_CI_STANDALONE_YAML = """common:
  name: squad-agent-ci
  env: test
capabilities:
  config_server:
    ip: 127.0.0.1
    port: "${CF_PORT:3306}"
    grpc_port: "${CF_GRPC_PORT:3307}"
    rest_port: "${CF_REST_PORT:3308}"
  log_server:
    ip: 127.0.0.1
    port: "${LS_PORT:9020}"
    grpc_port: "${LS_GRPC_PORT:9021}"
  nats:
    ip: 127.0.0.1
    port: "${NATS_PORT:4222}"
  timescale_db:
    ip: 127.0.0.1
    port: "${TS_PORT:5432}"
    dbname: "${TS_DBNAME:obsidiandb}"
    user: "${TS_USER:dbuser}"
    password: "${TS_PASSWORD:dbuser}"
  web_interface:
    ip: 127.0.0.1
    port: "${WB_PORT:5000}"
    grpc_port: "${WB_GRPC_PORT:8001}"
  notif_server:
    ip: 127.0.0.1
    port: "${NT_PORT:1026}"
    grpc_port: "${NT_GRPC_PORT:1027}"
    rest_port: "${NT_REST_PORT:1029}"
  tele_remote:
    ip: 127.0.0.1
    port: "${TR_PORT:1863}"
  watchdog_agent:
    ip: 127.0.0.1
    port: "${WD_PORT:9090}"
    rest_port: "${WD_REST_PORT:9095}"
  rag_engine:
    ip: 127.0.0.1
    port: "${RG_PORT:8090}"
    grpc_port: "${RG_GRPC_PORT:8091}"
    rest_port: "${RG_REST_PORT:8093}"
    dashboard:
      ip: 127.0.0.1
      port: "${DASHBOARD_PORT:8082}"
  squad_agent:
    ip: 127.0.0.1
    port: "${SA_PORT:8085}"
    grpc_port: "${SA_GRPC_PORT:8087}"
    target_brain_id: "${TARGET_BRAIN_ID:obsidian-brain}"
    autorepair:
      enabled: "${AUTO_REPAIR_ENABLED:-false}"
"""


# -----------------------------------------------------------------------------------------------

def _ensure_zone1_ci_environment() -> None:
    """Provides self-contained fixtures when running inside isolated single-repo CI checkouts."""
    squad_root = pathlibPath(__file__).resolve().parent.parent
    vault_root = squad_root.parent
    workspace_root = vault_root.parent

    standalone_file = squad_root / "standalone.yaml"
    native_yaml = workspace_root / "docker-deployment" / "modes" / "local" / "config" / "native.yaml"

    if standalone_file.exists() and native_yaml.is_file():
        return

    tmp_dir = pathlibPath(tempfileMkdtemp(prefix="squad_zone1_ci_"))
    atexitRegister(shutilRmtree, str(tmp_dir), True)

    log_dir = tmp_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    osEnviron.setdefault("LOG_DIR", str(log_dir))
    osEnviron.setdefault("APP_LOGGER_PROFILE", "minimal")

    if not standalone_file.exists():
        cfg_file = tmp_dir / "standalone.yaml"
        cfg_file.write_text(_CI_STANDALONE_YAML, encoding="utf-8")
        osEnviron.setdefault("CONFIG_PATH", str(cfg_file))

    if not native_yaml.is_file():
        core_root = tmp_dir / "core_root"
        local_cfg = core_root / "docker-deployment" / "modes" / "local" / "config" / "native.yaml"
        docker_cfg = core_root / "docker-deployment" / "modes" / "docker" / "config" / "host-bridge.yaml"
        local_cfg.parent.mkdir(parents=True, exist_ok=True)
        docker_cfg.parent.mkdir(parents=True, exist_ok=True)
        (core_root / "microservice-toolbox" / "python").mkdir(parents=True, exist_ok=True)
        local_cfg.write_text(_CI_STANDALONE_YAML, encoding="utf-8")
        docker_cfg.write_text(_CI_STANDALONE_YAML.replace("127.0.0.1", "127.0.0.2"), encoding="utf-8")
        osEnviron.setdefault("BASTIEN_CORE_ROOT", str(core_root))


# -----------------------------------------------------------------------------------------------

_ensure_zone1_ci_environment()
