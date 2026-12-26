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
from json import dumps as jsonDumps
from os import environ as osEnviron, symlink as osSymlink
from pathlib import Path as pathlibPath
from shutil import rmtree as shutilRmtree
from sys import path as sysPath
from tempfile import mkdtemp as tempfileMkdtemp


# -----------------------------------------------------------------------------------------------

_CI_STANDALONE_YAML = """common:
  name: squad-agent-ci
  env: test
capabilities:
  config_server:
    ip: ${CF_IP:127.0.0.1}
    port: "${CF_PORT:3306}"
    grpc_port: "${CF_GRPC_PORT:3307}"
    rest_port: "${CF_REST_PORT:3308}"
  log_server:
    ip: ${LS_IP:127.0.0.1}
    port: "${LS_PORT:9020}"
    grpc_port: "${LS_GRPC_PORT:9021}"
  nats:
    ip: ${NATS_IP:127.0.0.1}
    port: "${NATS_PORT:4222}"
  timescale_db:
    ip: ${TS_IP:127.0.0.1}
    port: "${TS_PORT:5432}"
    dbname: "${TS_DBNAME:obsidiandb}"
    test_db_name: "${TEST_DBNAME:testdb}"
    user: "${TS_USER:dbuser}"
    password: "${TS_PASSWORD:dbuser}"
  web_interface:
    ip: ${WB_IP:127.0.0.1}
    port: "${WB_PORT:5000}"
    grpc_port: "${WB_GRPC_PORT:8001}"
  notif_server:
    ip: ${NT_IP:127.0.0.1}
    port: "${NT_PORT:1026}"
    grpc_port: "${NT_GRPC_PORT:1027}"
    rest_port: "${NT_REST_PORT:1029}"
  tele_remote:
    ip: ${TR_IP:127.0.0.1}
    port: "${TR_PORT:1863}"
  watchdog_agent:
    ip: ${WD_IP:127.0.0.1}
    port: "${WD_PORT:9090}"
    rest_port: "${WD_REST_PORT:9095}"
  rag_engine:
    ip: ${RG_IP:127.0.0.1}
    port: "${RG_PORT:8090}"
    grpc_port: "${RG_GRPC_PORT:8091}"
    rest_port: "${RG_REST_PORT:8093}"
    dashboard:
      ip: ${DASHBOARD_IP:127.0.0.1}
      port: "${DASHBOARD_PORT:8082}"
  squad_agent:
    ip: ${SA_IP:127.0.0.1}
    port: "${SA_PORT:8085}"
    grpc_port: "${SA_GRPC_PORT:8087}"
    target_brain_id: ${TARGET_BRAIN_ID:obsidian-brain}
    gemini_model: ${GEMINI_MODEL:gemini-3.8-flash}
    autorepair:
      enabled: "${AUTO_REPAIR_ENABLED:-false}"
"""


# -----------------------------------------------------------------------------------------------

def _ensure_zone1_ci_environment() -> None:
    """Provides self-contained fixtures when running inside isolated single-repo CI checkouts."""
    squad_root = pathlibPath(__file__).resolve().parent.parent
    for candidate in (str(squad_root / "src"), str(squad_root)):
        if candidate not in sysPath:
            sysPath.insert(0, candidate)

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
        (core_root / "AGENTS.md").write_text(
            "# AGENTS.md\n\n## Non-Negotiable Engineering Invariants\n"
            "1. Validate on the Cold Path, Fail Fast — Keep the Hot Path Pure.\n",
            encoding="utf-8",
        )

        vault_dir = core_root / "obsidian-brain"
        (vault_dir / "00-AI-Orchestration" / "Config").mkdir(parents=True, exist_ok=True)
        (vault_dir / "00-AI-Orchestration" / "Config" / "MODE-MANUAL.md").write_text(
            "# Manual Mode\n",
            encoding="utf-8",
        )

        inv_path = vault_dir / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
        inv_path.parent.mkdir(parents=True, exist_ok=True)
        inv_path.write_text(
            jsonDumps({
                "repositories": [
                    {"name": "safe-socket", "path": "./safe-socket", "remote": "https://github.com/Bastien-Antigravity/safe-socket.git"},
                    {"name": "web-interface", "path": "./web-interface", "remote": "https://github.com/Bastien-Antigravity/web-interface.git"},
                    {"name": "obsidian-brain", "path": "./obsidian-brain", "remote": "https://github.com/Bastien-Antigravity/obsidian-brain.git"},
                    {"name": "08-Squad-Agent", "path": "./obsidian-brain/08-Squad-Agent", "remote": "https://github.com/Bastien-Antigravity/squad-agent-brain.git"},
                    {"name": "09-RAG-Engine", "path": "./obsidian-brain/09-RAG-Engine", "remote": "https://github.com/Bastien-Antigravity/obsidian-rag-mcp.git"},
                    {"name": "sandbox-testing", "path": "./sandbox-testing", "remote": "https://github.com/Bastien-Antigravity/sandbox-testing.git"},
                ]
            }, indent=2),
            encoding="utf-8",
        )

        prompts_root = vault_dir / "07-Core-KMS" / "Role-Prompts"
        role_stubs = {
            "01-Architect/Prompt-Architect.md": "# Architect Persona\nDesign scalable microservice architecture.\n",
            "02-Orchestrator/Prompt-Orchestrator.md": "# Orchestrator Persona\nCoordinate squad missions.\n",
            "03-Developer/Prompt-Developer.md": "# Developer Persona\nImplement clean code.\n",
            "03-Developer/Squad/Go-Systems-Specialist.md": "# Go Systems Specialist\nIdiomatic Go engineering.\n",
            "03-Developer/Squad/Python-Integration-Specialist.md": "# Python Integration Specialist\nGranular Python engineering.\n",
            "03-Developer/Squad/Rust-Safety-Specialist.md": "# Rust Safety Specialist\nMemory-safe Rust engineering.\n",
            "03-Developer/Squad/CPP-Low-Latency-Specialist.md": "# C++ Low-Latency Specialist\nModern C++17 engineering.\n",
            "03-Developer/Squad/Timescale-Data-Specialist.md": "# TimescaleDB Data Specialist\nSQL and TimescaleDB engineering.\n",
            "03-Developer/Squad/Web-UI-Specialist.md": "# Web-UI Specialist\nOpenMFE web components.\n",
            "03-Developer/Squad/Excel-VBA-Specialist.md": "# Excel-VBA Specialist\nExcel-VBA integration.\n",
            "04-QA/Prompt-QA.md": "# QA Persona\nVerify correctness and test coverage.\n",
            "07-Sentinel/Prompt-Sentinel.md": "# Sentinel Persona\nEnforce security and compliance.\n",
        }
        for rel_prompt, prompt_body in role_stubs.items():
            dest_prompt = prompts_root / rel_prompt
            dest_prompt.parent.mkdir(parents=True, exist_ok=True)
            dest_prompt.write_text(prompt_body, encoding="utf-8")

        osSymlink(str(squad_root), str(vault_dir / "08-Squad-Agent"))
        osSymlink("../docker-deployment/modes/local/config/native.yaml", str(vault_dir / "standalone.yaml"))

        osEnviron.setdefault("OBSIDIAN_VAULT_PATH", str(vault_dir))
        osEnviron.setdefault("WORKSPACE_ROOT", str(core_root))
        osEnviron.setdefault("BASTIEN_CORE_ROOT", str(core_root))


# -----------------------------------------------------------------------------------------------

_ensure_zone1_ci_environment()
