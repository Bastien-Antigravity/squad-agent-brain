#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Provides RuntimeCapabilities detection, incident tier classification, NATS subject partitioning,
and unified diff safety validation for the Fleet Auto-Repair subsystem.

DATA FLOW:
1. Parses autorepair capability configuration from AppConfig.
2. Classifies incoming incident payloads into Operational Tiers 1-4 and builds deduplication signatures.
3. Validates unified diffs against size bounds, protected files/directories, symlinks, and containment.

KEY PARAMETERS:
- payload: Raw incident payload emitted by watchdog-agent.
- diff_text: Candidate unified diff proposed for automated repair.
- workspace_root: Root directory probed for write permissions and toolchain presence.
"""

from dataclasses import dataclass as dataclassesDataclass
from os import getpid as osGetpid
from pathlib import Path as pathlibPath
from shutil import which as shutilWhich
from typing import Any as typeAny, Dict as typeDict, List as typeList, Tuple as typeTuple

# -----------------------------------------------------------------------------------------------

_MAX_MEMORY_INCIDENTS = 200
_MAX_PATCH_LINES = 250
_OPEN_INCIDENT_STATUSES = frozenset({
    "AWAITING_APPROVAL",
    "PROPOSAL_ONLY",
    "FROZEN",
    "UPSTREAM_BLOCKED",
    "VERIFICATION_FAILED",
    "DIRTY_WORKTREE_BLOCKED",
})
_BLOCKED_PATCH_FILES = frozenset({
    "version.txt",
    ".env",
    "docker-compose.yaml",
    "docker-compose.yml",
    "agents.md",
    "ai-context.md",
    "contributing.md",
    "license",
    "go.mod",
    "go.sum",
    "go.work",
    "go.work.sum",
    "cargo.toml",
    "cargo.lock",
    "pyproject.toml",
    "poetry.lock",
    "uv.lock",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "makefile",
    "dockerfile",
    ".dockerignore",
    ".gitignore",
    "standalone.yaml",
    "native.yaml",
    "workspaces.yaml",
})
_BLOCKED_PATCH_DIRS = frozenset({".git", ".github", ".cargo", ".agents"})
_TIER_NAMES = {
    1: "Tier 1: Port / Lock Contention",
    2: "Tier 2: Configuration / Symlink Drift",
    3: "Tier 3: Upstream Dependency Outage",
    4: "Tier 4: Code Defect / Runtime Panic",
}

# -----------------------------------------------------------------------------------------------


def _get_cap_section(config: typeAny, section: str) -> typeDict[str, typeAny]:
    """Merges global config-server capabilities[section] with local service slice config.data[section]."""
    if config is None:
        return {}
    data = getattr(config, "data", None) or {}
    merged: typeDict[str, typeAny] = {}
    global_cap = (data.get("capabilities") or {}).get(section)
    if global_cap:
        merged.update(global_cap)
    local_cap = data.get(section)
    if local_cap:
        merged.update(local_cap)
    return merged


# -----------------------------------------------------------------------------------------------


def _parse_bool_flag(raw: typeAny, *, field_name: str) -> bool:
    """Parses YAML boolean or env-expanded string ('true'/'false'), failing fast if malformed."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        norm = raw.strip().lower()
        if norm in ("true", "1", "yes"):
            return True
        if norm in ("false", "0", "no"):
            return False
    raise ValueError(f"AutoRepair : Invalid boolean value for '{field_name}': {raw!r}")


# -----------------------------------------------------------------------------------------------


def _resolve_autorepair_enabled(squad_cap: typeDict[str, typeAny]) -> bool:
    """Validates and extracts mandatory startup autorepair.enabled flag from AppConfig."""
    autorepair_cap = squad_cap.get("autorepair")
    if not isinstance(autorepair_cap, dict) or "enabled" not in autorepair_cap:
        raise ValueError(
            "AutoRepair : Missing required 'squad_agent.autorepair.enabled' in configuration file"
        )
    return _parse_bool_flag(autorepair_cap["enabled"], field_name="squad_agent.autorepair.enabled")


# -----------------------------------------------------------------------------------------------


def resolve_incident_subject(subject_prefix: str, brain_id: str) -> str:
    """Matches watchdog-agent's ResolveIncidentSubject NATS partitioning convention."""
    prefix = subject_prefix.strip() if subject_prefix and subject_prefix.strip() else "bastien-antigravity"
    clean_brain = brain_id.strip() if brain_id else ""
    if not clean_brain or clean_brain in ("obsidian-brain", "root", "main"):
        return f"{prefix}.fleet.incident"
    return f"{prefix}.{clean_brain}.fleet.incident"


# -----------------------------------------------------------------------------------------------


def classify_incident_tier(payload: typeDict[str, typeAny]) -> int:
    """Classifies an incident payload into Operational Tiers 1-4."""
    haystack = " ".join([
        str(payload.get("message", "")),
        str(payload.get("stack_trace", "")),
    ]).lower()

    if any(k in haystack for k in (
        "address already in use",
        "bind: address already in use",
        "failed to acquire file lock",
        "watchdog-agent.lock",
    )):
        return 1

    if any(k in haystack for k in (
        "standalone.yaml",
        "missing config section",
        "unexpanded env",
        "config load error",
        "symlink",
    )):
        return 2

    if any(k in haystack for k in (
        "connection refused",
        "connection timed out",
        "failed to connect to nats",
        "failed to ping postgresql",
        "failed to resolve",
        "config_server",
        "timescale_db",
    )):
        return 3

    return 4


