#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Filesystem writers, standalone.yaml profile generation, isolated repo-control JSON
seeding, and workspace Cargo/Go resolution config generation for scaffold_new_brain.py.

DATA FLOW:
1. Writes files and symlinks while honoring dry-run previews.
2. Generates self-contained standalone.yaml profiles for sandbox brains and domain workspaces.
3. Seeds inventory.json, service-registry.json, .cargo/config.toml, and go.work files.

KEY PARAMETERS:
- vault_root: Path to the parent obsidian-brain vault root.
- target_name: Name / brain_id of the newly scaffolded brain or domain workspace.
- dry_run: When True, logs intended creations without mutating disk.
"""

from json import dumps as jsonDumps
from os import symlink as osSymlink
from os.path import relpath as osPathRelpath
from pathlib import Path as pathPath
from re import sub as reSub
from typing import Any as typeAny, Dict as typeDict, List as typeList, Set as typeSet
from yaml import safe_dump as yamlSafeDump

from src import bootstrap
from src.lifecycle.brain_templates.port_allocator import resolve_active_fleet_host

# -----------------------------------------------------------------------------------------------


def create_file(path: pathPath, content: str, dry_run: bool = False) -> None:
    """Creates a file with parent directory creation, respecting dry-run mode."""
    if dry_run:
        bootstrap.logger.info(f"   [DRY-RUN] Would create: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    bootstrap.logger.info(f"   ✅ Created: {path.name}")


# -----------------------------------------------------------------------------------------------


def create_symlink(target_path: pathPath, link_target: str, dry_run: bool = False) -> None:
    """Creates a symbolic link, respecting dry-run mode."""
    if dry_run:
        bootstrap.logger.info(f"   [DRY-RUN] Would symlink: {target_path} -> {link_target}")
        return
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.is_symlink() or target_path.exists():
        target_path.unlink()
    osSymlink(link_target, target_path)
    bootstrap.logger.info(f"   🔗 Symlinked: {target_path.name} -> {link_target}")


# -----------------------------------------------------------------------------------------------


def _build_full_capabilities_yaml(
    target_name: str,
    sa_port: int,
    sa_grpc_port: int,
    active_host: str,
    *,
    sandbox: bool = False,
) -> str:
    """
    Constructs a complete, self-contained standalone.yaml from active AppConfig capabilities
    when neither vault standalone.yaml nor docker-deployment native.yaml is readable on disk.
    """
    caps_src: typeDict[str, typeAny] = {}
    cfg_data = getattr(bootstrap.config, "data", {})
    if isinstance(cfg_data, dict):
        raw_caps = cfg_data.get("capabilities", {})
        if isinstance(raw_caps, dict):
            for cap_k, cap_v in raw_caps.items():
                if isinstance(cap_v, dict):
                    caps_src[cap_k] = dict(cap_v)

    mandatory_caps = (
        "config_server",
        "log_server",
        "nats",
        "timescale_db",
        "web_interface",
        "notif_server",
        "tele_remote",
        "watchdog_agent",
        "rag_engine",
        "squad_agent",
    )
    capability_port_map: typeDict[str, typeDict[str, typeAny]] = {
        "config_server": {
            "ip": f"${{CF_IP:{active_host}}}",
            "port": 3306,
            "grpc_ip": f"${{CF_GRPC_IP:{active_host}}}",
            "grpc_port": 3307,
            "rest_port": 3308,
        },
        "log_server": {
            "ip": f"${{LS_IP:{active_host}}}",
            "port": 9020,
            "grpc_ip": f"${{LS_GRPC_IP:{active_host}}}",
            "grpc_port": 9021,
        },
        "nats": {"ip": f"${{NATS_IP:{active_host}}}", "port": 4222, "http_port": 8222},
        "timescale_db": {
            "ip": f"${{TS_IP:{active_host}}}",
            "port": 5432,
            "db_name": "${TEST_DBNAME:testdb}" if sandbox else "${TS_DBNAME:obsidiandb}",
            "test_db_name": "${TEST_DBNAME:testdb}",
            "user": "${TS_USER:dbuser}",
            "password": "${TS_PASSWORD:dbuser}",
            "ssl_cert": "false",
        },
        "web_interface": {
            "ip": f"${{WB_IP:{active_host}}}",
            "port": 5000,
            "grpc_ip": f"${{WB_GRPC_IP:{active_host}}}",
            "grpc_port": 8001,
        },
        "notif_server": {
            "ip": f"${{NT_IP:{active_host}}}",
            "port": 1026,
            "grpc_ip": f"${{NT_GRPC_IP:{active_host}}}",
            "grpc_port": 1027,
            "rest_port": 1029,
        },
        "tele_remote": {"ip": f"${{TR_IP:{active_host}}}", "port": 1863},
        "watchdog_agent": {
            "ip": f"${{WD_IP:{active_host}}}",
            "port": 9090,
            "rest_port": 9095,
            "db_name": "${TEST_DBNAME:testdb}" if sandbox else "${RAG_DBNAME:obsidiandb}",
            "brain_id": f"${{TARGET_BRAIN_ID:{target_name}}}",
        },
        "rag_engine": {
            "ip": f"${{RG_IP:{active_host}}}",
            "port": 8090,
            "grpc_ip": f"${{RG_GRPC_IP:{active_host}}}",
            "grpc_port": 8091,
            "rest_port": 8093,
            "db_name": "${TEST_DBNAME:testdb}" if sandbox else "${RAG_DBNAME:obsidiandb}",
            "dashboard": {"ip": f"${{DASHBOARD_IP:{active_host}}}", "port": 8082},
        },
        "squad_agent": {
            "target_brain_id": f"${{TARGET_BRAIN_ID:{target_name}}}",
            "ip": f"${{SA_IP:{active_host}}}",
            "port": f"${{SA_PORT:{sa_port}}}",
            "grpc_port": f"${{SA_GRPC_PORT:{sa_grpc_port}}}",
            "gemini_model": "${GEMINI_MODEL:gemini-3.8-flash}",
        },
    }
    for cap_name in mandatory_caps:
        merged = dict(capability_port_map[cap_name])
        existing = caps_src.get(cap_name)
        if isinstance(existing, dict):
            merged.update(existing)
        caps_src[cap_name] = merged

    caps_src["squad_agent"]["target_brain_id"] = f"${{TARGET_BRAIN_ID:{target_name}}}"
    caps_src["squad_agent"]["port"] = f"${{SA_PORT:{sa_port}}}"
    caps_src["squad_agent"]["grpc_port"] = f"${{SA_GRPC_PORT:{sa_grpc_port}}}"
    caps_src["squad_agent"]["autorepair"] = {
        "enabled": "${AUTO_REPAIR_ENABLED:-false}",
        "watchdog_rest_url": "${WATCHDOG_REST_URL:-http://log-shipper:9095}",
    }
    if "watchdog_agent" in caps_src:
        caps_src["watchdog_agent"]["brain_id"] = f"${{TARGET_BRAIN_ID:{target_name}}}"
    caps_src["timescale_db"].setdefault("test_db_name", "${TEST_DBNAME:testdb}")
    if sandbox:
        caps_src["timescale_db"]["db_name"] = "${TEST_DBNAME:testdb}"
        caps_src["rag_engine"]["db_name"] = "${TEST_DBNAME:testdb}"
        caps_src["watchdog_agent"]["db_name"] = "${TEST_DBNAME:testdb}"

    payload = {
        "common": {
            "name": "common",
            "public_ip": f"${{PUBLIC_IP:{active_host}}}",
        },
        "local": {
            "log_level": "${LOG_LEVEL:INFO}",
        },
        "capabilities": caps_src,
    }
    return yamlSafeDump(payload, sort_keys=False, default_flow_style=False)


# -----------------------------------------------------------------------------------------------


def generate_sandbox_standalone_yaml(
    vault_root: pathPath,
    target_name: str,
    sa_port: int,
    sa_grpc_port: int,
    fleet_mode: str = "auto",
    inventory_rel: str = "05-Fleet-Operation/00-Repo-Control/inventory.json",
    sandbox: bool = False,
) -> str:
    """
    Generates an isolated, self-contained standalone.yaml for a sandbox satellite brain
    or external domain workspace. Prevents any write or symlink coupling to live native.yaml.
    """
    if fleet_mode == "docker":
        active_host = "127.0.0.2"
    elif fleet_mode == "local":
        active_host = "127.0.0.1"
    else:
        active_host = resolve_active_fleet_host(bootstrap.config)

    raw_text = ""
    if active_host == "127.0.0.2":
        candidates = [
            vault_root.parent / "docker-deployment" / "modes" / "docker" / "config" / "host-bridge.yaml",
            vault_root / "standalone.yaml",
            vault_root.parent / "docker-deployment" / "modes" / "local" / "config" / "native.yaml",
        ]
    else:
        candidates = [
            vault_root.parent / "docker-deployment" / "modes" / "local" / "config" / "native.yaml",
            vault_root / "standalone.yaml",
        ]
    for candidate in candidates:
        try:
            text = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        if "config_server:" in text and "log_server:" in text and "squad_agent:" in text:
            raw_text = text
            break
        if not raw_text and text.strip():
            raw_text = text

    if not raw_text or "config_server:" not in raw_text or "log_server:" not in raw_text:
        return _build_full_capabilities_yaml(target_name, sa_port, sa_grpc_port, active_host, sandbox=sandbox)

    isolated_text = (
        raw_text
        .replace(
            "brain_id: ${TARGET_BRAIN_ID:obsidian-brain}",
            f"brain_id: ${{TARGET_BRAIN_ID:{target_name}}}",
        )
        .replace(
            "target_brain_id: ${TARGET_BRAIN_ID:obsidian-brain}",
            f"target_brain_id: ${{TARGET_BRAIN_ID:{target_name}}}",
        )
        .replace(
            "inventory_file: docker-deployment/modes/local/inventory.json",
            f"inventory_file: {inventory_rel}",
        )
        .replace(
            "inventory_file: docker-deployment/modes/local/config/inventory.json",
            f"inventory_file: {inventory_rel}",
        )
    )
    isolated_text = reSub(
        r'grpc_port:\s*"?\$\{SA_GRPC_PORT[:-]*\d+\}"?',
        f'grpc_port: "${{SA_GRPC_PORT:{sa_grpc_port}}}"',
        isolated_text,
    )
    isolated_text = reSub(
        r'port:\s*"?\$\{SA_PORT[:-]*\d+\}"?',
        f'port: "${{SA_PORT:{sa_port}}}"',
        isolated_text,
    )
    if active_host != "127.0.0.1":
        isolated_text = isolated_text.replace(":-127.0.0.1}", f":-{active_host}}}")
        isolated_text = isolated_text.replace(":127.0.0.1}", f":{active_host}}}")
    if sandbox:
        isolated_text = (
            isolated_text
            .replace("db_name: ${RAG_DBNAME:obsidiandb}", "db_name: ${TEST_DBNAME:testdb}")
            .replace("db_name: ${RAG_DBNAME:-obsidiandb}", "db_name: ${TEST_DBNAME:testdb}")
            .replace("db_name: ${TS_DBNAME:maindb}", "db_name: ${TEST_DBNAME:testdb}")
            .replace("db_name: ${TS_DBNAME:-maindb}", "db_name: ${TEST_DBNAME:testdb}")
            .replace("db_name: ${TS_DBNAME:obsidiandb}", "db_name: ${TEST_DBNAME:testdb}")
            .replace("db_name: ${TS_DBNAME:-obsidiandb}", "db_name: ${TEST_DBNAME:testdb}")
        )
    return isolated_text


# -----------------------------------------------------------------------------------------------


def seed_sandbox_repo_control(
    target_path: pathPath,
    target_name: str,
    sa_port: int,
    dry_run: bool = False,
) -> None:
    """
    Seeds isolated inventory.json and service-registry.json inside the sandbox brain
    so fleet operations never mutate or iterate over the live 30+ parent repositories.
    """
    repo_ctrl_dir = target_path / "05-Fleet-Operation" / "00-Repo-Control"
    inventory_payload = {
        "ecosystem": f"Bastien-Antigravity-Sandbox ({target_name})",
        "isolated_sandbox": True,
        "brain_id": target_name,
        "repositories": [
            {
                "name": target_name,
                "path": ".",
                "remote": f"https://github.com/Bastien-Antigravity/{target_name}.git",
                "master_branch": "develop",
                "repo_type": "satellite-brain",
            }
        ],
    }
    registry_payload = {
        "services": [
            {
                "name": f"squad-agent-{target_name}",
                "image": f"ghcr.io/bastien-antigravity/squad-agent-{target_name}",
                "default_port": sa_port,
                "protocol": "REST/gRPC",
                "archetype": "Orchestrator",
                "classification": "satellite_brain_squad",
            }
        ]
    }
    create_file(
        repo_ctrl_dir / "inventory.json",
        jsonDumps(inventory_payload, indent=2) + "\n",
        dry_run,
    )
    create_file(
        repo_ctrl_dir / "service-registry.json",
        jsonDumps(registry_payload, indent=2) + "\n",
        dry_run,
    )


# -----------------------------------------------------------------------------------------------


def seed_domain_repo_control(
    vault_dest: pathPath,
    target_name: str,
    dry_run: bool = False,
) -> None:
    """
    Seeds fresh empty domain inventory.json and service-registry.json inside a clean
    external domain vault so Bastien-Antigravity repositories are never mixed in.
    """
    repo_ctrl_dir = vault_dest / "05-Fleet-Operation" / "00-Repo-Control"
    inventory_payload = {
        "ecosystem": f"Domain-Workspace ({target_name})",
        "domain_workspace": True,
        "brain_id": target_name,
        "repositories": [],
    }
    registry_payload = {
        "brain_id": target_name,
        "services": [],
    }
    create_file(
        repo_ctrl_dir / "inventory.json",
        jsonDumps(inventory_payload, indent=2) + "\n",
        dry_run,
    )
    create_file(
        repo_ctrl_dir / "service-registry.json",
        jsonDumps(registry_payload, indent=2) + "\n",
        dry_run,
    )


# -----------------------------------------------------------------------------------------------


def _seed_workspace_cargo_config(
    workspace_dest: pathPath,
    core_workspace_root: pathPath,
    dry_run: bool = False,
) -> None:
    """
    Seeds workspace_dest/.cargo/config.toml with the Triple-Block header and relative paths
    to local Rust library crates inside workspace_dest or reachable in core_workspace_root.
    """
    ignored_dirs = {".git", ".cargo", ".venv", "venv", "target", "node_modules", "04-Rapid-Prototyping"}
    discovered_paths: typeList[str] = []
    seen_paths: typeSet[str] = set()

    def _scan_root_for_crates(scan_root: pathPath) -> None:
        if not scan_root.is_dir():
            return
        try:
            repos = sorted(scan_root.iterdir())
        except OSError:
            return
        for repo in repos:
            if not repo.is_dir() or repo.name.startswith(".") or repo.name in ignored_dirs:
                continue
            for pat in ("Cargo.toml", "rust/Cargo.toml", "*/rust/Cargo.toml"):
                for cargo_toml in sorted(repo.glob(pat)):
                    crate_dir = cargo_toml.parent
                    if not (crate_dir / "src" / "lib.rs").is_file():
                        continue
                    try:
                        rel_str = osPathRelpath(str(crate_dir.resolve()), str(workspace_dest.resolve()))
                    except ValueError:
                        continue
                    rel_posix = pathPath(rel_str).as_posix()
                    if rel_posix not in seen_paths:
                        seen_paths.add(rel_posix)
                        discovered_paths.append(rel_posix)

    _scan_root_for_crates(workspace_dest)
    if core_workspace_root.resolve() != workspace_dest.resolve():
        _scan_root_for_crates(core_workspace_root)

    paths_block = "paths = [\n" + "".join(f'    "{p}",\n' for p in discovered_paths) + "]\n"
    cargo_config_content = (
        "# =============================================================================\n"
        "# ESSENTIAL PROCESS: Workspace-level Cargo local dependency override configuration (Rust equivalent of go.work).\n"
        "#\n"
        "# DATA FLOW:\n"
        f"#   1. Discovered automatically by Cargo when compiling any Rust crate inside {workspace_dest.name}.\n"
        "#   2. Overrides remote GitHub dependencies with local domain or core workspace crate sources.\n"
        "#   3. Ignored automatically in standalone CI / Docker builds where this workspace root file is absent.\n"
        "#\n"
        "# KEY PARAMETERS:\n"
        "#   - paths: Workspace-relative paths to local Rust library crates (domain + core SDKs).\n"
        "# =============================================================================\n\n"
        + paths_block
    )
    create_file(workspace_dest / ".cargo" / "config.toml", cargo_config_content, dry_run)


# -----------------------------------------------------------------------------------------------


def _seed_workspace_go_work(
    workspace_dest: pathPath,
    core_workspace_root: pathPath,
    dry_run: bool = False,
) -> None:
    """
    Seeds workspace_dest/go.work referencing local core Go SDK modules (when reachable)
    so domain Go microservices resolve local Bastien-Antigravity SDKs without go.mod replace pollution.
    """
    core_sdk_dirs = (
        "microservice-toolbox",
        "distributed-config",
        "safe-socket",
        "flexible-logger",
        "universal-logger",
        "notif-server",
    )
    use_entries: typeList[str] = []
    if core_workspace_root.is_dir():
        for sdk_name in core_sdk_dirs:
            sdk_path = core_workspace_root / sdk_name
            if (sdk_path / "go.mod").is_file():
                try:
                    rel_str = osPathRelpath(str(sdk_path.resolve()), str(workspace_dest.resolve()))
                    use_entries.append(pathPath(rel_str).as_posix())
                except ValueError:
                    continue

    use_block = ""
    if use_entries:
        formatted = "\n".join(f"\t{e}" for e in use_entries)
        use_block = f"\nuse (\n{formatted}\n)\n"

    go_work_content = f"go 1.26.12\n{use_block}"
    create_file(workspace_dest / "go.work", go_work_content, dry_run)
