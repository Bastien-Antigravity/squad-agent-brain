#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Dynamic ecosystem port probing and non-colliding satellite brain (HTTP, gRPC) port
allocation extracted from scaffold_new_brain.py.

DATA FLOW:
1. Probes active localhost (127.0.0.1) and Docker bridge (127.0.0.2) capability ports.
2. Reads declared ecosystem capability ports from AppConfig and scans sibling compose files.
3. Allocates the next non-colliding (HTTP, gRPC) port pair for satellite or domain brains.

KEY PARAMETERS:
- app_config: Optional AppConfig instance (defaults to src.bootstrap.config).
- target_path: Destination directory whose siblings are scanned for docker-compose.yaml ports.
"""

from os import environ as osEnviron
from pathlib import Path as pathPath
from socket import AF_INET as socketAF_INET, SOCK_STREAM as socketSOCK_STREAM, socket as socketSocket
from typing import Any as typeAny, Set as typeSet, Tuple as typeTuple

from src import bootstrap

# -----------------------------------------------------------------------------------------------


def is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """Checks whether a port is currently open and accepting connections."""
    try:
        with socketSocket(socketAF_INET, socketSOCK_STREAM) as s:
            s.settimeout(0.3)
            return s.connect_ex((host, port)) == 0
    except OSError:
        return False


# -----------------------------------------------------------------------------------------------


def resolve_active_fleet_host(app_config: typeAny = None) -> str:
    """
    Detects whether the active base L1/L2 fleet is running on Docker loopback (127.0.0.2)
    or native localhost (127.0.0.1) by probing configured capability ports dynamically.
    """
    env_host = osEnviron.get("HOST_IP", "").strip()
    if env_host:
        return env_host

    active_cfg = app_config if app_config is not None else bootstrap.config
    probe_ports: typeSet[int] = set()
    get_listen_fn = getattr(active_cfg, "get_listen_addr", None) if active_cfg else None
    if callable(get_listen_fn):
        for cap_name in ("web_interface", "config_server", "nats"):
            try:
                addr = get_listen_fn(cap_name)
                if addr and ":" in addr:
                    port_str = addr.rsplit(":", 1)[1]
                    if port_str.isdigit():
                        probe_ports.add(int(port_str))
            except (ValueError, AttributeError):
                continue

    if probe_ports:
        local_up = any(is_port_in_use(p, "127.0.0.1") for p in probe_ports)
        docker_up = any(is_port_in_use(p, "127.0.0.2") for p in probe_ports)
        if docker_up and not local_up:
            return "127.0.0.2"

    return "127.0.0.1"


# -----------------------------------------------------------------------------------------------


def get_allocated_ecosystem_ports(app_config: typeAny = None) -> typeSet[int]:
    """
    Dynamically extracts all ports declared across ecosystem capabilities
    directly from the active configuration profile (single source of truth).
    """
    allocated: typeSet[int] = set()
    active_cfg = app_config if app_config is not None else bootstrap.config
    config_data = getattr(active_cfg, "data", {}) if active_cfg else {}
    caps = config_data.get("capabilities", {})
    for _, c_val in caps.items():
        if isinstance(c_val, dict):
            for k, v in c_val.items():
                if "port" in k and str(v).isdigit():
                    allocated.add(int(v))
                elif isinstance(v, dict):
                    for sub_k, sub_v in v.items():
                        if "port" in sub_k and str(sub_v).isdigit():
                            allocated.add(int(sub_v))
    return allocated


# -----------------------------------------------------------------------------------------------


def resolve_available_ports(target_path: pathPath, app_config: typeAny = None) -> typeTuple[int, int]:
    """
    Finds the next free non-colliding (HTTP, gRPC) port pair for the satellite brain.
    Extracts allocated ports dynamically from the ecosystem configuration and verifies
    local socket availability without any hardcoded port constants or .env files.
    """
    active_cfg = app_config if app_config is not None else bootstrap.config
    used_ports = get_allocated_ecosystem_ports(active_cfg)

    squad_cap = (
        getattr(active_cfg, "data", {})
        .get("capabilities", {})
        .get("squad_agent", {})
    )
    base_port_val = squad_cap.get("satellite_base_port", 8185)
    base_grpc_val = squad_cap.get("satellite_base_grpc_port", 8187)
    base_port = int(base_port_val) if str(base_port_val).isdigit() else 8185
    base_grpc_port = int(base_grpc_val) if str(base_grpc_val).isdigit() else 8187
    port_gap = base_grpc_port - base_port if base_grpc_port > base_port else 2

    parent = target_path.parent
    try:
        siblings = list(parent.iterdir())
    except OSError as e:
        bootstrap.logger.debug(f"ScaffoldNewBrain : Sibling port scan skipped ({e}).")
        siblings = []

    for sibling in siblings:
        if not sibling.is_dir():
            continue
        compose_file = sibling / "docker-compose.yaml"
        try:
            compose_text = compose_file.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in compose_text.splitlines():
            if "SA_PORT" in line or "SA_GRPC_PORT" in line:
                cleaned = (
                    line.replace(":", " ")
                    .replace("-", " ")
                    .replace("}", " ")
                    .replace('"', " ")
                    .replace("'", " ")
                )
                for token in cleaned.split():
                    if token.isdigit():
                        used_ports.add(int(token))

    port = base_port
    while True:
        grpc_port = port + port_gap
        if port not in used_ports and grpc_port not in used_ports:
            if not is_port_in_use(port) and not is_port_in_use(grpc_port):
                return port, grpc_port
        port += 10
