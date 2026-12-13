#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Mission Sign-off Ritual and Governance Gate for Bastien-Antigravity.
Finalizes active AI sessions by verifying Git branch status, dirty working trees,
uncommitted files, and knowledge base documentation sovereignty before delegating
all commit/push synchronization strictly to FleetCommander (zero raw git push).

DATA FLOW:
1. Identifies active mode and fleet repositories.
2. Inspects git status and uncommitted changes across repositories.
3. Validates frontmatter and documentation tags via Sovereignty engine.
4. Delegates topological commit/lockfile/push synchronization to FleetCommander.

KEY PARAMETERS:
- workspace_root: Parent workspace containing the microservice repositories.
- vault_root: obsidian-brain repository root.
"""

from argparse import ArgumentParser as argArgumentParser
from datetime import datetime as dtDateTime, timedelta as dtTimedelta, timezone as dtTimezone
from pathlib import Path as pathPath
from subprocess import run as subprocessRun
from sys import exit as sysExit, path as sysPath

try:
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice
except ImportError:
    for parent in pathPath(__file__).resolve().parents:
        toolbox_py = parent / "microservice-toolbox" / "python"
        if toolbox_py.exists():
            sysPath.insert(0, str(toolbox_py))
            break
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice

bootstrap_microservice(__file__, app_name="squad_agent_close_mission")

from lib.orchestration_lib import (
    get_active_mode,
    get_fleet_repositories,
    get_logger,
    resolve_vault_and_workspace,
    setup_terminal,
)
from lib.sovereignty import Sovereignty
from src.fleet.fleet_commander import FleetCommander

logger = get_logger("CloseMission")
setup_terminal()

# -----------------------------------------------------------------------------------------------


def get_current_branch(repo_path: pathPath) -> str:
    try:
        result = subprocessRun(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_path, capture_output=True, text=True, check=True
        )
        return result.stdout.strip()
    except Exception:
        return ""

# -----------------------------------------------------------------------------

def confirm_step(prompt: str) -> bool:
    choice = input(f"   ❓ {prompt} [y/N]: ").strip().lower()
    return choice == 'y'

# -----------------------------------------------------------------------------

def main():
    parser = argArgumentParser(description="Mission Sign-off Ritual and FleetCommander Governance Gate")
    parser.add_argument("--dry-run", action="store_true", help="Run FleetCommander sync in dry-run mode without mutating git history")
    parser.add_argument("--no-push", action="store_true", help="Complete sovereignty gate without triggering FleetCommander push")
    args = parser.parse_args()

    logger.info("═"*60)
    logger.info("🎭 BASTIEN-ANTIGRAVITY: MISSION SIGN-OFF RITUAL")
    logger.info("═"*60)
    
    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    
    active_mode = get_active_mode(vault_root)
    logger.info(f"📡 Active Mode Detected: Mode {active_mode}")
    
    EXCLUSIONS = [".git", ".obsidian", ".gemini", "Templates", "MODE-MANUAL.md"]
    engine = Sovereignty(workspace_root=workspace_root)
    
    repositories = get_fleet_repositories(vault_root)
    repos_to_check = []
    
    has_vault_in_inventory = False
    for repo in repositories:
        repo_name = repo.get("name")
        repo_path_rel = repo.get("path")
        repo_abs_path = (workspace_root / repo_path_rel).resolve()
        if repo_abs_path.exists() and (repo_abs_path / ".git").exists():
            is_vault = (repo_name == vault_root.name or repo_abs_path.resolve() == vault_root.resolve())
            if is_vault:
                has_vault_in_inventory = True
            repos_to_check.append({
                "name": repo_name,
                "path": repo_abs_path,
                "is_vault": is_vault
            })
            
    if not has_vault_in_inventory and vault_root.exists():
        repos_to_check.insert(0, {
            "name": vault_root.name,
            "path": vault_root.resolve(),
            "is_vault": True
        })
        
    dirty_repos = []
    all_hot_files = []
    
    for repo in repos_to_check:
        repo_name = repo["name"]
        repo_path = repo["path"]
        is_dirty = False
        repo_hot_files = []
        session_state_modified = False
        
        try:
            result = subprocessRun(
                ["git", "status", "--porcelain"], 
                cwd=repo_path, capture_output=True, text=True, check=True
            )
            status_lines = [line for line in result.stdout.splitlines() if line.strip()]
            if status_lines:
                is_dirty = True
                for line in status_lines:
                    status_path = line[3:].strip()
                    if "AI-Session-State.md" in status_path:
                        session_state_modified = True
                    if status_path.endswith(".md"):
                        if any(x in status_path for x in EXCLUSIONS):
                            continue
                        full_path = repo_path / status_path
                        if full_path.exists() and not engine.is_ignored_by_firewall(full_path):
                            repo_hot_files.append(full_path)
        except Exception:
            hot_threshold = dtDateTime.now(dtTimezone.utc) - dtTimedelta(hours=2)
            for path in repo_path.rglob("*.md"):
                if any(x in path.parts for x in EXCLUSIONS):
                    continue
                if engine.is_ignored_by_firewall(path):
                    continue
                try:
                    mtime = dtDateTime.fromtimestamp(path.stat().st_mtime, tz=dtTimezone.utc)
                    if mtime > hot_threshold:
                        is_dirty = True
                        repo_hot_files.append(path)
                        if "AI-Session-State.md" in path.name:
                            session_state_modified = True
                except Exception:
                    pass
                    
        if is_dirty:
            dirty_repos.append(repo)
            logger.info(f"📡 Repo '{repo_name}' is dirty. Auditing...")
            if not session_state_modified:
                engine.log_error(f"[{repo_name}] Dirty repository lacks updates to its local AI-Session-State.md.")
            for path in repo_hot_files:
                engine.auto_fix_file(path)
                engine.audit_file(path)
                all_hot_files.append(path)
                
    if not dirty_repos:
        logger.info("✨ Fleet is Clean: No uncommitted session work detected in any repository.")
        return
        
    report = engine.get_report()
    state_ok = True
    for err in engine.errors:
        if "AI-Session-State.md" in err:
            state_ok = False
            
    logger.info("─"*60)
    logger.info("📊 SOVEREIGNTY GATE STATUS")
    logger.info("─"*60)
    
    metadata_icon = "✅" if report["success"] else "❌"
    state_icon = "✅" if state_ok else "❌"
    logger.info(f"  {metadata_icon} METADATA  : {'PASSED' if report['success'] else 'VIOLATED'}")
    logger.info(f"  {state_icon} STATE LOG : {'SYNCED' if state_ok else 'MISSING'}")
    
    if report["file_errors"] or report["file_warnings"]:
        logger.warning("📂 DETAILED AUDIT REPORT:")
        for file_path, errors in report["file_errors"].items():
            logger.error(f"  ❌ {pathPath(file_path).name}")
            for err in errors:
                logger.error(f"     - {err}")
        for file_path, warnings in report["file_warnings"].items():
            logger.warning(f"  ⚠️  {pathPath(file_path).name}")
            for warn in warnings:
                logger.warning(f"     - {warn}")

    if report["success"] and state_ok:
        logger.info("✨ VERDICT: MISSION ACCOMPLISHED")
        mission_id = dtDateTime.now(dtTimezone.utc).strftime("M-%Y%m%d-%H%M")
        logger.info("📜 SESSION SIGN-OFF SEAL:")
        logger.info("   " + "─"*40)
        logger.info(f"   Mission-ID : {mission_id}")
        logger.info(f"   Status     : SEALED-AND-SYNCED")
        logger.info(f"   Taxonomy   : Trinity-Compliant")
        logger.info("   " + "─"*40)

        if args.no_push:
            logger.info("➡️  Skipping FleetCommander synchronization (--no-push).")
        else:
            # 5. TOPOLOGICAL GIT RITUAL VIA FLEETCOMMANDER (Zero raw git push)
            logger.info("🚀 Delegating Fleet Synchronization Ritual to FleetCommander (topological Tier 0 -> Tier 4)...")
            commit_msg = f"chore: mission sign-off {mission_id}"
            if args.dry_run or confirm_step(f"Run FleetCommander topological push across {len(dirty_repos)} dirty repo(s) with message '{commit_msg}'?"):
                commander = FleetCommander(
                    str(workspace_root),
                    dry_run=args.dry_run,
                    is_fleet=True,
                    commit_msg=commit_msg,
                )
                failures = commander.execute_fleet_push()
                if failures > 0:
                    logger.error(f"   ❌ FleetCommander reported {failures} failed repository push(es).")
                    sysExit(1)
            else:
                logger.info("   ➡️  FleetCommander push skipped.")
    else:
        logger.error("🛑 VERDICT: MISSION BLOCKED")
        for err in engine.errors:
            logger.error(f"   [!] {err}")
            
    if report["warnings"] and not report["file_warnings"]:
        logger.warning("💡 HYGIENE SUGGESTIONS:")
        for warn in report["warnings"]:
            logger.warning(f"   [~] {warn}")
            
    logger.info("═"*60)
    if not (report["success"] and state_ok):
        sysExit(1)

if __name__ == "__main__":
    main()
