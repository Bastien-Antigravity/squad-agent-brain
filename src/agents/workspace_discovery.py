#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Provides domain workspace discovery, role slug normalization, fail-fast mutation boundary guards,
and atomic synced file persistence for autonomous squad agents.

DATA FLOW:
1. Discovers external domain workspaces from EXTRA_WORKSPACES_DIR, EXTRA_WORKSPACES, and workspaces.yaml.
2. Validates target workspace containment, symlinks, protected filenames, and Complexity Gate bounds.
3. Persists edited files atomically via .tmp write + fsync + Path.replace.

KEY PARAMETERS:
- central_vault_root: Primary obsidian-brain vault path.
- active_workspace_root: Resolved workspace root guarding all file writes.
- path_arg: Relative file path requested by an agent tool call.
"""

from os import fsync as osFsync, getenv as osGetenv
from pathlib import Path as pathPath
from re import split as reSplit, sub as reSub
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional, Set as typeSet, Tuple as typeTuple
from yaml import safe_load as yamlSafeLoad

from src.lib.orchestration_lib import resolve_vault_and_workspace

# -----------------------------------------------------------------------------------------------

_BLOCKED_WORKSPACE_ROOTS = frozenset({
    pathPath("/"),
    pathPath("/etc"),
    pathPath("/private/etc"),
    pathPath("/var"),
    pathPath("/private/var"),
    pathPath("/usr"),
    pathPath("/bin"),
    pathPath("/sbin"),
    pathPath("/System"),
    pathPath("/Library"),
    pathPath("/dev"),
    pathPath("/proc"),
    pathPath("/sys"),
    pathPath("/root"),
})

_RESERVED_PRIMARY_BRAINS = frozenset({"obsidian-brain", "root", "main"})

_PROTECTED_SANDBOX_FILENAMES = frozenset({
    "version.txt",
    "standalone.yaml",
    ".env",
    "docker-compose.yaml",
    "docker-compose.yml",
})

# -----------------------------------------------------------------------------------------------


def slugify_role_name(raw_name: str) -> str:
    """Normalizes a prompt stem or role label into a canonical lowercase slug."""
    cleaned = reSub(r"^prompt[-_]+", "", str(raw_name).strip(), flags=0)
    if cleaned.lower().startswith("prompt"):
        cleaned = reSub(r"^prompt[-_]*", "", cleaned, flags=0)
    lowered = cleaned.lower()
    if lowered.startswith("prompt"):
        lowered = lowered[6:]
    return reSub(r"[^a-z0-9]", "", lowered)


# -----------------------------------------------------------------------------------------------


def _infer_domain_vault_path(*, workspace_path: pathPath, brain_id: str) -> pathPath:
    """Infers the Obsidian vault root inside a registered domain workspace."""
    if (workspace_path / "00-AI-Orchestration").is_dir() or (workspace_path / "07-Core-KMS" / "Role-Prompts").is_dir():
        return workspace_path
    named_child = (workspace_path / brain_id).resolve()
    if (named_child / "00-AI-Orchestration").is_dir() or (named_child / "07-Core-KMS" / "Role-Prompts").is_dir():
        return named_child
    try:
        for child in sorted(workspace_path.iterdir(), key=lambda p: p.name):
            if child.is_dir() and not child.name.startswith("."):
                if (child / "00-AI-Orchestration").is_dir() or (child / "07-Core-KMS" / "Role-Prompts").is_dir():
                    return child.resolve()
    except OSError:
        return workspace_path
    if named_child.is_dir():
        return named_child
    return workspace_path


# -----------------------------------------------------------------------------------------------


def _parse_extra_workspaces_env(raw_extra: str) -> typeList[str]:
    """Splits EXTRA_WORKSPACES supporting both comma and colon entry delimiters."""
    entries: typeList[str] = []
    for comma_part in raw_extra.split(","):
        chunk = comma_part.strip()
        if not chunk:
            continue
        for colon_part in reSplit(r":(?![\\/])", chunk):
            cleaned = colon_part.strip()
            if cleaned:
                entries.append(cleaned)
    return entries


# -----------------------------------------------------------------------------------------------


def translate_workspace_path(
    *,
    raw_path: pathPath,
    central_workspace_root: typeOptional[pathPath] = None,
) -> pathPath:
    """
    Translates workspace/vault paths bidirectionally between host paths (e.g.
    /Users/.../workspaces/<ws>) and container mounts (/workspaces/<ws>, /workspace/...)
    when the literal path does not exist in the current runtime.
    """
    candidate = pathPath(raw_path).expanduser()
    if candidate.exists():
        return candidate.resolve()

    raw_parts = candidate.parts
    extra_dir_raw = osGetenv("EXTRA_WORKSPACES_DIR", "").strip()
    if extra_dir_raw:
        extra_dir = pathPath(extra_dir_raw).resolve()
        if extra_dir.is_dir():
            if "workspaces" in raw_parts:
                ws_idx = len(raw_parts) - 1 - list(reversed(raw_parts)).index("workspaces")
                suffix = raw_parts[ws_idx + 1:]
                if suffix:
                    mapped = extra_dir.joinpath(*suffix).resolve()
                    if mapped.exists():
                        return mapped
            if len(raw_parts) >= 2:
                two_seg = (extra_dir / candidate.parent.name / candidate.name).resolve()
                if two_seg.exists():
                    return two_seg
            if candidate.name:
                one_seg = (extra_dir / candidate.name).resolve()
                if one_seg.exists():
                    return one_seg

    if central_workspace_root is not None:
        central_ws = pathPath(central_workspace_root).resolve()
        if len(raw_parts) >= 3 and raw_parts[0] == "/" and raw_parts[1] == "workspaces":
            host_mapped = (central_ws / "docker-deployment" / "workspaces").joinpath(*raw_parts[2:]).resolve()
            if host_mapped.exists():
                return host_mapped
        if len(raw_parts) >= 2 and raw_parts[0] == "/" and raw_parts[1] == "workspace":
            suffix = raw_parts[2:]
            host_core = central_ws.joinpath(*suffix).resolve() if suffix else central_ws
            if host_core.exists():
                return host_core

    return candidate.resolve()


# -----------------------------------------------------------------------------------------------


def is_bastien_compliant_workspace(
    *,
    workspace_path: pathPath,
    central_workspace_root: pathPath,
    logger: typeOptional[typeAny] = None,
) -> bool:
    """
    Determines whether workspace_path should enforce Bastien-Antigravity ecosystem
    conventions (AGENTS.md, microservice-toolbox, ComplianceAuditor) or treat the
    directory as an external non-Bastien repository.
    """
    ws_resolved = translate_workspace_path(
        raw_path=workspace_path,
        central_workspace_root=central_workspace_root,
    )
    central_resolved = pathPath(central_workspace_root).resolve()

    meta_file = ws_resolved / ".squad-workspace.yaml"
    try:
        meta_raw = meta_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        meta_raw = ""
    except OSError as exc:
        if logger is not None:
            logger.warning(f"DomainWorkspaceDiscovery : Could not read '{meta_file}': {exc}")
        meta_raw = ""
    if meta_raw:
        try:
            meta = yamlSafeLoad(meta_raw) or {}
        except Exception as exc:
            if logger is not None:
                logger.warning(f"DomainWorkspaceDiscovery : Invalid .squad-workspace.yaml in '{ws_resolved}': {exc}")
            meta = {}
        if isinstance(meta, dict):
            profile = str(meta.get("compliance_profile") or "").strip().lower()
            if profile in ("external", "non-bastien", "generic", "none") or meta.get("bastien_compliance") is False:
                return False
            if profile in ("bastien", "ecosystem") or meta.get("bastien_compliance") is True:
                return True

    if ws_resolved == central_resolved or ws_resolved.is_relative_to(central_resolved):
        return True

    if (
        (ws_resolved / "standalone.yaml").exists()
        or (ws_resolved / "00-AI-Orchestration").is_dir()
        or (ws_resolved / "05-Fleet-Operation").is_dir()
        or (ws_resolved / "07-Core-KMS" / "Role-Prompts").is_dir()
        or (ws_resolved / "microservice-toolbox").is_dir()
    ):
        return True

    try:
        children = list(ws_resolved.iterdir())
    except OSError as exc:
        if logger is not None:
            logger.warning(f"DomainWorkspaceDiscovery : Could not inspect '{ws_resolved}': {exc}")
        children = []
    for child in children:
        if child.is_dir() and not child.name.startswith("."):
            if (child / "00-AI-Orchestration").is_dir() or (child / "07-Core-KMS" / "Role-Prompts").is_dir():
                return True

    agents_md = ws_resolved / "AGENTS.md"
    try:
        agents_text = agents_md.read_text(encoding="utf-8", errors="ignore")
    except FileNotFoundError:
        agents_text = ""
    except OSError as exc:
        if logger is not None:
            logger.warning(f"DomainWorkspaceDiscovery : Could not read '{agents_md}': {exc}")
        agents_text = ""
    if agents_text and ("Bastien-Antigravity" in agents_text or "microservice-toolbox" in agents_text):
        return True

    if (ws_resolved / ".git").exists():
        return False

    return True


# -----------------------------------------------------------------------------------------------


def discover_registered_domain_workspaces(
    *,
    central_vault_root: pathPath,
    central_workspace_root: typeOptional[pathPath] = None,
    logger: typeOptional[typeAny] = None,
) -> typeList[typeDict[str, typeAny]]:
    """
    Discovers external registered domain vaults/workspaces and plain external Git repositories from:
    1. EXTRA_WORKSPACES_DIR (e.g. /workspaces in Docker)
    2. EXTRA_WORKSPACES (supporting both ',' and ':' delimiters)
    3. <central_vault_root>/09-RAG-Engine/workspaces.yaml (or EXTRA_WORKSPACES_CONFIG)
    """
    central_vault_resolved = pathPath(central_vault_root).resolve()
    discovered: typeDict[str, typeDict[str, typeAny]] = {}

    def _register(
        *,
        bid: str,
        ws_path: pathPath,
        v_path: pathPath,
        workspace_kind: str = "domain_brain",
    ) -> None:
        clean_bid = bid.strip()
        if not clean_bid or clean_bid in _RESERVED_PRIMARY_BRAINS:
            return
        ws_resolved = translate_workspace_path(
            raw_path=ws_path,
            central_workspace_root=central_workspace_root,
        )
        v_resolved = translate_workspace_path(
            raw_path=v_path,
            central_workspace_root=central_workspace_root,
        )
        if v_resolved == central_vault_resolved:
            return
        if not ws_resolved.is_dir() or not v_resolved.is_dir():
            return
        discovered[clean_bid] = {
            "brain_id": clean_bid,
            "workspace_path": ws_resolved,
            "vault_path": v_resolved,
            "workspace_kind": workspace_kind,
        }

    raw_dir = osGetenv("EXTRA_WORKSPACES_DIR", "").strip()
    if raw_dir:
        base_dir = pathPath(raw_dir).resolve()
        if base_dir.is_dir():
            try:
                for domain in sorted(base_dir.iterdir(), key=lambda p: p.name):
                    if not domain.is_dir() or domain.name.startswith("."):
                        continue
                    domain_resolved = domain.resolve()
                    if (domain_resolved / "00-AI-Orchestration").is_dir() or (domain_resolved / "07-Core-KMS" / "Role-Prompts").is_dir():
                        _register(
                            bid=domain_resolved.name,
                            ws_path=domain_resolved,
                            v_path=domain_resolved,
                            workspace_kind="domain_brain",
                        )
                        continue
                    found_brain = False
                    for child in sorted(domain_resolved.iterdir(), key=lambda p: p.name):
                        if child.is_dir() and not child.name.startswith("."):
                            if (child / "00-AI-Orchestration").is_dir() or (child / "07-Core-KMS" / "Role-Prompts").is_dir():
                                _register(
                                    bid=child.name,
                                    ws_path=domain_resolved,
                                    v_path=child.resolve(),
                                    workspace_kind="domain_brain",
                                )
                                found_brain = True
                    if not found_brain and (
                        (domain_resolved / ".git").exists()
                        or (domain_resolved / ".squad-workspace.yaml").is_file()
                    ):
                        _register(
                            bid=domain_resolved.name,
                            ws_path=domain_resolved,
                            v_path=domain_resolved,
                            workspace_kind="external_repo",
                        )
            except OSError as exc:
                if logger is not None:
                    logger.warning(f"DomainWorkspaceDiscovery : Failed scanning EXTRA_WORKSPACES_DIR '{raw_dir}': {exc}")

    raw_extra = osGetenv("EXTRA_WORKSPACES", "").strip()
    if raw_extra:
        for entry in _parse_extra_workspaces_env(raw_extra):
            if "=" in entry:
                bid_raw, path_raw = entry.split("=", 1)
                bid = bid_raw.strip()
                target = translate_workspace_path(
                    raw_path=pathPath(path_raw.strip()),
                    central_workspace_root=central_workspace_root,
                )
            else:
                target = translate_workspace_path(
                    raw_path=pathPath(entry),
                    central_workspace_root=central_workspace_root,
                )
                bid = target.name
            if bid and target.is_dir():
                v_path = _infer_domain_vault_path(workspace_path=target, brain_id=bid)
                is_brain = (v_path / "00-AI-Orchestration").is_dir() or (v_path / "07-Core-KMS" / "Role-Prompts").is_dir()
                kind = "domain_brain" if is_brain else "external_repo"
                _register(bid=bid, ws_path=target, v_path=v_path, workspace_kind=kind)

    cfg_candidates: typeList[pathPath] = [
        (central_vault_resolved / "09-RAG-Engine" / "workspaces.yaml").resolve()
    ]
    cfg_env = osGetenv("EXTRA_WORKSPACES_CONFIG", "").strip()
    if cfg_env:
        env_cfg_path = pathPath(cfg_env).resolve()
        if env_cfg_path not in cfg_candidates:
            cfg_candidates.append(env_cfg_path)

    for cfg_path in cfg_candidates:
        try:
            raw_text = cfg_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except OSError as exc:
            if logger is not None:
                logger.warning(f"DomainWorkspaceDiscovery : Failed reading '{cfg_path}': {exc}")
            continue

        try:
            data = yamlSafeLoad(raw_text) or {}
        except Exception as exc:
            if logger is not None:
                logger.warning(f"DomainWorkspaceDiscovery : Invalid YAML in '{cfg_path}': {exc}")
            continue

        entries = data.get("workspaces", []) if type(data) is dict else []
        if type(entries) is dict:
            entries = [{"brain_id": bid, **info} for bid, info in entries.items() if type(info) is dict]
        if type(entries) is not list:
            continue

        for item in entries:
            if type(item) is not dict:
                continue
            bid = str(item.get("brain_id", "")).strip()
            ws_str = str(item.get("workspace_path", "")).strip()
            v_str = str(item.get("vault_path", "")).strip() if item.get("vault_path") else ""
            if not bid or not ws_str:
                continue
            ws_path = translate_workspace_path(
                raw_path=pathPath(ws_str),
                central_workspace_root=central_workspace_root,
            )
            if not ws_path.is_dir():
                continue
            v_path = (
                translate_workspace_path(
                    raw_path=pathPath(v_str),
                    central_workspace_root=central_workspace_root,
                )
                if v_str
                else _infer_domain_vault_path(workspace_path=ws_path, brain_id=bid)
            )
            is_brain = (v_path / "00-AI-Orchestration").is_dir() or (v_path / "07-Core-KMS" / "Role-Prompts").is_dir()
            kind = str(item.get("workspace_kind") or ("domain_brain" if is_brain else "external_repo"))
            _register(bid=bid, ws_path=ws_path, v_path=v_path, workspace_kind=kind)

    return list(discovered.values())


# -----------------------------------------------------------------------------------------------


def is_valid_domain_workspace(
    *,
    candidate: pathPath,
    central_vault_root: pathPath,
    central_workspace_root: pathPath,
    domain_workspace_root: typeOptional[pathPath] = None,
    logger: typeOptional[typeAny] = None,
) -> bool:
    """Validates that candidate is an existing non-root, non-system domain workspace directory."""
    candidate = translate_workspace_path(
        raw_path=candidate,
        central_workspace_root=central_workspace_root,
    )
    if candidate in _BLOCKED_WORKSPACE_ROOTS or candidate == candidate.parent:
        return False
    for blocked in (
        pathPath("/etc"),
        pathPath("/private/etc"),
        pathPath("/System"),
        pathPath("/usr"),
        pathPath("/bin"),
        pathPath("/sbin"),
    ):
        if candidate == blocked or blocked in candidate.parents:
            return False
    if not candidate.is_dir():
        return False
    if candidate == central_workspace_root:
        return True
    if domain_workspace_root is not None and candidate == domain_workspace_root.resolve():
        return True

    registered = discover_registered_domain_workspaces(
        central_vault_root=central_vault_root,
        central_workspace_root=central_workspace_root,
        logger=logger,
    )
    if registered:
        for entry in registered:
            ws_p = entry["workspace_path"].resolve()
            v_p = entry["vault_path"].resolve()
            if candidate == ws_p or candidate == v_p:
                return True
        extra_dir_raw = osGetenv("EXTRA_WORKSPACES_DIR", "").strip()
        if extra_dir_raw:
            extra_dir = pathPath(extra_dir_raw).resolve()
            if extra_dir in candidate.parents and candidate != extra_dir:
                return True
        if (candidate / "standalone.yaml").is_file() and (candidate / "AGENTS.md").is_file():
            return True
        return False

    if candidate == pathPath.home().resolve():
        return False
    return True


# -----------------------------------------------------------------------------------------------


def validate_mutation_target(
    *,
    path_arg: str,
    active_workspace_root: pathPath,
    current_task_context: typeOptional[typeDict[str, typeAny]],
    domain_workspace_root: typeOptional[pathPath],
    worktree_sandbox_mode: bool,
    max_mutated_files: int,
    mutated_files: typeSet[str],
    logger: typeOptional[typeAny] = None,
    caller_file: str = __file__,
) -> typeTuple[typeOptional[pathPath], str]:
    """Validates path containment, symlink safety, protected filenames, and Complexity Gate bounds."""
    cleaned_rel = (path_arg or "").strip()
    if not cleaned_rel:
        return None, "Error: Non-empty relative file 'path' is required."

    ctx = current_task_context or {}
    raw_target_ws = ctx.get("target_workspace_path")
    if isinstance(raw_target_ws, str) and raw_target_ws.strip():
        central_vault_root, central_workspace_root = resolve_vault_and_workspace(caller_file)
        candidate_ws = translate_workspace_path(
            raw_path=pathPath(raw_target_ws.strip()),
            central_workspace_root=central_workspace_root.resolve(),
        )
        if not is_valid_domain_workspace(
            candidate=candidate_ws,
            central_vault_root=central_vault_root.resolve(),
            central_workspace_root=central_workspace_root.resolve(),
            domain_workspace_root=domain_workspace_root,
            logger=logger,
        ):
            return (
                None,
                f"Error: Fail-Fast Workspace Guard — target_workspace_path '{raw_target_ws}' is invalid or unregistered; refusing to mutate central workspace.",
            )

    lexical_target = active_workspace_root / cleaned_rel
    if worktree_sandbox_mode and lexical_target.is_symlink():
        return None, f"Error: Refusing to modify symlink '{cleaned_rel}' in worktree sandbox mode."

    file_path = lexical_target.resolve()
    try:
        rel_norm = str(file_path.relative_to(active_workspace_root))
    except ValueError:
        return None, f"Error: Access denied. Path {cleaned_rel} is outside the workspace root."

    if ".git" in file_path.parts:
        return None, f"Error: Access denied. Modifying Git metadata ('{cleaned_rel}') is prohibited."

    if worktree_sandbox_mode and file_path.name.lower() in _PROTECTED_SANDBOX_FILENAMES:
        return (
            None,
            f"Error: File '{file_path.name}' is protected and cannot be modified in worktree sandbox mode.",
        )

    if (
        max_mutated_files > 0
        and rel_norm not in mutated_files
        and len(mutated_files) >= max_mutated_files
    ):
        return (
            None,
            f"Error: Complexity Gate exceeded (max {max_mutated_files} mutated file(s) per run; "
            f"already modified: {sorted(mutated_files)}).",
        )

    return file_path, rel_norm


# -----------------------------------------------------------------------------------------------


def write_atomic_synced(*, file_path: pathPath, content: str, logger: typeOptional[typeAny] = None) -> None:
    """Atomically persists file contents via .tmp write + fsync + Path.replace with guaranteed cleanup."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = file_path.parent / f".{file_path.name}.squad.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            osFsync(handle.fileno())
        tmp_path.replace(file_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError as cleanup_err:
            if logger is not None:
                logger.warning(f"WorkspacePersistence : Failed removing temporary file '{tmp_path}': {cleanup_err}")
        raise
