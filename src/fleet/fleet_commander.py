#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Fleet Commander - Unified Fleet Git, Synchronization, and Architectural Compliance.
Native first-class Engine Room orchestrator in 08-Squad-Agent.

DATA FLOW:
1. Loads registered repositories from inventory.json (SSoT).
2. Audits architecture, documentation, and isolation zone compliance via Sovereignty engine.
3. Coordinates multi-repo status audits, atomic sync, vault submodule synchronization, and pushes.

KEY PARAMETERS:
- action: 'status', 'sync', 'sync-deps', 'vault-sync', or 'push'. Defaults to 'status'.
- repo: Target a specific repository or active workspaces.
- is_fleet: Explicitly target all repositories.
- message: Standardized commit message.
- tag: Optional Git release tag.
- skip_dep_sync: Skip automatic Go/Rust lockfile sync and standalone build checks.
- dry_run: Simulate operations without modifying repositories.
"""

from argparse import ArgumentParser as argparseArgumentParser
from json import load as jsonLoad
from os import environ as osEnviron
from os.path import join as osPathJoin
from pathlib import Path as pathlibPath
from re import findall as reFindall, match as reMatch
from shlex import split as shlexSplit
from subprocess import CalledProcessError as subprocessCalledProcessError, run as subprocessRun
from sys import executable as sysExecutable, exit as sysExit
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional, Tuple as typeTuple, Union as typeUnion

from lib.orchestration_lib import setup_terminal, get_logger, resolve_vault_and_workspace, resolve_active_workspaces

setup_terminal()

# --- Sovereignty Engine Integration ---
try:
    from lib.sovereignty import Sovereignty
except ImportError:
    try:
        from sovereignty import Sovereignty
    except ImportError:
        Sovereignty = None

# Canonical Topological Push Tiers (Providers before Consumers)
TOPOLOGICAL_TIERS: typeDict[str, int] = {
    "05-Fleet-Operation": 0,
    "safe-socket": 0,
    "distributed-config": 1,
    "flexible-logger": 2,
    "universal-logger": 2,
    "microservice-toolbox": 2,
    "config-server": 3,
    "notif-server": 3,
    "log-server": 3,
    "tele-remote": 3,
    "watchdog-agent": 3,
    "web-interface": 3,
    "08-Squad-Agent": 3,
    "09-RAG-Engine": 3,
    "10-Agent-Factory": 3,
    "docker-deployment": 3,
    "01-Strategic-Nexus": 3,
    "02-Business-BDD": 3,
    "03-Tech-Stack": 3,
    "04-Rapid-Prototyping": 3,
    "07-Core-KMS": 3,
    "obsidian-brain": 3,
    "sandbox-testing": 4,
}


# -----------------------------------------------------------------------------------------------

class FleetCommander:
    Name: str = "FleetCommander"

    def __init__(
        self,
        base_path: str,
        config: typeOptional[object] = None,
        logger: typeOptional[object] = None,
        dry_run: bool = False,
        target_repo: typeOptional[str] = None,
        is_fleet: bool = False,
        commit_msg: typeOptional[str] = None,
        tag: typeOptional[str] = None,
        allow_tag_mismatch: bool = False,
        skip_dep_sync: bool = False,
    ) -> None:
        self.config = config
        self.logger = logger or get_logger(self.Name)
        self.base_path: str = base_path
        self.dry_run: bool = dry_run
        self.skip_dep_sync: bool = skip_dep_sync
        self.engine = Sovereignty(workspace_root=pathlibPath(self.base_path)) if Sovereignty else None
        self.excluded_repos = set()

        vault_root, workspace_root = resolve_vault_and_workspace(__file__)
        self.vault_root = vault_root
        self.workspace_root = workspace_root

        self.inventory_path = self.vault_root / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
        self.repo_name_to_path: typeDict[str, str] = {}
        all_repos = self._load_inventory()
        self.all_inventory_repos: typeList[str] = list(all_repos)

        if target_repo:
            if target_repo.lower() in ["active", "active-workspaces", "workspaces"]:
                active_names = self._resolve_active_workspaces()
                self.repos = [
                    p for name, p in self.repo_name_to_path.items()
                    if name in active_names or pathlibPath(p).name in active_names
                ]
                self.single_mode = False
            else:
                resolved_path = self.repo_name_to_path.get(target_repo, target_repo)
                self.repos = [resolved_path]
                self.single_mode = True
        elif is_fleet:
            self.repos = all_repos
            self.single_mode = False
        else:
            # Default to active workspaces when neither --fleet nor --repo is explicitly passed
            active_names = self._resolve_active_workspaces()
            matched = [
                p for name, p in self.repo_name_to_path.items()
                if name in active_names or pathlibPath(p).name in active_names
            ]
            self.repos = matched if matched else all_repos
            self.single_mode = False

        if not self.single_mode:
            self.repos = self._sort_repos_topologically(repos=self.repos)

        self.commit_msg: str = commit_msg or "chore(fleet): standardized fleet operation"
        self.tag: typeOptional[str] = tag
        self.allow_tag_mismatch: bool = allow_tag_mismatch

    # -----------------------------------------------------------------------------------------------

    def _load_inventory(self) -> typeList[str]:
        """Loads repository paths from inventory.json and populates compliance exclusions."""
        if not self.inventory_path.exists():
            self._log(f"Inventory not found at {self.inventory_path}", "error")
            return []

        try:
            with open(self.inventory_path, "r", encoding="utf-8") as f:
                data = jsonLoad(f)
                repos = []
                for repo in data.get("repositories", []):
                    repo_path = repo.get("path", "")
                    if repo_path.startswith("./"):
                        repo_path = repo_path[2:]
                    repos.append(repo_path)

                    repo_name = repo.get("name", "")
                    if repo_name:
                        self.repo_name_to_path[repo_name] = repo_path

                    if repo.get("exclude_from_compliance", False):
                        self.excluded_repos.add(repo_path)
                        self.excluded_repos.add(repo_name)
                return repos
        except Exception as e:
            self._log(f"Failed to load inventory: {e}", "error")
            return []

    # -----------------------------------------------------------------------------------------------

    def _resolve_active_workspaces(self) -> set:
        return resolve_active_workspaces(pathlibPath(self.workspace_root))

    # -----------------------------------------------------------------------------------------------

    def _log(self, message: str, level: str = "info") -> None:
        if hasattr(self.logger, level):
            getattr(self.logger, level)(message)
        else:
            self.logger.info(message)

    def _step(self, repo: str, action: str) -> None:
        print(f"    {repo.ljust(35)} | {action}...")

    def _sort_repos_topologically(self, *, repos: typeList[str]) -> typeList[str]:
        """Orders repositories by dependency tier (libraries before microservices before sandbox-testing)."""
        return sorted(
            repos,
            key=lambda rel: (
                TOPOLOGICAL_TIERS.get(pathlibPath(rel).name, 3),
                pathlibPath(rel).name,
            ),
        )

    # -----------------------------------------------------------------------------------------------

    def _run_command(
        self,
        cmd: typeUnion[str, typeList[str]],
        cwd: str,
        env: typeOptional[typeDict[str, str]] = None,
    ) -> typeTuple[str, typeOptional[str]]:
        """
        Executes a command without shell interpolation and returns (stdout, error).
        Any non-zero exit code guarantees a non-empty error string (never None).
        """
        try:
            cmd_list = shlexSplit(cmd) if isinstance(cmd, str) else list(cmd)
            result = subprocessRun(
                cmd_list, cwd=cwd, env=env, shell=False,
                capture_output=True, text=True, check=True
            )
            return result.stdout.strip(), None
        except subprocessCalledProcessError as e:
            stdout_str = (e.stdout or "").strip()
            stderr_str = (e.stderr or "").strip()
            err_msg = stderr_str or stdout_str or f"Command failed with exit code {e.returncode}"
            return stdout_str, err_msg
        except OSError as e:
            return "", str(e)

    # -----------------------------------------------------------------------------------------------

    def _audit_worktree_safety(self, repo_path: pathlibPath, repo_name: str, status_out: str) -> bool:
        """
        Audits modified and untracked files in git status --porcelain before staging
        to prevent accidental commits of .env files, private keys, or credentials.
        """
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
                self._log(
                    f"[{repo_name}] Security block: prohibited sensitive file in working tree '{rel_path}'",
                    "error"
                )
                return False

            full_file = repo_path / path_obj
            if full_file.is_file():
                try:
                    sample = full_file.read_text(encoding="utf-8", errors="ignore")[:8192]
                    if "-----BEGIN" in sample and "PRIVATE KEY-----" in sample:
                        self._log(
                            f"[{repo_name}] Security block: plaintext private key detected in '{rel_path}'",
                            "error"
                        )
                        return False
                except OSError as e:
                    self._log(f"[{repo_name}] Unable to inspect '{rel_path}': {e}", "warning")

        return True

    # -----------------------------------------------------------------------------------------------
    # COMPLIANCE AUDITS
    # -----------------------------------------------------------------------------------------------

    def audit_docs(self, repo_path: pathlibPath, repo_name: str) -> bool:
        if not self.engine:
            return True
        self._step(repo_name, "Auditing documentation")
        if hasattr(self.engine, "errors") and isinstance(self.engine.errors, list):
            self.engine.errors.clear()
        if hasattr(self.engine, "warnings") and isinstance(self.engine.warnings, list):
            self.engine.warnings.clear()
        if hasattr(self.engine, "file_errors") and isinstance(self.engine.file_errors, dict):
            self.engine.file_errors.clear()
        if hasattr(self.engine, "file_warnings") and isinstance(self.engine.file_warnings, dict):
            self.engine.file_warnings.clear()

        mandatory_files = ["AI-Init.md", "AI-Project-DNA.md", "AI-Session-State.md", "TODO.md", "README.md"]
        success = True

        for filename in mandatory_files:
            file_path = repo_path / filename
            if not file_path.exists():
                self._log(f"[{repo_name}] Missing mandatory file: {filename}", "error")
                success = False
            else:
                self.engine.audit_file(file_path)

        report = self.engine.get_report()
        if report.get("errors"):
            for err in report["errors"]:
                self._log(f"[{repo_name}] {err}", "error")
            success = False

        return success

    def audit_isolation_zone(self, repo_path: pathlibPath, repo_name: str) -> bool:
        if not self.engine:
            return True
        self._step(repo_name, "Auditing isolation zone compliance")
        return self.engine.validate_isolation_zone(repo_path, repo_name)

    def validate_architecture(self, repo_path: pathlibPath, repo_name: str) -> bool:
        self._step(repo_name, "Validating fleet architecture rules")
        workflow_dir = repo_path / ".github" / "workflows"
        if not workflow_dir.exists():
            self._log(f"[{repo_name}] No GitHub workflows found.", "warning")
            return True

        for wf in workflow_dir.glob("*.yml"):
            try:
                with open(wf, "r", encoding="utf-8") as f:
                    content = f.read()
                    if "[FLEET-ARCHITECT]" not in content:
                        self._log(f"[{repo_name}] Workflow {wf.name} missing [FLEET-ARCHITECT] header.", "error")
                        return False
                    if "Sync-ID:" not in content:
                        self._log(f"[{repo_name}] Workflow {wf.name} missing Sync-ID.", "error")
                        return False
            except OSError as e:
                self._log(f"[{repo_name}] Unable to read workflow {wf.name}: {e}", "warning")
        return True

    # -----------------------------------------------------------------------------------------------
    # COMMAND 1: STATUS
    # -----------------------------------------------------------------------------------------------

    def execute_fleet_status(self) -> None:
        """Audits git status, active branch, and working tree purity across repos in topological order."""
        print("\n" + "=" * 90)
        print(f"  {'Tier':<6} | {'Repository':<30} | {'Branch':<15} | {'Status':<10} | {'Clean':<6}")
        print("=" * 90)

        for repo in self.repos:
            repo_path_str = osPathJoin(self.base_path, repo)
            repo_path = pathlibPath(repo_path_str)
            repo_name = repo_path.name
            tier = TOPOLOGICAL_TIERS.get(repo_name, 3)

            if not repo_path.exists():
                print(f"  T{tier:<5} | {repo_name:<30} | {'N/A':<15} | {'MISSING':<10} | ❌")
                continue

            if not (repo_path / ".git").exists():
                print(f"  T{tier:<5} | {repo_name:<30} | {'N/A':<15} | {'NO GIT':<10} | ❌")
                continue

            # Detect branch
            branch, err = self._run_command("git branch --show-current", repo_path_str)
            if not branch or err:
                branch, _ = self._run_command("git rev-parse --abbrev-ref HEAD", repo_path_str)

            # Detect dirty state
            status_out, _ = self._run_command("git status --porcelain", repo_path_str)
            is_clean = not bool(status_out.strip())
            clean_str = "✅" if is_clean else "❌"
            status_str = "OK" if branch == "develop" else "DRIFT"

            print(f"  T{tier:<5} | {repo_name:<30} | {branch:<15} | {status_str:<10} | {clean_str}")

        print("=" * 90 + "\n")

    # -----------------------------------------------------------------------------------------------
    # COMMAND 2: SYNC
    # -----------------------------------------------------------------------------------------------

    def execute_fleet_sync(self) -> None:
        """Pulls latest changes on develop branch and pushes if ahead, strictly skipping dirty repos."""
        self._log("🚀 Starting Fleet Synchronization...", "info")
        results = []

        for repo in self.repos:
            repo_path_str = osPathJoin(self.base_path, repo)
            repo_path = pathlibPath(repo_path_str)
            name = repo_path.name

            if not repo_path.exists() or not (repo_path / ".git").exists():
                results.append(f"{name}: [SKIP] Not a local git repository")
                continue

            status_out, _ = self._run_command("git status --porcelain", repo_path_str)
            if status_out.strip():
                self._log(f"[{name}] Has uncommitted changes. Skipping sync to protect work.", "warning")
                results.append(f"{name}: [DIRTY] Skipped (work preserved)")
                continue

            if self.dry_run:
                ahead_out, _ = self._run_command(
                    ["git", "rev-list", "--left-right", "--count", "origin/develop...HEAD"],
                    repo_path_str
                )
                parts = ahead_out.split()
                ahead = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0
                self._step(name, f"[DRY RUN] Would pull --rebase origin develop (ahead={ahead})")
                results.append(f"{name}: [DRY-RUN] Would sync (ahead={ahead})")
                continue

            # Pull latest develop
            self._step(name, "Pulling origin develop")
            out, err = self._run_command(["git", "pull", "--rebase", "origin", "develop"], repo_path_str)
            if err:
                self._log(f"[{name}] Pull failed: {err}", "error")
                results.append(f"{name}: [ERROR] Pull failed")
                continue

            # Check if ahead of remote
            ahead_out, _ = self._run_command(
                ["git", "rev-list", "--left-right", "--count", "origin/develop...HEAD"],
                repo_path_str
            )
            parts = ahead_out.split()
            ahead = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0

            if ahead > 0:
                self._step(name, f"Pushing {ahead} commit(s)")
                out, push_err = self._run_command(["git", "push", "origin", "develop"], repo_path_str)
                if push_err:
                    results.append(f"{name}: [ERROR] Push failed")
                else:
                    results.append(f"{name}: [SYNCED] Pushed {ahead} commit(s)")
            else:
                results.append(f"{name}: [UP-TO-DATE]")

        print("\n" + "=" * 80)
        self._log("FLEET SYNC SUMMARY", "info")
        print("=" * 80)
        for r in results:
            print(f"  {r}")
        print("=" * 80 + "\n")

    # -----------------------------------------------------------------------------------------------
    # COMMAND 3: VAULT-SYNC
    # -----------------------------------------------------------------------------------------------

    def execute_vault_sync(self, commit_msg: typeOptional[str] = None) -> None:
        """Performs atomic synchronization across all obsidian-brain submodules and parent pointer."""
        msg = commit_msg or self.commit_msg or "chore(vault): atomic sync via Fleet Commander"
        obsidian_dir = self.workspace_root / "obsidian-brain"

        if not obsidian_dir.exists():
            self._log(f"obsidian-brain not found at {obsidian_dir}", "error")
            return

        self._log("🚀 Starting Atomic Vault Sync across submodules...", "info")

        submodules = [d for d in obsidian_dir.iterdir() if d.is_dir() and (d / ".git").exists()]
        for sub in submodules:
            name = sub.name
            sub_path = str(sub)

            status_out, _ = self._run_command(["git", "status", "--porcelain"], sub_path)
            if self.dry_run:
                self._log(f"[{name}] [DRY RUN] Would sync submodule (dirty={bool(status_out.strip())})", "info")
                continue

            if status_out.strip():
                if not self._audit_worktree_safety(sub, name, status_out):
                    self._log(f"[{name}] Skipping submodule commit due to unsafe working tree files.", "error")
                    continue
                self._log(f"[{name}] Committing local submodule changes...", "info")
                self._run_command(["git", "add", "."], sub_path)
                self._run_command(["git", "commit", "-m", msg], sub_path)

            self._log(f"[{name}] Pulling latest develop...", "info")
            _, pull_err = self._run_command(["git", "pull", "--rebase", "origin", "develop"], sub_path)
            if pull_err:
                self._log(f"[{name}] PULL FAILED: {pull_err}", "error")
                continue

            # Check if ahead
            ab_out, _ = self._run_command(
                ["git", "rev-list", "--left-right", "--count", "origin/develop...HEAD"],
                sub_path
            )
            parts = ab_out.split()
            ahead = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0

            if ahead > 0:
                self._log(f"[{name}] Pushing {ahead} commit(s) to origin develop...", "info")
                _, err = self._run_command(["git", "push", "origin", "develop"], sub_path)
                if err:
                    self._log(f"[{name}] PUSH FAILED: {err}", "error")
                else:
                    self._log(f"[{name}] SYNCED.", "info")
            else:
                self._log(f"[{name}] UP-TO-DATE.", "info")

        # Update parent pointer
        obsidian_path = str(obsidian_dir)
        self._log("[ obsidian-brain ] Updating submodule pointers...", "info")
        if self.dry_run:
            self._log("[ obsidian-brain ] [DRY RUN] Would stage and push submodule pointers.", "info")
            return

        status, _ = self._run_command(["git", "status", "--porcelain"], obsidian_path)
        if status.strip():
            if not self._audit_worktree_safety(obsidian_dir, "obsidian-brain", status):
                self._log("❌ Vault pointer update aborted due to unsafe working tree files.", "error")
                return
            self._run_command(["git", "add", "."], obsidian_path)
            self._run_command(["git", "commit", "-m", "chore(fleet): update submodule pointers"], obsidian_path)

        ab_out, _ = self._run_command(
            ["git", "rev-list", "--left-right", "--count", "origin/develop...HEAD"],
            obsidian_path
        )
        parts = ab_out.split()
        ahead = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0

        if ahead > 0:
            self._log(f"[ obsidian-brain ] Pushing {ahead} commit(s) to origin...", "info")
            _, err = self._run_command(["git", "push", "origin", "develop"], obsidian_path)
            if err:
                self._log(f"❌ Vault push failed: {err}", "error")
            else:
                self._log("✨ Atomic Vault Sync Complete!", "info")
        else:
            self._log("✨ Vault is already up-to-date.", "info")

    # -----------------------------------------------------------------------------------------------
    # COMMAND 4: TOPOLOGICAL DEPENDENCY SYNC (Option A Lockfile Sync + Standalone Gate)
    # -----------------------------------------------------------------------------------------------

    def _collect_upstream_develop_shas(self) -> typeDict[str, typeTuple[str, str, bool]]:
        """
        Collects (head_sha, origin_develop_sha, has_unpushed_or_dirty) for all inventory repos.
        Used to enforce topological push ordering and synchronize downstream lockfiles.
        """
        shas: typeDict[str, typeTuple[str, str, bool]] = {}
        for repo_name, rel_path in self.repo_name_to_path.items():
            repo_dir = pathlibPath(osPathJoin(self.base_path, rel_path))
            if not (repo_dir / ".git").exists():
                continue
            head_sha, head_err = self._run_command(["git", "rev-parse", "HEAD"], str(repo_dir))
            if head_err or not head_sha:
                continue
            remote_sha, rem_err = self._run_command(["git", "rev-parse", "origin/develop"], str(repo_dir))
            if rem_err or not remote_sha:
                remote_sha = head_sha
            status_out, _ = self._run_command(["git", "status", "--porcelain"], str(repo_dir))
            has_unpushed = (head_sha != remote_sha) or bool(status_out.strip())
            shas[repo_name] = (head_sha, remote_sha, has_unpushed)
        return shas

    # -----------------------------------------------------------------------------------------------

    def _find_repo_manifests(self, *, repo_path: pathlibPath, filename: str) -> typeList[pathlibPath]:
        """Finds manifest files up to depth 3 while ignoring scratch, integration, and archive trees."""
        skip_parts = {".git", ".venv", "venv", "target", "build", "node_modules", "archive", "integration"}
        matches: typeList[pathlibPath] = []
        for candidate in repo_path.rglob(filename):
            rel = candidate.relative_to(repo_path)
            if len(rel.parts) > 4:
                continue
            if any(part in skip_parts for part in rel.parts[:-1]):
                continue
            matches.append(candidate)
        return sorted(matches)

    # -----------------------------------------------------------------------------------------------

    def _sync_repo_go_manifests(
        self,
        *,
        repo_path: pathlibPath,
        repo_name: str,
        upstream_shas: typeDict[str, typeTuple[str, str, bool]],
    ) -> bool:
        """Synchronizes stale Bastien-Antigravity go.mod pins and verifies GOWORK=off build."""
        go_mods = self._find_repo_manifests(repo_path=repo_path, filename="go.mod")
        if not go_mods:
            return True

        go_env = dict(osEnviron)
        go_env["GOWORK"] = "off"
        go_env.setdefault("GOPRIVATE", "github.com/Bastien-Antigravity/*")

        for go_mod in go_mods:
            mod_dir = go_mod.parent
            try:
                content = go_mod.read_text(encoding="utf-8")
            except OSError as e:
                self._log(f"[{repo_name}] Failed to read {go_mod}: {e}", "error")
                return False

            stale_deps: typeList[typeTuple[str, str, str]] = []
            for raw_line in content.splitlines():
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("module ") or stripped.startswith("//"):
                    continue
                if stripped.startswith("require "):
                    stripped = stripped[8:].strip()
                match = reMatch(
                    r"^github\.com/Bastien-Antigravity/([A-Za-z0-9._-]+)(?:/[^\s]+)?\s+([^\s]+)",
                    stripped,
                )
                if not match:
                    continue
                dep_repo = match.group(1)
                dep_ver = match.group(2)
                if dep_repo not in upstream_shas or dep_repo == repo_name:
                    continue

                _, remote_sha, has_unpushed = upstream_shas[dep_repo]
                if self.single_mode and has_unpushed:
                    self._log(
                        f"[{repo_name}] Upstream library '{dep_repo}' has unpushed commits or local edits. "
                        f"Push '{dep_repo}' first or run '--fleet' topological push.",
                        "error",
                    )
                    return False

                short_sha = remote_sha[:12]
                if short_sha not in dep_ver:
                    stale_deps.append((dep_repo, dep_ver, remote_sha))

            bumped = False
            for dep_repo, dep_ver, remote_sha in stale_deps:
                if self.dry_run:
                    self._step(
                        repo_name,
                        f"[DRY RUN] Would bump {mod_dir.name}/go.mod: {dep_repo} ({dep_ver}) -> {remote_sha[:12]}",
                    )
                    continue
                self._step(repo_name, f"Syncing {mod_dir.name}/go.mod: {dep_repo} -> {remote_sha[:12]}")
                _, get_err = self._run_command(
                    ["go", "get", f"github.com/Bastien-Antigravity/{dep_repo}@{remote_sha}"],
                    str(mod_dir),
                    env=go_env,
                )
                if get_err:
                    self._log(f"[{repo_name}] go get {dep_repo}@{remote_sha[:12]} failed: {get_err}", "error")
                    return False
                bumped = True

            if bumped and not self.dry_run:
                _, tidy_err = self._run_command(["go", "mod", "tidy"], str(mod_dir), env=go_env)
                if tidy_err:
                    self._log(f"[{repo_name}] go mod tidy failed in {mod_dir}: {tidy_err}", "error")
                    return False

            if self.dry_run and stale_deps:
                self._step(
                    repo_name,
                    f"[DRY RUN] Standalone GOWORK=off build deferred in {mod_dir.name} (run sync-deps first)",
                )
                continue

            if repo_name == "microservice-toolbox" and mod_dir == repo_path:
                build_cmd = ["go", "build", "./go/..."]
            else:
                build_cmd = ["go", "build", "./..."]

            self._step(repo_name, f"Verifying standalone Go build ({mod_dir.name})")
            _, build_err = self._run_command(build_cmd, str(mod_dir), env=go_env)
            if build_err:
                self._log(f"[{repo_name}] Standalone GOWORK=off build failed in {mod_dir}: {build_err}", "error")
                return False

            if repo_name == "sandbox-testing" and mod_dir.name == "go":
                self._step(repo_name, "Verifying standalone scenario compilation")
                _, test_err = self._run_command(
                    ["go", "test", "-c", "-o", "/dev/null", "."],
                    str(mod_dir),
                    env=go_env,
                )
                if test_err:
                    self._log(f"[{repo_name}] Scenario test compile failed: {test_err}", "error")
                    return False

        return True

    # -----------------------------------------------------------------------------------------------

    def _sync_repo_rust_lockfiles(
        self,
        *,
        repo_path: pathlibPath,
        repo_name: str,
        upstream_shas: typeDict[str, typeTuple[str, str, bool]],
    ) -> bool:
        """Synchronizes stale Bastien-Antigravity git pins in Cargo.lock without workspace path overrides."""
        cargo_locks = self._find_repo_manifests(repo_path=repo_path, filename="Cargo.lock")
        if not cargo_locks:
            return True

        for cargo_lock in cargo_locks:
            crate_dir = cargo_lock.parent
            try:
                content = cargo_lock.read_text(encoding="utf-8")
            except OSError as e:
                self._log(f"[{repo_name}] Failed to read {cargo_lock}: {e}", "error")
                return False

            pkgs = reFindall(
                r'\[\[package\]\]\s*\nname = "([^"]+)"\s*\nversion = "[^"]+"\s*\n'
                r'source = "git\+https://github\.com/Bastien-Antigravity/([A-Za-z0-9._-]+?)(?:\.git)?\?branch=develop#([0-9a-f]+)"',
                content,
            )
            stale_pkgs: typeList[typeTuple[str, str, str, str]] = []
            for pkg_name, dep_repo, locked_sha in pkgs:
                if dep_repo not in upstream_shas or dep_repo == repo_name:
                    continue
                _, remote_sha, has_unpushed = upstream_shas[dep_repo]
                if self.single_mode and has_unpushed:
                    self._log(
                        f"[{repo_name}] Upstream Rust crate '{dep_repo}' has unpushed commits or local edits. "
                        f"Push '{dep_repo}' first or run '--fleet' topological push.",
                        "error",
                    )
                    return False
                if remote_sha and locked_sha != remote_sha:
                    stale_pkgs.append((pkg_name, dep_repo, locked_sha, remote_sha))

            for pkg_name, dep_repo, locked_sha, remote_sha in stale_pkgs:
                if self.dry_run:
                    self._step(
                        repo_name,
                        f"[DRY RUN] Would update {crate_dir.name}/Cargo.lock: "
                        f"{pkg_name} ({locked_sha[:12]} -> {remote_sha[:12]})",
                    )
                    continue
                self._step(repo_name, f"Updating {crate_dir.name}/Cargo.lock: {pkg_name} -> {remote_sha[:12]}")
                _, cargo_err = self._run_command(
                    ["cargo", "update", "--config", "paths=[]", "-p", pkg_name],
                    str(crate_dir),
                )
                if cargo_err:
                    self._log(f"[{repo_name}] cargo update -p {pkg_name} failed: {cargo_err}", "error")
                    return False

        return True

    # -----------------------------------------------------------------------------------------------

    def sync_repo_dependencies(
        self,
        *,
        repo_path: pathlibPath,
        repo_name: str,
        upstream_shas: typeDict[str, typeTuple[str, str, bool]],
    ) -> bool:
        """Runs Go and Rust cross-repo lockfile synchronization and standalone build verification."""
        if self.skip_dep_sync:
            return True
        go_ok = self._sync_repo_go_manifests(repo_path=repo_path, repo_name=repo_name, upstream_shas=upstream_shas)
        if not go_ok:
            return False
        rust_ok = self._sync_repo_rust_lockfiles(repo_path=repo_path, repo_name=repo_name, upstream_shas=upstream_shas)
        return rust_ok

    # -----------------------------------------------------------------------------------------------

    def execute_sync_deps(self) -> int:
        """Synchronizes Go go.mod/go.sum and Rust Cargo.lock pins across target repositories."""
        self._log("🔗 Starting Topological Cross-Repo Dependency Sync...", "info")
        upstream_shas = self._collect_upstream_develop_shas()
        failures = 0
        results: typeList[str] = []

        for repo in self.repos:
            repo_path = pathlibPath(osPathJoin(self.base_path, repo))
            name = repo_path.name
            if not repo_path.exists() or not (repo_path / ".git").exists():
                results.append(f"{name}: [SKIP] Not a git repository")
                continue

            if name in self.excluded_repos or repo in self.excluded_repos:
                results.append(f"{name}: [SKIP] Excluded from compliance")
                continue

            ok = self.sync_repo_dependencies(repo_path=repo_path, repo_name=name, upstream_shas=upstream_shas)
            if ok:
                results.append(f"{name}: [OK]")
            else:
                failures += 1
                results.append(f"{name}: [ERROR] Dependency sync / standalone build failed")

        print("\n" + "=" * 80)
        self._log("DEPENDENCY SYNC SUMMARY", "info")
        print("=" * 80)
        for res in results:
            print(f"  {res}")
        print("=" * 80 + "\n")
        return failures

    # -----------------------------------------------------------------------------------------------
    # COMMAND 5: PUSH (Topological Order + Dependency Sync + Compliance Audits)
    # -----------------------------------------------------------------------------------------------

    def _validate_tag_matches_version(self, *, repo_path: pathlibPath) -> typeOptional[str]:
        """Validates that self.tag matches VERSION.txt (v<semver>) when VERSION.txt exists."""
        if not self.tag or self.allow_tag_mismatch:
            return None

        version_file = repo_path / "VERSION.txt"
        try:
            version_txt = version_file.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return None
        except OSError as e:
            return f"Failed to read VERSION.txt: {e}"

        if not version_txt:
            return f"Empty VERSION.txt cannot match tag '{self.tag}'"

        expected_tag = f"v{version_txt}"
        if self.tag != expected_tag:
            return (
                f"Tag mismatch: --tag '{self.tag}' != expected '{expected_tag}' "
                f"from VERSION.txt ({version_txt}). Pass --force-tag to override."
            )
        return None

    # -----------------------------------------------------------------------------------------------

    def execute_fleet_push(self) -> int:
        """Main execution loop for mass git operations with Sovereignty compliance audits.

        Returns the number of repositories that ended in an [ERROR] state (0 == full success).
        """
        mode_str = " (DRY RUN MODE)" if self.dry_run else ""
        scope_str = "Single Repo" if self.single_mode else "Mass Push"
        self._log(f"Starting {scope_str} Operation{mode_str} ---", "info")

        if self.tag:
            if self.allow_tag_mismatch:
                self._log(
                    f"Override enabled (--force-tag): bypassing VERSION.txt parity check for tag '{self.tag}'.",
                    "warning",
                )
            else:
                for repo in self.repos:
                    repo_path = pathlibPath(osPathJoin(self.base_path, repo))
                    mismatch_err = self._validate_tag_matches_version(repo_path=repo_path)
                    if mismatch_err:
                        self._log(f"[{repo_path.name}] {mismatch_err}", "error")
                        raise ValueError(f"[{repo_path.name}] {mismatch_err}")

        # Automatically trigger housekeeping only when NOT in dry-run mode
        if not self.dry_run:
            try:
                log_archiver = self.vault_root / "05-Fleet-Operation" / "02-Deployment-Logs" / "archive.py"
                if log_archiver.exists():
                    self._run_command([sysExecutable, str(log_archiver)], self.base_path)

                plan_archiver = self.vault_root / "05-Fleet-Operation" / "01-Fleet-Action-Plans" / "archive.py"
                if plan_archiver.exists():
                    self._run_command([sysExecutable, str(plan_archiver)], self.base_path)
            except Exception as e:
                self._log(f"Housekeeping archive execution skipped: {e}", "warning")
        else:
            self._log("[DRY RUN] Skipping housekeeping archive script execution.", "info")

        git_ver, err = self._run_command(["git", "--version"], self.base_path)
        if err:
            self._log(f"Git not found! {err}", "error")
            return 1

        results: typeList[str] = []
        upstream_shas = self._collect_upstream_develop_shas()

        for repo in self.repos:
            repo_path_str = osPathJoin(self.base_path, repo)
            repo_path = pathlibPath(repo_path_str)
            name = repo_path.name
            tier = TOPOLOGICAL_TIERS.get(name, 3)
            self._log(f"Processing repository [Tier {tier}]: {repo}", "info")

            if not repo_path.exists():
                results.append(f"{name}: [SKIP] Path does not exist")
                continue

            if not (repo_path / ".git").exists():
                results.append(f"{name}: [SKIP] Not a git repository")
                continue

            # Branch check
            self._step(name, "Detecting branch")
            branch, err = self._run_command(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo_path_str)
            if err or branch == "HEAD":
                branch, err = self._run_command(["git", "branch", "--show-current"], repo_path_str)
                if not branch or branch == "HEAD":
                    self._log(f"[{name}] Detached HEAD. Push blocked.", "error")
                    results.append(f"{name}: [ERROR] Detached HEAD")
                    continue

            self._step(name, f"Active branch: {branch}")
            if branch != "develop":
                self._log(f"[{name}] Not on 'develop' branch. Push blocked.", "error")
                results.append(f"{name}: [ERROR] Not on develop branch")
                continue

            # Compliance Audits & Topological Dependency Sync
            is_excluded = repo in self.excluded_repos or name in self.excluded_repos
            if is_excluded:
                self._log(f"[{name}] Skipping compliance audits (Knowledge-Base).", "info")
            else:
                docs_ok = self.audit_docs(repo_path, name)
                arch_ok = self.validate_architecture(repo_path, name)
                iso_ok = self.audit_isolation_zone(repo_path, name)

                if not (docs_ok and arch_ok and iso_ok):
                    self._log(f"[{name}] Failed compliance audits. Skipping push.", "error")
                    results.append(f"{name}: [ERROR] Compliance failed (QUARANTINED)")
                    continue

                dep_ok = self.sync_repo_dependencies(
                    repo_path=repo_path,
                    repo_name=name,
                    upstream_shas=upstream_shas,
                )
                if not dep_ok:
                    self._log(f"[{name}] Failed dependency sync / standalone build gate. Skipping push.", "error")
                    results.append(f"{name}: [ERROR] Dependency sync / standalone gate failed (QUARANTINED)")
                    continue

            # Inspect working tree status BEFORE mutating Git index
            status, _ = self._run_command(["git", "status", "--porcelain"], repo_path_str)
            has_changes = bool(status.strip())

            if has_changes and not self._audit_worktree_safety(repo_path, name, status):
                results.append(f"{name}: [ERROR] Unsafe working tree files (QUARANTINED)")
                continue

            if self.dry_run:
                if has_changes:
                    self._step(name, "[DRY RUN] Would stage, commit, and push changes")
                    results.append(f"{name}: [DRY-RUN] Would push to {branch}")
                else:
                    results.append(f"{name}: [OK] No changes")
                continue

            commit_ok = True
            if has_changes:
                self._step(name, "Staging changes")
                _, add_err = self._run_command(["git", "add", "."], repo_path_str)
                if add_err:
                    self._log(f"[{name}] Git add failed: {add_err}", "error")
                    results.append(f"{name}: [ERROR] Stage failed")
                    continue

                self._step(name, f"Committing changes: {self.commit_msg[:30]}...")
                _, commit_err = self._run_command(["git", "commit", "-m", self.commit_msg], repo_path_str)
                if commit_err:
                    self._log(f"[{name}] Commit failed: {commit_err}", "error")
                    results.append(f"{name}: [ERROR] Commit failed")
                    commit_ok = False

                if commit_ok:
                    self._step(name, f"Pushing to origin {branch}")
                    _, push_err = self._run_command(["git", "push", "origin", branch], repo_path_str)
                    if push_err:
                        self._log(f"[{name}] Push failed: {push_err}", "error")
                        results.append(f"{name}: [ERROR] Push failed")
                        commit_ok = False
                    else:
                        upstream_shas = self._collect_upstream_develop_shas()

            if commit_ok:
                if self.tag:
                    self._step(name, f"Tagging with {self.tag}")
                    _, tag_err = self._run_command(
                        ["git", "tag", "-a", self.tag, "-m", f"Release version {self.tag}"],
                        repo_path_str
                    )
                    _, tag_push_err = self._run_command(["git", "push", "origin", self.tag], repo_path_str)
                    if tag_err or tag_push_err:
                        results.append(f"{name}: [ERROR] Tag push failed")
                    else:
                        results.append(f"{name}: [SUCCESS] Pushed changes & tag {self.tag}")
                else:
                    if has_changes:
                        results.append(f"{name}: [SUCCESS] Pushed to {branch}")
                    else:
                        results.append(f"{name}: [OK] No changes")

        failures = sum(1 for res in results if ": [ERROR]" in res)

        print("\n" + "=" * 80)
        self._log("FINAL FLEET SUMMARY", "info")
        print("=" * 80)
        for res in results:
            print(f"  {res}")
        print("=" * 80 + "\n")

        if failures > 0:
            self._log(f"Fleet push finished with {failures} failed repository(ies).", "error")
        return failures


# -----------------------------------------------------------------------------------------------
# CLI DISPATCHER
# -----------------------------------------------------------------------------------------------

def main() -> None:
    parser = argparseArgumentParser(description="FleetCommander - Unified Fleet Git & Compliance Operations")
    parser.add_argument(
        "action",
        nargs="?",
        default="status",
        choices=["status", "sync", "sync-deps", "vault-sync", "push"],
        help="Action to perform: status, sync, sync-deps, vault-sync, push (default: status)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Simulate operations without making changes")
    parser.add_argument("--repo", "-r", type=str, help="Target a specific repository (or 'active' for workspace repos)")
    parser.add_argument("--fleet", action="store_true", help="Explicitly target the entire fleet")
    parser.add_argument("--message", "-m", type=str, help="Commit message")
    parser.add_argument("--tag", "-t", type=str, help="Attach a Git tag to the commit and push it")
    parser.add_argument("--force-tag", action="store_true", help="Allow --tag to differ from VERSION.txt (v<semver>)")
    parser.add_argument("--skip-dep-sync", action="store_true", help="Skip automatic Go/Rust lockfile sync and standalone build checks")

    args = parser.parse_args()

    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    base_dir = str(workspace_root)

    commander = FleetCommander(
        base_dir,
        dry_run=args.dry_run,
        target_repo=args.repo,
        is_fleet=args.fleet,
        commit_msg=args.message,
        tag=args.tag,
        allow_tag_mismatch=args.force_tag,
        skip_dep_sync=args.skip_dep_sync,
    )

    if args.action == "status":
        commander.execute_fleet_status()
    elif args.action == "sync":
        commander.execute_fleet_sync()
    elif args.action == "sync-deps":
        failures = commander.execute_sync_deps()
        if failures > 0:
            sysExit(1)
    elif args.action == "vault-sync":
        commander.execute_vault_sync(commit_msg=args.message)
    elif args.action == "push":
        try:
            failures = commander.execute_fleet_push()
        except ValueError:
            sysExit(1)
        if failures > 0:
            sysExit(1)


if __name__ == "__main__":
    main()
