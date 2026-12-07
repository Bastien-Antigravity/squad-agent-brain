#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
MCP server registration, preflight/health audits, Python environment verification, and
background ecosystem service supervision extracted from start_squad.py.

DATA FLOW:
1. Configures MCP client settings for obsidian_rag SSE or mode-filtered filesystem fallback.
2. Runs preflight & brain health audits and parallel Git dirty-tree checks across fleet repos.
3. Verifies Python package dependencies and ensures web-interface & tele-remote daemons are up.

KEY PARAMETERS:
- vault_root_path: Path object for obsidian-brain vault root.
- script_dir: Path object for src/core directory.
- mode_choice: Active squad mode string ('1'-'4').
"""

from concurrent.futures import ThreadPoolExecutor as cfThreadPoolExecutor, as_completed as cfAsCompleted
from importlib.util import find_spec as importlibFindSpec
from json import dump as jsonDump, load as jsonLoad
from os import listdir as osListdir, makedirs as osMakedirs
from os.path import (
    abspath as osPathAbspath,
    basename as osPathBasename,
    dirname as osPathDirname,
    exists as osPathExists,
    expanduser as osPathExpanduser,
    isdir as osPathIsdir,
    join as osPathJoin,
    realpath as osPathRealpath,
)
from pathlib import Path as pathPath
from socket import create_connection as socketCreateConnection
from subprocess import DEVNULL as subprocessDevnull, Popen as subprocessPopen, run as subprocessRun
from sys import exit as sysExit, stdin as sysStdin
from typing import Any as typeAny, Callable as typeCallable

# -----------------------------------------------------------------------------------------------


def setup_mcp_impl(*, vault_root_path: pathPath, mode_choice: str, get_config_fn: typeCallable) -> None:
    """Configures MCP filesystem or obsidian_rag SSE servers across AI IDE/CLI JSON settings."""
    from microservice_toolbox.utils.mcp_ai_config import safe_load_and_repair_json

    vault_root = str(vault_root_path)
    rag_dir = osPathJoin(vault_root, "09-RAG-Engine")
    rag_main_script = osPathJoin(rag_dir, "main.py")
    rag_core_server = osPathJoin(rag_dir, "src", "core", "server.py")
    has_rag = osPathExists(rag_dir) and (osPathExists(rag_main_script) or osPathExists(rag_core_server))
    obsidian_rag_config = None
    mcp_args = None

    if has_rag:
        rag_addr = get_config_fn().get_listen_addr("rag_engine")
        rag_host, rag_port_str = rag_addr.split(":")
        rag_port = int(rag_port_str)

        is_running = False
        try:
            with socketCreateConnection((rag_host, rag_port), timeout=1.0):
                is_running = True
        except Exception:
            is_running = False

        if not is_running:
            print("\n" + "⚠️" * 30)
            print(f"⚠️  RAG ENGINE SERVER IS NOT RUNNING ON PORT {rag_port}!")
            print("=" * 60)
            print("Please start the RAG Engine server in another terminal via:")
            print("  cd 09-RAG-Engine && .venv/bin/python main.py server")
            print("\nFALLBACK ENFORCED: The launcher will use standard filesystem MCP instead.")
            print("=" * 60)
            print("⚠️" * 30 + "\n")
            has_rag = False

    if has_rag:
        mcp_url = f"http://{rag_host}:{rag_port}/sse"
        obsidian_rag_config = {
            "url": mcp_url,
            "serverURL": mcp_url,
        }
    else:
        global_excludes = {
            ".obsidian", ".git", ".gemini", ".codex", ".agents",
            "node_modules", "99-Humans", "quick-overview",
        }
        mode_excludes_map = {
            "1": {"01-Strategic-Nexus", "04-Rapid-Prototyping", "05-Fleet-Operation"},
            "2": {"01-Strategic-Nexus", "02-Business-BDD", "05-Fleet-Operation", "06-Microservices"},
            "3": {"01-Strategic-Nexus", "02-Business-BDD", "04-Rapid-Prototyping"},
            "4": set(),
        }

        current_excludes = mode_excludes_map.get(mode_choice, set())
        allowed_dirs = []
        vault_real_root = osPathRealpath(vault_root)

        try:
            for item in sorted(osListdir(vault_root)):
                if item in global_excludes or item in current_excludes or item.startswith("."):
                    continue
                item_path = osPathJoin(vault_root, item)
                if osPathIsdir(item_path):
                    resolved_item = osPathRealpath(item_path)
                    if resolved_item.startswith(vault_real_root + "/") or resolved_item == vault_real_root:
                        allowed_dirs.append(resolved_item)
        except Exception as e:
            print(f"⚠️ Warning: Could not scan vault_root for exclusions: {e}")

        mcp_args = ["-y", "@modelcontextprotocol/server-filesystem"] + allowed_dirs

    configs_to_update = [
        (osPathJoin(osPathExpanduser("~/.gemini"), "settings.json"), "Gemini Settings"),
        (osPathJoin(osPathExpanduser("~/.gemini/antigravity"), "mcp_config.json"), "Antigravity MCP Config"),
        (osPathJoin(osPathExpanduser("~/.gemini/antigravity-cli"), "mcp_config.json"), "Antigravity CLI MCP Config"),
        (osPathJoin(osPathExpanduser("~/.gemini/antigravity-cli"), "settings.json"), "Antigravity CLI Settings"),
        (osPathJoin(osPathExpanduser("~/.gemini/antigravity-ide"), "mcp_config.json"), "Antigravity IDE MCP Config"),
        (osPathJoin(osPathExpanduser("~/.gemini/antigravity-ide"), "settings.json"), "Antigravity IDE Settings"),
        (osPathJoin(osPathExpanduser("~/.gemini/config"), "mcp_config.json"), "Shared MCP Config"),
        (osPathJoin(osPathExpanduser("~/.gemini-cli"), "mcp_config.json"), "Gemini CLI MCP Config"),
    ]

    for config_file, label in configs_to_update:
        config_dir = osPathDirname(config_file)
        if not osPathExists(config_dir):
            try:
                osMakedirs(config_dir, exist_ok=True)
            except Exception:
                continue

        settings = safe_load_and_repair_json(config_file, label)
        if "mcpServers" not in settings:
            settings["mcpServers"] = {}

        settings["mcpServers"].pop("workspace_code_editor", None)

        if has_rag:
            settings["mcpServers"]["obsidian_rag"] = obsidian_rag_config
            settings["mcpServers"].pop("obsidian_vault", None)
        else:
            settings["mcpServers"]["obsidian_vault"] = {
                "command": "npx",
                "args": mcp_args,
            }
            settings["mcpServers"].pop("obsidian_rag", None)

        try:
            with open(config_file, "w", encoding="utf-8") as f:
                jsonDump(settings, f, indent=2)
            print(f"✅ {label} configured successfully.")
        except Exception as e:
            print(f"⚠️ Warning: Could not write {label}: {e}")


# -----------------------------------------------------------------------------------------------


def run_preflight_impl(*, vault_root_path: pathPath, script_dir: pathPath, get_vault_python_fn: typeCallable) -> bool:
    """Runs the preflight and brain-health governance audit scripts before session startup."""
    workspace_root = str(vault_root_path.parent)
    governance_scripts = [
        (
            "preflight_check.py",
            [
                osPathJoin(script_dir.parent, "auditing", "preflight_check.py"),
                osPathJoin(script_dir, "Preflight-Check.py"),
                osPathJoin(workspace_root, "core-kms-brain", "Scripts", "Preflight-Check.py"),
            ],
        ),
        (
            "brain_health_audit.py",
            [
                osPathJoin(script_dir.parent, "auditing", "brain_health_audit.py"),
                osPathJoin(script_dir, "Brain-Health-Audit.py"),
                osPathJoin(workspace_root, "core-kms-brain", "Scripts", "Brain-Health-Audit.py"),
            ],
        ),
    ]
    all_clean = True

    for name, paths in governance_scripts:
        target = None
        for path in paths:
            if osPathExists(path):
                target = path
                break

        if target:
            print(f"📡 Executing Governance Audit: {osPathBasename(target)}...")
            result = subprocessRun([get_vault_python_fn(), target])
            if result.returncode != 0:
                print(f"❌ Governance audit failed: {osPathBasename(target)} returned {result.returncode}.")
                all_clean = False
        else:
            print(f"⚠️ Governance audit skipped: {name} not found.")

    return all_clean


# -----------------------------------------------------------------------------------------------


def check_single_repo(repo_info: typeAny, exclusions: typeAny, logger: typeAny) -> typeAny:
    """Worker function for parallel git status checks."""
    repo_name = repo_info["name"]
    repo_path = repo_info["path"]
    is_vault = repo_info["is_vault"]

    try:
        result = subprocessRun(
            ["git", "status", "--porcelain"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            check=True,
        )
        uncommitted = []
        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            status_path = line[3:].strip()
            if " -> " in status_path:
                status_path = status_path.split(" -> ", 1)[1].strip()
            if is_vault:
                if status_path.endswith(".md"):
                    if any(x in status_path for x in exclusions):
                        continue
                    uncommitted.append(status_path)
            else:
                if not any(x in status_path for x in exclusions):
                    uncommitted.append(status_path)

        if uncommitted:
            return (repo_name, len(uncommitted))
    except Exception as exc:
        logger.debug(f"SquadAgent : Git status check skipped for {repo_name}: {exc}")
    return None


# -----------------------------------------------------------------------------------------------


def check_session_health_impl(*, vault_root_path: pathPath, mode_choice: str, logger: typeAny) -> None:
    """Checks for uncommitted changes across the fleet and enforces mode-specific guardrails."""
    workspace_root = str(vault_root_path.parent)
    vault_root = str(vault_root_path)
    inventory_path = osPathJoin(vault_root, "05-Fleet-Operation", "00-Repo-Control", "inventory.json")

    repos_to_check = []
    try:
        with open(inventory_path, "r", encoding="utf-8") as f:
            data = jsonLoad(f)
            repositories = data.get("repositories", [])
            for repo in repositories:
                repo_path_rel = repo.get("path")
                repo_abs_path = osPathAbspath(osPathJoin(workspace_root, repo_path_rel))
                if osPathExists(repo_abs_path) and osPathExists(osPathJoin(repo_abs_path, ".git")):
                    repos_to_check.append({
                        "name": repo.get("name"),
                        "path": repo_abs_path,
                        "is_vault": (repo.get("name") == "obsidian-brain" or repo_abs_path == vault_root),
                    })
    except FileNotFoundError:
        logger.debug(f"Inventory not found at {inventory_path}; defaulting to vault-only check.")
    except Exception as e:
        print(f"⚠️ Warning: Failed to load inventory.json: {e}")

    if not repos_to_check:
        repos_to_check.append({
            "name": "obsidian-brain",
            "path": vault_root,
            "is_vault": True,
        })

    exclusions = [".git", ".obsidian", ".gemini", ".codex", ".agents", "Templates", "MODE-MANUAL.md"]
    print(f"📡 Auditing Fleet Health ({len(repos_to_check)} repositories)...")
    dirty_repos_info = []

    with cfThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(check_single_repo, repo, exclusions, logger) for repo in repos_to_check]
        for future in cfAsCompleted(futures):
            res = future.result()
            if res:
                dirty_repos_info.append(res)

    if dirty_repos_info:
        if mode_choice == "3":
            print("\n" + "🛑" * 30)
            print("🛑 CRITICAL GOVERNANCE VIOLATION: UNCLOSED MISSION DETECTED")
            print("=" * 60)
            print("The following repositories have uncommitted changes:")
            for repo_name, count in dirty_repos_info:
                print(f"  - {repo_name} ({count} file(s) dirty)")
            print("\nIn Mode 3 (Fleet-Commander), startup is STRICTLY BLOCKED to prevent multi-repository drift.")
            print(f"Please run 'python3 ./{osPathBasename(vault_root)}/08-Squad-Agent/close_mission.py' to verify and sign-off.")
            print("=" * 60)
            print("🛑" * 30 + "\n")
            sysExit(1)

        elif mode_choice == "1":
            print("\n" + "⚠️" * 30)
            print("⚠️  GOVERNANCE ALERT: UNCLOSED MISSION DETECTED")
            print("=" * 60)
            print("The following repositories have uncommitted changes:")
            for repo_name, count in dirty_repos_info:
                print(f"  - {repo_name} ({count} file(s) dirty)")
            print("\nMode 1 (Spec-First) REQUIRES a clean state for architectural integrity.")
            print(f"Mandate: Run 'python3 ./{osPathBasename(vault_root)}/08-Squad-Agent/close_mission.py' or stash changes.")
            print("=" * 60)
            print("⚠️" * 30 + "\n")

            if not sysStdin.isatty():
                print("📡 Non-interactive environment detected. Skipping interactive block.")
            else:
                confirm = input("Ignore and start session anyway? (NOT RECOMMENDED) [y/N]: ").lower().strip()
                if confirm != "y":
                    print("👋 Session aborted. Please secure your work before proceeding in Mode 1.")
                    sysExit(0)

        elif mode_choice == "2":
            print("\n💡 NOTE: The following repositories have uncommitted changes from a previous session:")
            for repo_name, count in dirty_repos_info:
                print(f"  - {repo_name} ({count} file(s) dirty)")
            print("")


# -----------------------------------------------------------------------------------------------


def check_rag_attached_impl(*, vault_root_path: pathPath) -> bool:
    """Returns True if the 09-RAG-Engine exists and a valid server entrypoint is available."""
    vault_root = str(vault_root_path)
    rag_dir = osPathJoin(vault_root, "09-RAG-Engine")
    rag_main_script = osPathJoin(rag_dir, "main.py")
    rag_core_server = osPathJoin(rag_dir, "src", "core", "server.py")
    return osPathExists(rag_dir) and (osPathExists(rag_main_script) or osPathExists(rag_core_server))


# -----------------------------------------------------------------------------------------------


def check_environment_impl(*, get_vault_python_fn: typeCallable) -> bool:
    """Verifies that required Python packages are installed, attempting repair if missing."""
    required_packages = ["yaml", "markdown", "dotenv"]
    missing = []

    for pkg in required_packages:
        if importlibFindSpec(pkg) is None:
            if pkg == "yaml" and importlibFindSpec("yaml") is not None:
                continue
            if pkg == "dotenv" and importlibFindSpec("dotenv") is not None:
                continue
            missing.append(pkg)

    if missing:
        print(f"⚠️ Warning: Missing required Python packages: {', '.join(missing)}")
        print(f"📡 Attempting auto-install into {get_vault_python_fn()}...")
        try:
            pip_cmd = [get_vault_python_fn(), "-m", "pip", "install"] + missing
            subprocessRun(pip_cmd, check=True)
            print("✅ Environment repaired successfully.")
            return True
        except Exception as e:
            print(f"❌ Error: Could not auto-repair environment: {e}")
            return False
    return True


# -----------------------------------------------------------------------------------------------


def ensure_background_services_impl(
    *,
    vault_root: str,
    get_config_fn: typeCallable,
    log_session_event_fn: typeCallable,
    logger: typeAny,
) -> None:
    """Ensures web-interface and tele-remote daemons are running using fail-fast config addresses."""
    workspace_root_path = pathPath(vault_root).parent
    config = get_config_fn()

    web_addr = config.get_listen_addr("web_interface")
    if not web_addr or ":" not in web_addr:
        logger.critical("Fatal: capabilities.web_interface.port is unresolvable from configuration (fail-fast violation).")
        raise RuntimeError("Fail-fast: Unresolvable capabilities.web_interface address in ecosystem config")
    web_host, web_port_str = web_addr.split(":", 1)
    web_port = int(web_port_str)

    web_running = False
    try:
        with socketCreateConnection((web_host, web_port), timeout=0.5):
            web_running = True
    except Exception:
        web_running = False

    if not web_running:
        web_dir = workspace_root_path / "web-interface"
        web_bin = web_dir / "web-interface"
        if web_bin.exists():
            logger.info(f"🚀 Launching Web Interface (MFE Portal) on port {web_port} in background...")
            log_session_event_fn("Launching Web Interface in background.")
            try:
                subprocessPopen(
                    [str(web_bin)],
                    cwd=str(web_dir),
                    stdout=subprocessDevnull,
                    stderr=subprocessDevnull,
                )
            except Exception as e:
                logger.error(f"Failed to launch Web Interface: {e}")
        else:
            logger.warning(f"Web Interface binary not found at {web_bin}")
    else:
        logger.info(f"✅ Web Interface (MFE Portal) is already running on port {web_port}.")

    tele_addr = config.get_listen_addr("tele_remote")
    if not tele_addr or ":" not in tele_addr:
        logger.critical("Fatal: capabilities.tele_remote.port is unresolvable from configuration (fail-fast violation).")
        raise RuntimeError("Fail-fast: Unresolvable capabilities.tele_remote address in ecosystem config")
    tele_host, tele_port_str = tele_addr.split(":", 1)
    tele_port = int(tele_port_str)

    tele_running = False
    try:
        with socketCreateConnection((tele_host, tele_port), timeout=0.5):
            tele_running = True
    except Exception:
        tele_running = False

    if not tele_running:
        tele_dir = workspace_root_path / "tele-remote"
        tele_bin = tele_dir / "bin" / "tele-remote"
        if tele_bin.exists():
            logger.info(f"🚀 Launching Tele-Remote (Telegram gateway) on port {tele_port} in background...")
            log_session_event_fn("Launching Tele-Remote in background.")
            try:
                subprocessPopen(
                    [str(tele_bin)],
                    cwd=str(tele_dir),
                    stdout=subprocessDevnull,
                    stderr=subprocessDevnull,
                )
            except Exception as e:
                logger.error(f"Failed to launch Tele-Remote: {e}")
        else:
            logger.warning(f"Tele-Remote binary not found at {tele_bin}")
    else:
        logger.info(f"✅ Tele-Remote is already running on port {tele_port}.")
