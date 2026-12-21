#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Provides shared orchestration utility functions for path resolution, mode retrieval,
dynamic inventory querying, structured logging, host toolchain PATH normalization,
and Go toolchain version verification against go.work / go.mod manifests.
Boundary failure policy: Fail-Fast on incompatible toolchain versions; safe defaults on optional workspace discovery.

DATA FLOW:
1. Locates parent folders to resolve vault and workspace directories.
2. Reads MODE-MANUAL.md to fetch the active protocol.
3. Parses inventory.json to load registered fleet repositories.
4. Normalizes host PATH from /etc/paths, /etc/paths.d/*, and standard user toolchain directories,
   and verifies Go binary versions against go.mod / go.work requirements.

KEY PARAMETERS:
- script_file: Caller __file__ used to locate vault and workspace roots.
- base_path: Starting PATH string for resolve_host_toolchain_path.
- go_mod_or_work: Path to a go.mod or go.work file for verify_go_mod_toolchain.
"""

from json import load as jsonLoad
from os import environ as osEnviron, pathsep as osPathsep
from os.path import isdir as osPathIsdir
from pathlib import Path as pathPath
from re import MULTILINE as reMultiline, search as reSearch
from shutil import which as shutilWhich
from subprocess import SubprocessError as subprocessError, run as subprocessRun
from sys import stderr as sysStderr, stdout as sysStdout
from typing import Any as typeAny, Dict as typeDict, List as typeList, Tuple as typeTuple

# -----------------------------------------------------------------------------------------------
# TERMINAL COLORS
# -----------------------------------------------------------------------------------------------
C_RESET = "\033[0m"
C_CYAN = "\033[96m"
C_GREEN = "\033[92m"
C_YELLOW = "\033[93m"
C_RED = "\033[91m"
C_DIM = "\033[2m"
C_BOLD = "\033[1m"


# -----------------------------------------------------------------------------------------------
# SETUP FUNCTIONS
# -----------------------------------------------------------------------------------------------


def setup_terminal() -> None:
    """Standardizes stdout terminal output encoding to UTF-8 on Windows and POSIX systems."""
    if sysStdout.encoding != "utf-8":
        reconfigure = getattr(sysStdout, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except (OSError, ValueError) as exc:
                sysStderr.write(f"Warning: terminal UTF-8 reconfigure skipped: {exc}\n")


# -----------------------------------------------------------------------------------------------
# CONFIGURATION & LOGGING SETUP
# -----------------------------------------------------------------------------------------------


def get_config() -> typeAny:
    """Returns the centralized ecosystem configuration singleton from bootstrap."""
    from src.bootstrap import config
    return config


# -----------------------------------------------------------------------------------------------


def get_logger(name: str = "SquadLogger") -> typeAny:
    """Returns the centralized UniLog logging engine singleton from bootstrap."""
    _ = name
    from src.bootstrap import logger
    return logger


# -----------------------------------------------------------------------------------------------
# TOOLCHAIN PATH & VERSION VERIFICATION
# -----------------------------------------------------------------------------------------------


def resolve_host_toolchain_path(base_path: str = "") -> str:
    """
    Normalizes host PATH for non-login subprocesses by reading POSIX /etc/paths,
    /etc/paths.d/*, and standard user toolchain bin directories without duplicating paths.
    """
    raw_base = base_path if base_path else osEnviron.get("PATH", "")
    entries: typeList[str] = [p for p in raw_base.split(osPathsep) if p]
    seen = set(entries)

    def _append_if_dir(candidate: str) -> None:
        expanded = str(pathPath(candidate).expanduser())
        if expanded and expanded not in seen and osPathIsdir(expanded):
            entries.append(expanded)
            seen.add(expanded)

    try:
        etc_lines = pathPath("/etc/paths").read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        etc_lines = []
    for line in etc_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            _append_if_dir(stripped)

    try:
        paths_d_files = sorted(pathPath("/etc/paths.d").iterdir())
    except OSError:
        paths_d_files = []
    for entry_file in paths_d_files:
        try:
            sub_lines = entry_file.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for line in sub_lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                _append_if_dir(stripped)

    for extra_dir in (
        str(pathPath.home() / ".cargo" / "bin"),
        str(pathPath.home() / "go" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/go/bin",
        "/usr/local/bin",
    ):
        _append_if_dir(extra_dir)

    return osPathsep.join(entries)


# -----------------------------------------------------------------------------------------------


def verify_go_mod_toolchain(go_mod_or_work: pathPath, *, path_env: str = "") -> typeTuple[bool, str]:
    """
    Verifies that an installed Go binary exists in PATH and satisfies the 'go X.Y[.Z]'
    requirement declared in go_mod_or_work (installed >= required).
    """
    try:
        content = go_mod_or_work.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        return False, f"Unable to read {go_mod_or_work.name}: {exc}"

    req_match = reSearch(r"^go\s+(\d+\.\d+(?:\.\d+)?)\b", content, reMultiline)
    required_ver = req_match.group(1) if req_match else ""

    effective_path = resolve_host_toolchain_path(path_env)
    go_bin = shutilWhich("go", path=effective_path)
    if not go_bin:
        req_note = f" (required go {required_ver} per {go_mod_or_work.name})" if required_ver else ""
        return False, f"Go toolchain missing from PATH{req_note}."

    if not required_ver:
        return True, f"go ({go_bin})"

    req_parts = [int(x) for x in required_ver.split(".")]
    while len(req_parts) < 3:
        req_parts.append(0)
    req_tuple = (req_parts[0], req_parts[1], req_parts[2])

    try:
        res = subprocessRun(
            [go_bin, "version"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=5,
        )
    except (OSError, subprocessError) as exc:
        return False, f"Failed running '{go_bin} version': {exc}"

    out = (res.stdout or res.stderr or "").strip()
    inst_match = reSearch(r"go(\d+)\.(\d+)(?:\.(\d+))?", out)
    if res.returncode != 0 or not inst_match:
        return False, f"Unable to parse Go version from '{go_bin} version': {out or 'empty output'}"

    inst_maj = int(inst_match.group(1))
    inst_min = int(inst_match.group(2))
    inst_patch = int(inst_match.group(3) or 0)
    inst_tuple = (inst_maj, inst_min, inst_patch)
    installed_str = f"{inst_maj}.{inst_min}.{inst_patch}" if inst_match.group(3) is not None else f"{inst_maj}.{inst_min}"

    if inst_tuple < req_tuple:
        return (
            False,
            f"Incompatible Go version go{installed_str} at {go_bin}: {go_mod_or_work.name} requires go >= {required_ver}.",
        )

    return True, f"go{installed_str} ({go_bin})"


# -----------------------------------------------------------------------------------------------
# PATH & ECOSYSTEM RESOLUTION
# -----------------------------------------------------------------------------------------------


def resolve_vault_and_workspace(script_file: str) -> typeTuple[pathPath, pathPath]:
    """
    Dynamically resolves the vault root (obsidian-brain or custom brain) and workspace root (parent of vault).
    Honors explicit Docker/container environment overrides (OBSIDIAN_VAULT_PATH, BRAIN_DIR, WORKSPACE_ROOT).
    """
    current = pathPath(script_file).resolve().parent
    vault_root = None

    env_vault = osEnviron.get("OBSIDIAN_VAULT_PATH") or osEnviron.get("BRAIN_DIR")
    if env_vault:
        candidate = pathPath(env_vault).resolve()
        if candidate.is_dir():
            vault_root = candidate

    if not vault_root:
        for parent in [current] + list(current.parents):
            if (parent / "08-Squad-Agent").is_dir() and (parent / "00-AI-Orchestration").is_dir():
                vault_root = parent
                break
            if parent.name == "obsidian-brain" or parent.name.endswith("-brain"):
                vault_root = parent
                break

    if not vault_root and pathPath("/app/brain").is_dir():
        vault_root = pathPath("/app/brain").resolve()

    if not vault_root:
        for parent in [current] + list(current.parents):
            if parent.name == "08-Squad-Agent" or parent.name == "Scripts":
                vault_root = parent.parent
                break
        if not vault_root:
            vault_root = current

    workspace_root = None
    env_workspace = osEnviron.get("WORKSPACE_ROOT")
    if env_workspace:
        candidate_ws = pathPath(env_workspace).resolve()
        if candidate_ws.is_dir():
            workspace_root = candidate_ws

    if not workspace_root:
        for p in [vault_root] + list(vault_root.parents):
            if (p / "docker-deployment").exists() and (p / "microservice-toolbox").exists():
                workspace_root = p
                break
            if (p / "Bastien-Antigravity" / "docker-deployment").exists():
                workspace_root = p / "Bastien-Antigravity"
                break
    if not workspace_root and pathPath("/workspace").is_dir():
        workspace_root = pathPath("/workspace").resolve()
    if not workspace_root:
        workspace_root = vault_root.parent
    return vault_root, workspace_root


# -----------------------------------------------------------------------------------------------
# GOVERNANCE & STATE OPERATIONS
# -----------------------------------------------------------------------------------------------


def get_active_mode(vault_root: pathPath) -> str:
    """
    Retrieves the currently selected active squad mode protocol from environment
    or fallback MODE-MANUAL.md.
    """
    mode = osEnviron.get("SQUAD_ACTIVE_MODE")
    if mode:
        return mode

    mode_file = vault_root / "00-AI-Orchestration" / "Config" / "MODE-MANUAL.md"
    try:
        with open(mode_file, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("active_mode:"):
                    return line.split(":")[1].strip()
    except FileNotFoundError:
        return "4"
    except OSError as exc:
        sysStderr.write(f"Warning: failed to read {mode_file}: {exc}\n")
    return "4"


# -----------------------------------------------------------------------------------------------


def get_fleet_repositories(vault_root: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Loads and returns the list of all registered repositories from inventory.json."""
    inventory_path = vault_root / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
    try:
        with open(inventory_path, "r", encoding="utf-8") as f:
            data = jsonLoad(f)
            return data.get("repositories", [])
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        sysStderr.write(f"⚠️ Failed to load inventory.json: {exc}\n")
        return []


# -----------------------------------------------------------------------------------------------


def resolve_active_workspaces(workspace_root: pathPath) -> set:
    """
    Resolves the set of active workspace repository folder names:
    1. Environment variables: ACTIVE_WORKSPACES or WORKSPACE_PATHS.
    2. *.code-workspace JSON files in workspace_root.
    3. Fallback: Sibling directories containing .git.
    """
    active = set()
    workspace_root = pathPath(workspace_root).resolve()

    env_var = osEnviron.get("ACTIVE_WORKSPACES") or osEnviron.get("WORKSPACE_PATHS")
    if env_var:
        for item in env_var.split(","):
            if item.strip():
                active.add(pathPath(item.strip()).name)
        if active:
            return active

    for ws_file in workspace_root.glob("*.code-workspace"):
        try:
            with open(ws_file, "r", encoding="utf-8") as f:
                data = jsonLoad(f)
                for folder in data.get("folders", []):
                    p = folder.get("path")
                    if p:
                        active.add(pathPath(p).name)
        except (OSError, ValueError) as exc:
            sysStderr.write(f"Warning: skipping unreadable workspace file {ws_file}: {exc}\n")

    if active:
        return active

    try:
        for item in workspace_root.iterdir():
            if item.is_dir() and (item / ".git").exists():
                active.add(item.name)
    except OSError as exc:
        sysStderr.write(f"Warning: unable to scan workspace directory {workspace_root}: {exc}\n")

    return active
