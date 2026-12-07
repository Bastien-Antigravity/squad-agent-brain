#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Single Source of Truth (SSoT) canonical port loader and shared directory/platform exclusion sets
for the mechanical ComplianceAuditor.

DATA FLOW:
1. Loads canonical capability ports from docker-deployment/modes/local/config/native.yaml.
2. Falls back to _FALLBACK_BASE_PORTS in standalone single-repo CI checkouts.
3. Exports CANONICAL_PORTS, EXCLUDED_DIRS, and platform-exclusive stdlib symbol sets.

KEY PARAMETERS:
- workspace_root: Optional workspace root override for SSoT YAML lookup.
"""

from pathlib import Path as pathPath
from re import match as reMatch, search as reSearch
from typing import Dict as typeDict, Optional as typeOptional

# -----------------------------------------------------------------------------------------------

_FALLBACK_BASE_PORTS: typeDict[str, str] = {
    "3306": "config_server (TCP)",
    "3307": "config_server (gRPC)",
    "3308": "config_server (REST)",
    "9020": "log_server (SafeSocket TCP)",
    "9021": "log_server (gRPC)",
    "1026": "notif_server (TCP)",
    "1027": "notif_server (gRPC)",
    "1029": "notif_server (REST)",
    "1863": "tele_remote (gRPC)",
    "5000": "web_interface (HTTP)",
    "8001": "web_interface (gRPC)",
    "9090": "watchdog_agent (TCP)",
    "9095": "watchdog_agent (HTTP)",
    "4222": "nats_server (Core)",
    "8222": "nats_server (HTTP)",
    "5432": "timescale_db (PostgreSQL)",
    "8085": "squad_agent (REST)",
    "8087": "squad_agent (gRPC)",
    "8185": "squad_agent (Satellite REST)",
    "8187": "squad_agent (Satellite gRPC)",
    "8090": "rag_engine (MCP SSE)",
    "8091": "rag_engine (gRPC)",
    "8093": "rag_engine (REST)",
    "8082": "rag_engine (Dashboard)",
    "9000": "rag_engine (Vector DB)",
}

# -----------------------------------------------------------------------------------------------


def load_canonical_ports_from_ssot(workspace_root: typeOptional[pathPath] = None) -> typeDict[str, str]:
    """
    Loads canonical base fleet ports dynamically from the SSoT config file
    (docker-deployment/modes/local/config/native.yaml) at cold startup, falling back
    to _FALLBACK_BASE_PORTS only in standalone single-repo CI checkouts.
    """
    ports = dict(_FALLBACK_BASE_PORTS)
    ws_root = workspace_root or pathPath(__file__).resolve().parents[5]
    native_yaml = ws_root / "docker-deployment" / "modes" / "local" / "config" / "native.yaml"
    if not native_yaml.is_file():
        return ports

    current_cap = "fleet"
    in_capabilities = False
    for raw_line in native_yaml.read_text(encoding="utf-8").splitlines():
        if raw_line.startswith("capabilities:"):
            in_capabilities = True
            continue
        if in_capabilities and raw_line and not raw_line.startswith(" "):
            in_capabilities = False
            continue
        if not in_capabilities:
            continue

        cap_match = reMatch(r"^    ([a-zA-Z0-9_]+):\s*$", raw_line)
        if cap_match:
            current_cap = cap_match.group(1)
            continue

        port_match = reSearch(
            r"^\s+([a-z0-9_]*port)\s*:\s*[\"']?\$\{[A-Z0-9_]+:(\d+)\}",
            raw_line,
        )
        if port_match:
            port_key, port_val = port_match.group(1), port_match.group(2)
            ports.setdefault(port_val, f"{current_cap} ({port_key})")
    return ports


# -----------------------------------------------------------------------------------------------

CANONICAL_PORTS: typeDict[str, str] = load_canonical_ports_from_ssot()

EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "node_modules", "target", "bin",
    "obj", "dist", "build", "vendor", ".rag_cache", "__pycache__", "archive",
}

PLATFORM_EXCLUSIVE_MODULES = {
    "winreg", "msvcrt", "winsound",
    "fcntl", "termios", "pwd", "grp", "resource", "pty", "syslog",
}

PLATFORM_EXCLUSIVE_OS_SYMBOLS = {
    "startfile", "fork", "getuid", "geteuid", "setuid", "killpg", "mkfifo", "waitpid",
}