# -----------------------------------------------------------------------------------------------


def _incident_signature(brain_id: str, service_name: str, payload: typeDict[str, typeAny]) -> typeTuple[str, str, str, str, str]:
    """Builds a stable deduplication tuple for an incident."""
    return (
        brain_id,
        service_name,
        str(payload.get("filename", "")),
        str(payload.get("line_number", "")),
        str(payload.get("level_str", "ERROR")),
    )


# -----------------------------------------------------------------------------------------------


def validate_proposed_diff(diff_text: str, git_root: pathlibPath, service_dir: pathlibPath) -> typeTuple[bool, str, typeList[str]]:
    """Validates unified diff syntax, size limits, and target path containment inside service_dir."""
    if not diff_text or not diff_text.strip():
        return False, "Empty diff payload.", []
    lines = diff_text.splitlines()
    if len(lines) > _MAX_PATCH_LINES:
        return False, f"Patch exceeds safety bound ({len(lines)} > {_MAX_PATCH_LINES} lines).", []
    if not any(line.startswith("@@ ") for line in lines):
        return False, "Patch lacks unified diff hunk header (@@).", []

    raw_paths: typeList[str] = []
    for line in lines:
        if line.startswith("--- ") or line.startswith("+++ "):
            token = line[4:].split("\t", 1)[0].strip()
            if token == "/dev/null":
                continue
            if token.startswith("a/") or token.startswith("b/"):
                token = token[2:]
            nested_prefix = f"{git_root.parent.name}/{git_root.name}/"
            if token.startswith(nested_prefix):
                token = token[len(nested_prefix):]
            elif token.startswith(f"{git_root.name}/"):
                token = token[len(git_root.name) + 1:]
            raw_paths.append(token)

    if not raw_paths:
        return False, "Patch contains no target file headers.", []

    resolved_service = service_dir.resolve()
    resolved_git = git_root.resolve()
    clean_paths: typeList[str] = []
    for rel_str in raw_paths:
        rel_path = pathlibPath(rel_str)
        if not rel_str or rel_path.is_absolute() or ".." in rel_path.parts:
            return False, f"Unsafe patch path '{rel_str}'.", []
        name_lower = rel_path.name.lower()
        parts_lower = {part.lower() for part in rel_path.parts}
        if (
            (parts_lower & _BLOCKED_PATCH_DIRS)
            or name_lower in _BLOCKED_PATCH_FILES
            or name_lower.endswith((".pem", ".key", ".sql", ".crt"))
            or name_lower.startswith(".env")
            or name_lower.startswith("dockerfile")
            or (name_lower.startswith("requirements") and name_lower.endswith(".txt"))
        ):
            return False, f"Protected file '{rel_str}' cannot be auto-patched.", []
        cur_check = resolved_git
        for part in rel_path.parts:
            cur_check = cur_check / part
            if cur_check.is_symlink():
                return False, f"Protected symlink '{rel_str}' cannot be auto-patched.", []
        try:
            abs_target = (resolved_git / rel_path).resolve()
            abs_target.relative_to(resolved_service)
        except ValueError:
            return False, f"Patch target '{rel_str}' escapes service directory '{resolved_service.name}'.", []
        if rel_str not in clean_paths:
            clean_paths.append(rel_str)

    return True, "ok", clean_paths


# -----------------------------------------------------------------------------------------------


@dataclassesDataclass
class RuntimeCapabilities:
    """Detects whether this Squad Agent instance can mutate files / run tests or must stay proposal-only."""

    workspace_writable: bool
    git_available: bool
    toolchains: typeDict[str, str]
    watchdog_rest_url: str
    auto_apply: bool

    @classmethod
    def detect(cls, workspace_root: pathlibPath, config: typeAny, *, auto_apply: bool = False) -> "RuntimeCapabilities":
        writable = False
        probe_path = workspace_root / f".squad_write_probe_{osGetpid()}"
        try:
            probe_path.write_text("", encoding="utf-8")
            probe_path.unlink()
            writable = True
        except OSError:
            writable = False

        toolchains = {}
        for tool in ("go", "cargo", "pytest", "python3"):
            resolved = shutilWhich(tool)
            if resolved:
                toolchains[tool] = resolved

        watchdog_url = ""
        wd_cap = _get_cap_section(config, "watchdog_agent")
        if config is not None and wd_cap.get("rest_port"):
            addr = config.get_rest_addr("watchdog_agent")
            if addr and ":" in addr and not addr.startswith(":"):
                watchdog_url = f"http://{addr}"

        return cls(
            workspace_writable=writable,
            git_available=shutilWhich("git") is not None,
            toolchains=toolchains,
            watchdog_rest_url=watchdog_url,
            auto_apply=auto_apply,
        )

    def to_dict(self) -> typeDict[str, typeAny]:
        return {
            "workspace_writable": self.workspace_writable,
            "git_available": self.git_available,
            "toolchains": sorted(self.toolchains.keys()),
            "watchdog_rest_configured": bool(self.watchdog_rest_url),
            "auto_apply": self.auto_apply,
            "execution_mode": "verified_worktree" if (self.workspace_writable and self.git_available) else "proposal_only",
        }
