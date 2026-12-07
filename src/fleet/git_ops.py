#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Git safety auditing, topological fleet status, rebase/push synchronization, atomic vault
submodule sync, and VERSION.txt tag validation extracted from FleetCommander.

DATA FLOW:
1. Audits git working trees to block accidental commits of .env files or private keys.
2. Formats topological fleet status tables and executes clean-repo fleet sync or atomic vault sync.
3. Validates release --tag flags against each repository's VERSION.txt.

KEY PARAMETERS:
- commander: FleetCommander instance supplying repos, base_path, dry_run, _run_command, _log, and _step.
- topological_tiers: Mapping of repository name to topological tier integer.
"""

from os.path import join as osPathJoin
from pathlib import Path as pathlibPath
from re import search as reSearch
from typing import Any as typeAny, Dict as typeDict, Optional as typeOptional

# -----------------------------------------------------------------------------------------------


def audit_worktree_safety(
    *,
    commander: typeAny,
    repo_path: pathlibPath,
    repo_name: str,
    status_out: str,
) -> bool:
    """Audits git status --porcelain entries before staging to prevent secret/key commits."""
    if not status_out or not status_out.strip():
        return True

    prohibited_suffixes = (".pem", ".key", ".p12", ".pfx", ".sqlite", ".db")
    prohibited_exact = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", "credentials.json"}

    for raw_line in status_out.splitlines():
        if len(raw_line) < 4:
            continue
        status_code = raw_line[:2]
        if "D" in status_code:
            continue
        rel_path = raw_line[3:].strip()
        if " -> " in rel_path:
            rel_path = rel_path.split(" -> ", 1)[1].strip()
        rel_path = rel_path.strip('"')
        path_obj = pathlibPath(rel_path)
        fname_lower = path_obj.name.lower()

        if (
            fname_lower in prohibited_exact
            or fname_lower.startswith(".env.")
            or fname_lower.endswith(prohibited_suffixes)
        ):
            commander._log(
                f"[{repo_name}] Security block: prohibited sensitive file in working tree '{rel_path}'",
                "error",
            )
            return False

        full_file = repo_path / path_obj
        if full_file.is_file():
            try:
                sample = full_file.read_text(encoding="utf-8", errors="ignore")[:262144]
                if reSearch(
                    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----\r?\n[A-Za-z0-9+/=\r\n]{64,}-----END [A-Z0-9 ]*PRIVATE KEY-----",
                    sample,
                ):
                    commander._log(
                        f"[{repo_name}] Security block: plaintext private key detected in '{rel_path}'",
                        "error",
                    )
                    return False
            except OSError as e:
                commander._log(f"[{repo_name}] Unable to inspect '{rel_path}': {e}", "warning")

    return True


# -----------------------------------------------------------------------------------------------


def execute_fleet_status_impl(*, commander: typeAny, topological_tiers: typeDict[str, int]) -> None:
    """Audits git status, active branch, and working tree purity across repos in topological order."""
    print("\n" + "=" * 90)
    print(f"  {'Tier':<6} | {'Repository':<30} | {'Branch':<15} | {'Status':<10} | {'Clean':<6}")
    print("=" * 90)

    for repo in commander.repos:
        repo_path_str = osPathJoin(commander.base_path, repo)
        repo_path = pathlibPath(repo_path_str)
        repo_name = repo_path.name
        tier = topological_tiers.get(repo_name, 3)

        if not repo_path.exists():
            print(f"  T{tier:<5} | {repo_name:<30} | {'N/A':<15} | {'MISSING':<10} | ❌")
            continue

        if not (repo_path / ".git").exists():
            print(f"  T{tier:<5} | {repo_name:<30} | {'N/A':<15} | {'NO GIT':<10} | ❌")
            continue

        branch, err = commander._run_command("git branch --show-current", repo_path_str)
        if not branch or err:
            branch, _ = commander._run_command("git rev-parse --abbrev-ref HEAD", repo_path_str)

        status_out, _ = commander._run_command("git status --porcelain", repo_path_str)
        is_clean = not bool(status_out.strip())
        clean_str = "✅" if is_clean else "❌"

        if branch != "develop":
            status_str = "DRIFT"
        else:
            ab_out, ab_err = commander._run_command(
                ["git", "rev-list", "--left-right", "--count", f"origin/{branch}...HEAD"],
                repo_path_str,
            )
            parts = ab_out.split() if not ab_err else []
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                behind, ahead = int(parts[0]), int(parts[1])
                if ahead > 0 and behind > 0:
                    status_str = f"DIV({ahead}/{behind})"
                elif ahead > 0:
                    status_str = f"AHEAD({ahead})"
                elif behind > 0:
                    status_str = f"BEHIND({behind})"
                else:
                    status_str = "OK"
            else:
                status_str = "OK"

        print(f"  T{tier:<5} | {repo_name:<30} | {branch:<15} | {status_str:<10} | {clean_str}")

    print("=" * 90 + "\n")


# -----------------------------------------------------------------------------------------------


def execute_fleet_sync_impl(*, commander: typeAny) -> None:
    """Pulls latest changes on develop branch and pushes if ahead, strictly skipping dirty repos."""
    commander._log("🚀 Starting Fleet Synchronization...", "info")
    results = []

    for repo in commander.repos:
        repo_path_str = osPathJoin(commander.base_path, repo)
        repo_path = pathlibPath(repo_path_str)
        name = repo_path.name

        if not repo_path.exists() or not (repo_path / ".git").exists():
            results.append(f"{name}: [SKIP] Not a local git repository")
            continue

        status_out, _ = commander._run_command("git status --porcelain", repo_path_str)
        if status_out.strip():
            commander._log(f"[{name}] Has uncommitted changes. Skipping sync to protect work.", "warning")
            results.append(f"{name}: [DIRTY] Skipped (work preserved)")
            continue

        if commander.dry_run:
            ahead_out, _ = commander._run_command(
                ["git", "rev-list", "--left-right", "--count", "origin/develop...HEAD"],
                repo_path_str,
            )
            parts = ahead_out.split()
            ahead = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0
            commander._step(name, f"[DRY RUN] Would pull --rebase origin develop (ahead={ahead})")
            results.append(f"{name}: [DRY-RUN] Would sync (ahead={ahead})")
            continue

        commander._step(name, "Pulling origin develop")
        _, err = commander._run_command(["git", "pull", "--rebase", "origin", "develop"], repo_path_str)
        if err:
            commander._log(f"[{name}] Pull failed: {err}", "error")
            results.append(f"{name}: [ERROR] Pull failed")
            continue

        ahead_out, _ = commander._run_command(
            ["git", "rev-list", "--left-right", "--count", "origin/develop...HEAD"],
            repo_path_str,
        )
        parts = ahead_out.split()
        ahead = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0

        if ahead > 0:
            commander._step(name, f"Pushing {ahead} commit(s)")
            _, push_err = commander._run_command(["git", "push", "origin", "develop"], repo_path_str)
            if push_err:
                results.append(f"{name}: [ERROR] Push failed")
            else:
                results.append(f"{name}: [SYNCED] Pushed {ahead} commit(s)")
        else:
            results.append(f"{name}: [UP-TO-DATE]")

    print("\n" + "=" * 80)
    commander._log("FLEET SYNC SUMMARY", "info")
    print("=" * 80)
    for r in results:
        print(f"  {r}")
    print("=" * 80 + "\n")


# -----------------------------------------------------------------------------------------------


def execute_vault_sync_impl(*, commander: typeAny, commit_msg: typeOptional[str] = None) -> None:
    """Performs atomic synchronization across all obsidian-brain submodules and parent pointer."""
    msg = commit_msg or commander.commit_msg or "chore(vault): atomic sync via Fleet Commander"
    obsidian_dir = commander.workspace_root / "obsidian-brain"

    if not obsidian_dir.exists():
        commander._log(f"obsidian-brain not found at {obsidian_dir}", "error")
        return

    commander._log("🚀 Starting Atomic Vault Sync across submodules...", "info")

    submodules = [d for d in obsidian_dir.iterdir() if d.is_dir() and (d / ".git").exists()]
    for sub in submodules:
        name = sub.name
        sub_path = str(sub)

        status_out, _ = commander._run_command(["git", "status", "--porcelain"], sub_path)
        if commander.dry_run:
            commander._log(f"[{name}] [DRY RUN] Would sync submodule (dirty={bool(status_out.strip())})", "info")
            continue

        if status_out.strip():
            if not commander._audit_worktree_safety(sub, name, status_out):
                commander._log(f"[{name}] Skipping submodule commit due to unsafe working tree files.", "error")
                continue
            commander._log(f"[{name}] Committing local submodule changes...", "info")
            commander._run_command(["git", "add", "."], sub_path)
            commander._run_command(["git", "commit", "-m", msg], sub_path)

        commander._log(f"[{name}] Pulling latest develop...", "info")
        _, pull_err = commander._run_command(["git", "pull", "--rebase", "origin", "develop"], sub_path)
        if pull_err:
            commander._log(f"[{name}] PULL FAILED: {pull_err}", "error")
            continue

        ab_out, _ = commander._run_command(
            ["git", "rev-list", "--left-right", "--count", "origin/develop...HEAD"],
            sub_path,
        )
        parts = ab_out.split()
        ahead = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0

        if ahead > 0:
            commander._log(f"[{name}] Pushing {ahead} commit(s) to origin develop...", "info")
            _, err = commander._run_command(["git", "push", "origin", "develop"], sub_path)
            if err:
                commander._log(f"[{name}] PUSH FAILED: {err}", "error")
            else:
                commander._log(f"[{name}] SYNCED.", "info")
        else:
            commander._log(f"[{name}] UP-TO-DATE.", "info")

    obsidian_path = str(obsidian_dir)
    commander._log("[ obsidian-brain ] Updating submodule pointers...", "info")
    if commander.dry_run:
        commander._log("[ obsidian-brain ] [DRY RUN] Would stage and push submodule pointers.", "info")
        return

    status, _ = commander._run_command(["git", "status", "--porcelain"], obsidian_path)
    if status.strip():
        if not commander._audit_worktree_safety(obsidian_dir, "obsidian-brain", status):
            commander._log("❌ Vault pointer update aborted due to unsafe working tree files.", "error")
            return
        commander._run_command(["git", "add", "."], obsidian_path)
        commander._run_command(["git", "commit", "-m", "chore(fleet): update submodule pointers"], obsidian_path)

    ab_out, _ = commander._run_command(
        ["git", "rev-list", "--left-right", "--count", "origin/develop...HEAD"],
        obsidian_path,
    )
    parts = ab_out.split()
    ahead = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0

    if ahead > 0:
        commander._log(f"[ obsidian-brain ] Pushing {ahead} commit(s) to origin...", "info")
        _, err = commander._run_command(["git", "push", "origin", "develop"], obsidian_path)
        if err:
            commander._log(f"❌ Vault push failed: {err}", "error")
        else:
            commander._log("✨ Atomic Vault Sync Complete!", "info")
    else:
        commander._log("✨ Vault is already up-to-date.", "info")


# -----------------------------------------------------------------------------------------------


def validate_tag_matches_version(
    *,
    tag: typeOptional[str],
    allow_tag_mismatch: bool,
    repo_path: pathlibPath,
) -> typeOptional[str]:
    """Validates that tag matches VERSION.txt (v<semver>) when VERSION.txt exists."""
    if not tag or allow_tag_mismatch:
        return None

    version_file = repo_path / "VERSION.txt"
    try:
        version_txt = version_file.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except OSError as e:
        return f"Failed to read VERSION.txt: {e}"

    if not version_txt:
        return f"Empty VERSION.txt cannot match tag '{tag}'"

    expected_tag = f"v{version_txt}"
    if tag != expected_tag:
        return (
            f"Tag mismatch: --tag '{tag}' != expected '{expected_tag}' "
            f"from VERSION.txt ({version_txt}). Pass --force-tag to override."
        )
    return None
