#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Workspace root discovery, go.work and .cargo/config.toml local-first registration, brain name
resolution, and isolated sandbox/domain service registration helpers for the microservice scaffolder.

DATA FLOW:
1. Resolves active core or external domain workspace boundaries dynamically.
2. Registers newly scaffolded Go modules in go.work and Rust library crates in .cargo/config.toml.
3. Appends capability ports, inventory entries, and service-registry entries for sandbox/domain brains.

KEY PARAMETERS:
- workspace_root: Resolved workspace root directory.
- target_dir: Destination microservice repository directory.
- brain_dir: Target Obsidian brain vault directory.
"""

from json import dumps as jsonDumps, loads as jsonLoads
from os import environ as osEnviron
from os.path import relpath as osPathRelpath
from pathlib import Path as pathPath
from re import DOTALL as reDotAll, findall as reFindall, search as reSearch, sub as reSub
from subprocess import run as subprocessRun
from typing import Any as typeAny, List as typeList, Optional as typeOptional, Set as typeSet
from yaml import safe_dump as yamlSafeDump, safe_load as yamlSafeLoad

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


def _is_accessible_dir(candidate: pathPath) -> bool:
    """Returns True when candidate is a stat-accessible directory."""
    try:
        return candidate.is_dir()
    except OSError:
        return False


# -----------------------------------------------------------------------------------------------


def _is_valid_workspace(candidate: pathPath) -> bool:
    """Returns True when candidate holds microservice-toolbox and fleet/workspace markers."""
    try:
        if not (candidate / "microservice-toolbox" / "python").is_dir():
            return False
        return (
            (candidate / "docker-deployment" / "modes" / "local" / "config" / "native.yaml").is_file()
            or (candidate / "obsidian-brain" / "05-Fleet-Operation").is_dir()
            or (candidate / "go.work").is_file()
        )
    except OSError:
        return False


# -----------------------------------------------------------------------------------------------


def resolve_workspace_root() -> pathPath:
    """Resolves the active workspace root dynamically without hardcoded folder names."""
    core_root_env = osEnviron.get("BASTIEN_CORE_ROOT", "").strip()
    if core_root_env:
        env_candidate = pathPath(core_root_env).expanduser().resolve()
        if _is_valid_workspace(env_candidate):
            return env_candidate

    current = pathPath(__file__).resolve()
    ancestors = [current] + list(current.parents)

    for parent in ancestors:
        if _is_valid_workspace(parent):
            return parent

    for parent in ancestors:
        try:
            subdirs = list(parent.iterdir())
        except OSError:
            continue
        for s in subdirs:
            if _is_accessible_dir(s) and _is_valid_workspace(s):
                return s

    for parent in ancestors:
        try:
            if any(parent.glob("*.code-workspace")):
                return parent
        except OSError:
            continue

    return pathPath.cwd()


# -----------------------------------------------------------------------------------------------


def _is_core_workspace(target_dir: pathPath, workspace_root: pathPath) -> bool:
    """Returns True when target_dir resides inside the local core Bastien-Antigravity workspace."""
    if _is_accessible_dir(pathPath("/workspace/microservice-toolbox")) and str(target_dir).startswith("/app"):
        return True
    return (
        _is_accessible_dir(workspace_root / "microservice-toolbox")
        and target_dir.resolve().is_relative_to(workspace_root.resolve())
    )


# -----------------------------------------------------------------------------------------------


def _register_in_go_work(workspace_root: pathPath, target_dir: pathPath) -> None:
    """Ensures a newly scaffolded Go microservice is registered in the workspace go.work file."""
    go_work_path = workspace_root / "go.work"
    if not go_work_path.is_file():
        return

    try:
        rel_path = target_dir.resolve().relative_to(workspace_root.resolve()).as_posix()
        entry = f"./{rel_path}"
        content = go_work_path.read_text(encoding="utf-8")
        if entry in content:
            return

        if "use (" in content:
            lines = content.splitlines()
            new_lines = []
            inserted = False
            for line in lines:
                if line.strip() == ")" and not inserted:
                    new_lines.append(f"\t{entry}")
                    inserted = True
                new_lines.append(line)
            if inserted:
                go_work_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
                _get_logger().info(f"Scaffolder : 🔗 Registered in {go_work_path.name}: {entry}")
    except Exception as e:
        _get_logger().warning(f"Scaffolder : Could not register in go.work: {e}")


# -----------------------------------------------------------------------------------------------


def _discover_rust_library_crates(workspace_root: pathPath) -> typeList[str]:
    """Scans workspace_root for local Rust library crates (Cargo.toml + src/lib.rs)."""
    ignored_dirs = {".git", ".cargo", ".venv", "venv", "target", "node_modules", "04-Rapid-Prototyping"}
    crates: typeList[str] = []
    seen: typeSet[str] = set()
    resolved_ws = workspace_root.resolve()
    try:
        repos = sorted(resolved_ws.iterdir())
    except OSError:
        return crates

    for repo in repos:
        if not repo.is_dir() or repo.name.startswith(".") or repo.name in ignored_dirs:
            continue
        for pat in ("Cargo.toml", "rust/Cargo.toml", "*/rust/Cargo.toml"):
            for cargo_toml in sorted(repo.glob(pat)):
                crate_dir = cargo_toml.parent
                if (crate_dir / "src" / "lib.rs").is_file():
                    rel_posix = crate_dir.resolve().relative_to(resolved_ws).as_posix()
                    if rel_posix not in seen:
                        seen.add(rel_posix)
                        crates.append(rel_posix)
    return crates


# -----------------------------------------------------------------------------------------------


def _register_in_cargo_config(workspace_root: pathPath, target_dir: pathPath) -> None:
    """Registers local Rust library crates in workspace_root / '.cargo' / 'config.toml'."""
    cargo_config_path = workspace_root / ".cargo" / "config.toml"
    discovered = _discover_rust_library_crates(workspace_root)

    try:
        resolved_target = target_dir.resolve()
        resolved_ws = workspace_root.resolve()
        if (
            resolved_target.is_relative_to(resolved_ws)
            and (resolved_target / "Cargo.toml").is_file()
            and (resolved_target / "src" / "lib.rs").is_file()
        ):
            target_rel = resolved_target.relative_to(resolved_ws).as_posix()
            if target_rel not in discovered:
                discovered.append(target_rel)
    except (OSError, ValueError) as exc:
        _get_logger().warning(f"Scaffolder : Skipping target crate path resolution for .cargo/config.toml: {exc}")

    existing_paths: typeList[str] = []
    existing_content = ""
    config_exists = False
    try:
        existing_content = cargo_config_path.read_text(encoding="utf-8")
        config_exists = True
        paths_match = reSearch(r"(?m)^\s*paths\s*=\s*\[(.*?)\]", existing_content, flags=reDotAll)
        if paths_match:
            existing_paths = reFindall(r'["\']([^"\']+)["\']', paths_match.group(1))
    except FileNotFoundError:
        if not discovered:
            return
    except Exception as e:
        _get_logger().warning(f"Scaffolder : Could not read .cargo/config.toml: {e}")
        return

    merged_paths: typeList[str] = []
    normalized_seen: typeSet[str] = set()
    for p in existing_paths + discovered:
        norm = p.lstrip("./")
        if norm not in normalized_seen:
            normalized_seen.add(norm)
            merged_paths.append(p)

    if config_exists and len(merged_paths) == len(existing_paths):
        return

    paths_block = "paths = [\n" + "".join(f'    "{p}",\n' for p in merged_paths) + "]"
    try:
        if config_exists and reSearch(r"(?m)^\s*paths\s*=\s*\[.*?\]", existing_content, flags=reDotAll):
            updated_content = reSub(
                r"(?m)^\s*paths\s*=\s*\[.*?\]",
                paths_block,
                existing_content,
                count=1,
                flags=reDotAll,
            )
        else:
            header = (
                "# =============================================================================\n"
                "# ESSENTIAL PROCESS: Workspace-level Cargo local dependency override configuration (Rust equivalent of go.work).\n"
                "#\n"
                "# DATA FLOW:\n"
                "#   1. Discovered automatically by Cargo when compiling any crate inside the workspace.\n"
                "#   2. Overrides remote GitHub dependencies with local sibling crate source code.\n"
                "#   3. Ignored automatically in standalone CI / Docker builds where this workspace root file is absent.\n"
                "#\n"
                "# KEY PARAMETERS:\n"
                "#   - paths: Workspace-relative paths to local Rust library crates.\n"
                "# =============================================================================\n\n"
            )
            updated_content = (existing_content.rstrip() + "\n\n" + paths_block + "\n") if existing_content.strip() else (header + paths_block + "\n")

        cargo_config_path.parent.mkdir(parents=True, exist_ok=True)
        cargo_config_path.write_text(updated_content, encoding="utf-8")
        _get_logger().info(f"Scaffolder : 🔗 Registered local Rust crates in .cargo/config.toml ({len(merged_paths)} path(s))")
    except Exception as e:
        _get_logger().warning(f"Scaffolder : Could not update .cargo/config.toml: {e}")


# -----------------------------------------------------------------------------------------------


def _is_external_domain_workspace(brain_dir: pathPath, workspace_root: pathPath) -> bool:
    """Returns True when brain_dir is a domain vault inside an external domain workspace."""
    parent_yaml = brain_dir.parent / "standalone.yaml"
    return (
        parent_yaml.is_file()
        and not parent_yaml.is_symlink()
        and not _is_core_workspace(brain_dir, workspace_root)
    )


# -----------------------------------------------------------------------------------------------


def _resolve_brain_name(target_dir: pathPath, brain_name: typeOptional[str] = None) -> str:
    """Resolves the concrete target knowledge brain directory name for ServiceSpec.DocLink."""
    if brain_name:
        return brain_name
    if target_dir.parent.name == "06-Microservices":
        return target_dir.parent.parent.name
    parent_yaml = target_dir.parent / "standalone.yaml"
    if parent_yaml.is_file() and not parent_yaml.is_symlink():
        try:
            candidates = [
                d for d in target_dir.parent.iterdir()
                if d.is_dir() and (d / "06-Microservices").is_dir() and (d / "02-Business-BDD").is_dir()
            ]
        except OSError:
            candidates = []
        if len(candidates) == 1:
            return candidates[0].name
    return "obsidian-brain"


# -----------------------------------------------------------------------------------------------


def _to_pascal_case(name: str) -> str:
    """Converts a kebab/snake identifier into PascalCase."""
    return "".join(part.capitalize() for part in name.replace("_", "-").split("-") if part)


# -----------------------------------------------------------------------------------------------


def ensure_git_repo_initialized(target_dir: pathPath, dry_run: bool = False) -> None:
    """Initializes a Git repository on the canonical 'develop' branch when missing."""
    if dry_run or not target_dir.is_dir() or (target_dir / ".git").exists():
        return
    try:
        res = subprocessRun(
            ["git", "init", "-b", "develop"],
            cwd=str(target_dir),
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode != 0:
            subprocessRun(
                ["git", "init"],
                cwd=str(target_dir),
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            subprocessRun(
                ["git", "symbolic-ref", "HEAD", "refs/heads/develop"],
                cwd=str(target_dir),
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
        _get_logger().info(f"Scaffolder : 🌿 Initialized Git repository on branch 'develop' in {target_dir}")
    except Exception as exc:
        _get_logger().warning(f"Scaffolder : Could not initialize Git repository in {target_dir}: {exc}")


# -----------------------------------------------------------------------------------------------


def register_sandbox_service(
    brain_dir: pathPath,
    target_dir: pathPath,
    name: str,
    port: int,
    dry_run: bool = False,
    layer: str = "L3",
) -> None:
    """Registers a newly scaffolded microservice in sandbox/domain standalone.yaml and repo-control JSONs."""
    brain_standalone = brain_dir / "standalone.yaml"
    workspace_standalone = brain_dir.parent / "standalone.yaml"
    if brain_standalone.is_file() and not brain_standalone.is_symlink():
        standalone_path = brain_standalone
    elif workspace_standalone.is_file() and not workspace_standalone.is_symlink():
        standalone_path = workspace_standalone
    else:
        return
    try:
        raw_yaml = standalone_path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        return

    cap_name = name.replace("-", "_")
    env_port_key = f"{name.upper().replace('-', '_')}_PORT"

    if dry_run:
        _get_logger().info(f"Scaffolder : [DRY-RUN] Would register capability '{cap_name}' (port {port}) in {standalone_path}")
        return

    if f"    {cap_name}:" not in raw_yaml:
        cap_snippet = (
            f"    {cap_name}:\n"
            f"        ip: ${{HOST_IP:127.0.0.1}}\n"
            f"        port: \"${{{env_port_key}:{port}}}\"\n"
        )
        if "capabilities:\n" in raw_yaml:
            raw_yaml = raw_yaml.replace("capabilities:\n", f"capabilities:\n{cap_snippet}", 1)
        else:
            raw_yaml = raw_yaml.rstrip() + f"\n\ncapabilities:\n{cap_snippet}"
        standalone_path.write_text(raw_yaml, encoding="utf-8")
        _get_logger().info(f"Scaffolder : ✅ Registered capability '{cap_name}' (port {port}) in {standalone_path}")

    repo_ctrl = brain_dir / "05-Fleet-Operation" / "00-Repo-Control"
    inv_file = repo_ctrl / "inventory.json"
    try:
        inv_raw = inv_file.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError) as exc:
        _get_logger().info(f"Scaffolder : Sandbox inventory not updated ({exc})")
        inv_raw = ""

    if inv_raw:
        try:
            inv_data = jsonLoads(inv_raw)
            if inv_data.get("isolated_sandbox") or inv_data.get("domain_workspace"):
                repos = inv_data.setdefault("repositories", [])
                if not any(r.get("name") == name for r in repos):
                    try:
                        rel_raw = osPathRelpath(str(target_dir), str(brain_dir))
                        rel_p = rel_raw if rel_raw.startswith("..") else f"./{rel_raw}"
                    except ValueError:
                        rel_p = f"../{name}" if target_dir.parent == brain_dir.parent else f"./06-Microservices/{name}"
                    repos.append({
                        "name": name,
                        "path": rel_p,
                        "remote": f"https://github.com/Bastien-Antigravity/{name}.git",
                        "master_branch": "develop",
                        "layer": layer,
                        "repo_type": f"{layer.lower()}-microservice",
                    })
                    inv_file.write_text(jsonDumps(inv_data, indent=2) + "\n", encoding="utf-8")
        except Exception as e:
            _get_logger().warning(f"Scaffolder : Sandbox inventory update skipped: {e}")

    reg_file = repo_ctrl / "service-registry.json"
    try:
        reg_raw = reg_file.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError) as exc:
        _get_logger().info(f"Scaffolder : Sandbox service-registry not updated ({exc})")
        reg_raw = ""

    if reg_raw:
        try:
            reg_data = jsonLoads(reg_raw)
            services = reg_data.setdefault("services", [])
            if not any(s.get("name") == name for s in services):
                services.append({
                    "name": name,
                    "image": f"ghcr.io/bastien-antigravity/{name}",
                    "default_port": port,
                    "protocol": "REST",
                    "layer": layer,
                    "archetype": "Microservice",
                    "classification": f"{layer.lower()}_microservice",
                })
                reg_file.write_text(jsonDumps(reg_data, indent=2) + "\n", encoding="utf-8")
        except Exception as e:
            _get_logger().warning(f"Scaffolder : Sandbox service-registry update skipped: {e}")

    domain_compose = brain_dir.parent / "docker-compose.yaml"
    if target_dir.parent == brain_dir.parent and not domain_compose.is_symlink():
        try:
            compose_data = yamlSafeLoad(domain_compose.read_text(encoding="utf-8")) or {}
            if isinstance(compose_data, dict):
                services_map = compose_data.get("services")
                if not isinstance(services_map, dict):
                    services_map = {}
                    compose_data["services"] = services_map
                if name not in services_map:
                    services_map[name] = {
                        "build": {
                            "context": f"./{name}",
                            "dockerfile": "Dockerfile",
                        },
                        "image": f"ghcr.io/bastien-antigravity/{name}:${{TAG:-develop}}",
                        "container_name": name,
                        "restart": "unless-stopped",
                        "ports": [f"${{HOST_IP:-127.0.0.2}}:{port}:{port}"],
                        "volumes": [f"./standalone.yaml:/{name}/standalone.yaml:ro"],
                        "networks": ["teleremote-network"],
                    }
                    domain_compose.write_text(
                        yamlSafeDump(compose_data, sort_keys=False, default_flow_style=False),
                        encoding="utf-8",
                    )
                    _get_logger().info(f"Scaffolder : 🐳 Registered container service '{name}' in {domain_compose}")
        except FileNotFoundError:
            _get_logger().debug(f"Scaffolder : No external domain docker-compose.yaml at {domain_compose}")
        except Exception as exc:
            _get_logger().warning(f"Scaffolder : External domain docker-compose update skipped: {exc}")
