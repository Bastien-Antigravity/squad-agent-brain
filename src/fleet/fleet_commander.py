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
from base64 import b64encode as base64B64encode
from json import load as jsonLoad
from os import environ as osEnviron
from os.path import isdir as osPathIsdir, join as osPathJoin
from pathlib import Path as pathlibPath
from shlex import split as shlexSplit
from subprocess import CalledProcessError as subprocessCalledProcessError, run as subprocessRun
from sys import executable as sysExecutable, exit as sysExit
from typing import Dict as typeDict, List as typeList, Optional as typeOptional, Tuple as typeTuple, Union as typeUnion

from lib.orchestration_lib import (
    get_config,
    get_logger,
    resolve_active_workspaces,
    resolve_host_toolchain_path,
    resolve_vault_and_workspace,
    setup_terminal,
)
from src.fleet.ci_preflight import run_repo_ci_preflight
from src.fleet.dependency_sync import (
    collect_upstream_develop_shas,
    find_repo_manifests,
    sync_repo_go_manifests,
    sync_repo_python_and_ffi_locks,
    sync_repo_rust_lockfiles,
)
from src.fleet.git_ops import (
    audit_worktree_safety,
    execute_fleet_status_impl,
    execute_fleet_sync_impl,
    execute_vault_sync_impl,
    validate_tag_matches_version,
)
from src.fleet.github_pr import execute_github_pr_impl
from src.fleet.github_sync import (
    _resolve_github_api_token,
    _resolve_github_git_user,
    execute_github_sync_impl,
)
from src.fleet.topology import compute_dynamic_topological_tiers
from src.fleet.workspace_lock import FleetWorkspaceLock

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


# Git subcommands that perform HTTPS remote operations and consume GitHub credentials.
_GIT_REMOTE_SUBCOMMANDS = frozenset({"push", "pull", "fetch", "ls-remote", "clone"})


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
        staged_only: bool = False,
        skip_tests: bool = False,
    ) -> None:
        self.config = config
        self.logger = logger or get_logger(self.Name)
        self.base_path: str = base_path
        self.dry_run: bool = dry_run
        self.skip_dep_sync: bool = skip_dep_sync
        self.staged_only: bool = staged_only
        self.skip_tests: bool = skip_tests
        self.engine = Sovereignty(workspace_root=pathlibPath(self.base_path)) if Sovereignty else None
        self.excluded_repos = set()

        vault_root, workspace_root = resolve_vault_and_workspace(__file__)
        self.vault_root = vault_root
        self.workspace_root = workspace_root

        self.inventory_path = self.vault_root / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
        self.repo_name_to_path: typeDict[str, str] = {}
        self.repo_remotes: typeDict[str, str] = {}
        self.repo_types: typeDict[str, str] = {}
        all_repos = self._load_inventory()
        self.all_inventory_repos: typeList[str] = list(all_repos)
        self.topological_tiers: typeDict[str, int] = compute_dynamic_topological_tiers(
            base_path=pathlibPath(self.base_path),
            repo_name_to_path=self.repo_name_to_path,
            repo_remotes=self.repo_remotes,
            repo_types=self.repo_types,
            seed_tiers=TOPOLOGICAL_TIERS,
        )

        if target_repo:
            if target_repo.lower() in ["active", "active-workspaces", "workspaces"]:
                active_names = self._resolve_active_workspaces()
                self.repos = self._match_active_repos(active_names=active_names)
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
            matched = self._match_active_repos(active_names=active_names)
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
                        remote_url = repo.get("remote", "")
                        if remote_url:
                            self.repo_remotes[repo_name] = remote_url
                        rtype = repo.get("repo_type", "")
                        if rtype:
                            self.repo_types[repo_name] = rtype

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

    def _match_active_repos(self, *, active_names: set) -> typeList[str]:
        """Matches inventory repositories to active workspace names, expanding vault submodules when the vault is active."""
        vault_prefix = f"{self.vault_root.name}/"
        vault_is_active = self.vault_root.name in active_names
        return [
            p for name, p in self.repo_name_to_path.items()
            if name in active_names
            or pathlibPath(p).name in active_names
            or (vault_is_active and p.startswith(vault_prefix))
        ]

    # -----------------------------------------------------------------------------------------------

    def _log(self, message: str, level: str = "info") -> None:
        if hasattr(self.logger, level):
            getattr(self.logger, level)(message)
        else:
            self.logger.info(message)

    def _step(self, repo: str, action: str) -> None:
        print(f"    {repo.ljust(35)} | {action}...")

    def _sort_repos_topologically(self, *, repos: typeList[str]) -> typeList[str]:
        """Orders repositories by dynamically computed dependency tier (libraries -> services -> vault -> sandbox)."""
        tiers = getattr(self, "topological_tiers", TOPOLOGICAL_TIERS)
        return sorted(
            repos,
            key=lambda rel: (
                tiers.get(pathlibPath(rel).name, 3),
                1 if pathlibPath(rel).name == self.vault_root.name else 0,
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
            run_env = dict(osEnviron) if env is None else dict(env)
            run_env["BASTIEN_CALLER_CWD"] = str(cwd)
            run_env["PATH"] = resolve_host_toolchain_path(run_env.get("PATH", ""))
            run_env["FLEET_COMMANDER_PUSH"] = "1"
            run_env["FLEET_COMMANDER_SKIP_HOOK_COMPLIANCE"] = "1"
            run_env["GIT_TERMINAL_PROMPT"] = "0"
            if (
                cmd_list
                and cmd_list[0] == "git"
                and any(arg in _GIT_REMOTE_SUBCOMMANDS for arg in cmd_list[1:])
                and not any("http.https://github.com/.extraheader=" in arg for arg in cmd_list[1:])
            ):
                gh_token = _resolve_github_api_token(commander=self)
                if gh_token:
                    gh_user = _resolve_github_git_user(commander=self)
                    basic_b64 = base64B64encode(f"{gh_user}:{gh_token}".encode("utf-8")).decode("ascii")
                    cmd_list = [
                        "git",
                        "-c",
                        f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic_b64}",
                    ] + cmd_list[1:]
            elif (
                cmd_list
                and cmd_list[0] in ("go", "cargo")
                and "GIT_CONFIG_COUNT" not in run_env
            ):
                gh_token = _resolve_github_api_token(commander=self)
                if gh_token:
                    gh_user = _resolve_github_git_user(commander=self)
                    basic_b64 = base64B64encode(f"{gh_user}:{gh_token}".encode("utf-8")).decode("ascii")
                    run_env["GIT_CONFIG_COUNT"] = "1"
                    run_env["GIT_CONFIG_KEY_0"] = "http.https://github.com/.extraheader"
                    run_env["GIT_CONFIG_VALUE_0"] = f"AUTHORIZATION: basic {basic_b64}"
            result = subprocessRun(
                cmd_list, cwd=cwd, env=run_env, shell=False,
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
        return audit_worktree_safety(
            commander=self,
            repo_path=repo_path,
            repo_name=repo_name,
            status_out=status_out,
        )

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
        if hasattr(self.engine, "errors") and isinstance(self.engine.errors, list):
            self.engine.errors.clear()
        ok = self.engine.validate_isolation_zone(repo_path, repo_name)
        if not ok and hasattr(self.engine, "errors"):
            for err in self.engine.errors:
                self._log(f"[{repo_name}] {err}", "error")
        return ok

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

    def audit_code_and_tests(self, repo_path: pathlibPath, repo_name: str) -> bool:
        """Runs fast mechanical compliance on modified files and enforces 0-removed-tests non-regression."""
        if not osPathIsdir(str(repo_path)):
            return True
        self._step(repo_name, "Auditing modified code compliance & test non-regression")
        from src.auditing.audit_architecture import audit_test_integrity
        from src.auditing.validate_compliance import ComplianceAuditor

        ok = True
        status_out, _ = self._run_command(["git", "status", "--porcelain"], str(repo_path))
        modified_paths: typeList[pathlibPath] = []
        go_files: typeList[str] = []
        for raw_line in status_out.splitlines():
            if not raw_line.strip() or raw_line[:2].strip() == "D":
                continue
            rel = raw_line[3:].strip()
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1].strip()
            rel = rel.strip('"')
            fp = repo_path / rel
            if not fp.is_file():
                continue
            modified_paths.append(fp)
            if (
                fp.suffix.lower() == ".go"
                and "archive" not in fp.parts
                and "integration" not in fp.parts
            ):
                go_files.append(str(fp))

        if go_files:
            if not self.dry_run:
                self._step(repo_name, f"Auto-formatting {len(go_files)} modified Go file(s) (gofmt -w)")
                _, fmt_err = self._run_command(["gofmt", "-w", *go_files], str(repo_path))
                if fmt_err:
                    self._log(f"[{repo_name}] gofmt -w warning: {fmt_err}", "warning")
            else:
                unfmt_out, _ = self._run_command(["gofmt", "-l", *go_files], str(repo_path))
                unfmt = [u.strip() for u in unfmt_out.splitlines() if u.strip()]
                if unfmt:
                    self._step(
                        repo_name,
                        f"[DRY RUN] Would auto-format {len(unfmt)} Go file(s) with gofmt -w",
                    )

        auditor = ComplianceAuditor(workspace_root=pathlibPath(self.base_path))
        paths_to_audit = list(modified_paths)
        seen_audit_paths = {fp.resolve() for fp in paths_to_audit}

        has_python_changes = any(
            fp.suffix.lower() == ".py"
            or fp.name == "pyproject.toml"
            or (fp.name.startswith("requirements") and fp.name.endswith(".txt"))
            for fp in modified_paths
        )
        if has_python_changes:
            for manifest_name in ("requirements.txt", "pyproject.toml"):
                candidate = repo_path / manifest_name
                if candidate.is_file() and candidate.resolve() not in seen_audit_paths:
                    paths_to_audit.append(candidate)
                    seen_audit_paths.add(candidate.resolve())

        has_go_changes = any(fp.suffix.lower() == ".go" or fp.name == "go.mod" for fp in modified_paths)
        if has_go_changes:
            candidate = repo_path / "go.mod"
            if candidate.is_file() and candidate.resolve() not in seen_audit_paths:
                paths_to_audit.append(candidate)
                seen_audit_paths.add(candidate.resolve())

        for fp in paths_to_audit:
            rel = str(fp.relative_to(repo_path))
            violations = auditor.audit_file(fp, strict_imports=True, strict_lean=True)
            if violations:
                for v in violations:
                    self._log(f"[{repo_name}] [{v['rule']}] {rel}:{v['line']} — {v['message']}", "error")
                ok = False

        test_report = audit_test_integrity(repo_path=repo_path)
        for err in test_report.get("errors", []):
            self._log(f"[{repo_name}] [{err['rule']}] {err['message']}", "error")
            ok = False

        return ok

    # -----------------------------------------------------------------------------------------------
    # COMMAND 1: STATUS
    # -----------------------------------------------------------------------------------------------

    def execute_fleet_status(
        self,
        *,
        wait_ci: bool = True,
        local_only: bool = False,
        ci_timeout_sec: int = 900,
    ) -> int:
        """Audits git status, active branch, working tree purity, and GitHub Actions CI/GHCR status."""
        return execute_fleet_status_impl(
            commander=self,
            topological_tiers=self.topological_tiers,
            wait_ci=wait_ci,
            local_only=local_only,
            ci_timeout_sec=ci_timeout_sec,
        )

    # -----------------------------------------------------------------------------------------------

    def execute_github_sync(self) -> int:
        """Idempotently syncs GitHub repository descriptions, topics, and optional FLEET_ACCESS_TOKEN."""
        return execute_github_sync_impl(
            commander=self,
            repo_remotes=self.repo_remotes,
            repo_types=self.repo_types,
        )

    # -----------------------------------------------------------------------------------------------

    def execute_github_pr(
        self,
        *,
        head_branch: str = "develop",
        base_branch: str = "main",
        title: str = "",
        body: str = "",
        prune_dependabot: bool = False,
        prune_restore_tags: bool = False,
        clean_github: bool = False,
        reinit_base: bool = False,
        reinit_sha: str = "",
        wait_ci: bool = True,
        ci_timeout_sec: int = 600,
    ) -> int:
        """Runs CI-gated GitHub remote hygiene and proposes/updates a release PR (head -> base)."""
        return execute_github_pr_impl(
            commander=self,
            repo_remotes=self.repo_remotes,
            head_branch=head_branch,
            base_branch=base_branch,
            title=title,
            body=body,
            prune_dependabot=prune_dependabot,
            prune_restore_tags=prune_restore_tags,
            clean_github=clean_github,
            reinit_base=reinit_base,
            reinit_sha=reinit_sha,
            wait_ci=wait_ci,
            ci_timeout_sec=ci_timeout_sec,
        )

    # -----------------------------------------------------------------------------------------------
    # COMMAND 2: SYNC
    # -----------------------------------------------------------------------------------------------

    def execute_fleet_sync(self) -> None:
        """Pulls latest changes on develop branch and pushes if ahead, strictly skipping dirty repos."""
        execute_fleet_sync_impl(commander=self)

    # -----------------------------------------------------------------------------------------------
    # COMMAND 3: VAULT-SYNC
    # -----------------------------------------------------------------------------------------------

    def execute_vault_sync(self, commit_msg: typeOptional[str] = None) -> None:
        """Performs atomic synchronization across all obsidian-brain submodules and parent pointer."""
        execute_vault_sync_impl(commander=self, commit_msg=commit_msg)

    # -----------------------------------------------------------------------------------------------
    # COMMAND 4: TOPOLOGICAL DEPENDENCY SYNC (Option A Lockfile Sync + Standalone Gate)
    # -----------------------------------------------------------------------------------------------

    def _collect_upstream_develop_shas(self) -> typeDict[str, typeTuple[str, str, bool]]:
        """
        Collects (head_sha, origin_develop_sha, has_unpushed_or_dirty) for all inventory repos.
        Used to enforce topological push ordering and synchronize downstream lockfiles.
        """
        return collect_upstream_develop_shas(commander=self)

    # -----------------------------------------------------------------------------------------------

    def _find_repo_manifests(self, *, repo_path: pathlibPath, filename: str) -> typeList[pathlibPath]:
        """Finds manifest files up to depth 3 while ignoring scratch, integration, and archive trees."""
        return find_repo_manifests(repo_path=repo_path, filename=filename)

    # -----------------------------------------------------------------------------------------------

    def _sync_repo_go_manifests(
        self,
        *,
        repo_path: pathlibPath,
        repo_name: str,
        upstream_shas: typeDict[str, typeTuple[str, str, bool]],
    ) -> bool:
        """Synchronizes stale Bastien-Antigravity go.mod pins and verifies GOWORK=off build."""
        return sync_repo_go_manifests(
            commander=self,
            repo_path=repo_path,
            repo_name=repo_name,
            upstream_shas=upstream_shas,
        )

    # -----------------------------------------------------------------------------------------------

    def _sync_repo_rust_lockfiles(
        self,
        *,
        repo_path: pathlibPath,
        repo_name: str,
        upstream_shas: typeDict[str, typeTuple[str, str, bool]],
    ) -> bool:
        """Synchronizes stale Bastien-Antigravity git pins in Cargo.lock without workspace path overrides."""
        return sync_repo_rust_lockfiles(
            commander=self,
            repo_path=repo_path,
            repo_name=repo_name,
            upstream_shas=upstream_shas,
        )

    # -----------------------------------------------------------------------------------------------

    def _sync_repo_python_and_ffi_locks(
        self,
        *,
        repo_path: pathlibPath,
        repo_name: str,
        upstream_shas: typeDict[str, typeTuple[str, str, bool]],
    ) -> bool:
        """Synchronizes exact commit SHAs in fleet-ffi.lock, requirements*.txt, and pyproject.toml."""
        return sync_repo_python_and_ffi_locks(
            commander=self,
            repo_path=repo_path,
            repo_name=repo_name,
            upstream_shas=upstream_shas,
        )

    # -----------------------------------------------------------------------------------------------

    def sync_repo_dependencies(
        self,
        *,
        repo_path: pathlibPath,
        repo_name: str,
        upstream_shas: typeDict[str, typeTuple[str, str, bool]],
    ) -> bool:
        """Runs Go, Rust, Python, and FFI cross-repo lockfile synchronization and standalone build checks."""
        if self.skip_dep_sync:
            return True
        go_ok = self._sync_repo_go_manifests(repo_path=repo_path, repo_name=repo_name, upstream_shas=upstream_shas)
        if not go_ok:
            return False
        rust_ok = self._sync_repo_rust_lockfiles(repo_path=repo_path, repo_name=repo_name, upstream_shas=upstream_shas)
        if not rust_ok:
            return False
        return self._sync_repo_python_and_ffi_locks(
            repo_path=repo_path,
            repo_name=repo_name,
            upstream_shas=upstream_shas,
        )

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
        return validate_tag_matches_version(
            tag=self.tag,
            allow_tag_mismatch=self.allow_tag_mismatch,
            repo_path=repo_path,
        )

    # -----------------------------------------------------------------------------------------------

    def verify_repo_unit_tests(self, *, repo_path: pathlibPath, repo_name: str) -> bool:
        """Executes CI-aligned polyglot unit tests locally before committing or pushing."""
        report = run_repo_ci_preflight(
            repo_path=repo_path,
            repo_name=repo_name,
            workspace_root=pathlibPath(self.base_path),
            step_cb=self._step,
        )
        for adv in report.get("advisories", []):
            self._log(f"[{repo_name}] [{adv['rule']}] {adv['message']}", "warning")
        for err in report.get("errors", []):
            self._log(f"[{repo_name}] [{err['rule']}] {err['message']}", "error")
        return bool(report.get("passed", False))

    # -----------------------------------------------------------------------------------------------

    def _push_with_rebase_fallback(
        self,
        *,
        repo_path: pathlibPath,
        name: str,
        branch: str,
    ) -> bool:
        """Pushes to origin/<branch>, safely rebasing and re-verifying lockfiles on non-fast-forward."""
        repo_path_str = str(repo_path)
        self._step(name, f"Pushing to origin {branch}")
        _, push_err = self._run_command(["git", "push", "origin", branch], repo_path_str)
        if not push_err:
            return True

        if "fetch first" in push_err or "non-fast-forward" in push_err:
            self._step(name, f"Remote {branch} ahead; rebasing onto origin/{branch}")
            _, rebase_err = self._run_command(["git", "pull", "--rebase", "origin", branch], repo_path_str)
            if rebase_err:
                self._run_command(["git", "rebase", "--abort"], repo_path_str)
                self._log(f"[{name}] Rebase conflict (aborted cleanly): {rebase_err}", "error")
                return False

            dep_ok = self.sync_repo_dependencies(
                repo_path=repo_path,
                repo_name=name,
                upstream_shas=self._collect_upstream_develop_shas(),
            )
            if not dep_ok:
                self._log(f"[{name}] Post-rebase dependency sync / build failed.", "error")
                return False

            if not self.skip_tests and name not in self.excluded_repos:
                if not self.verify_repo_unit_tests(repo_path=repo_path, repo_name=name):
                    self._log(f"[{name}] Post-rebase CI unit test gate failed.", "error")
                    return False

            post_status, _ = self._run_command(["git", "status", "--porcelain"], repo_path_str)
            if post_status.strip():
                self._step(name, "Committing lockfile updates after rebase")
                self._run_command(["git", "add", "."], repo_path_str)
                _, post_commit_err = self._run_command(
                    ["git", "commit", "-m", "chore(deps): sync lockfiles after rebase"],
                    repo_path_str,
                )
                if post_commit_err:
                    self._log(f"[{name}] Post-rebase commit failed: {post_commit_err}", "error")
                    return False

            self._step(name, f"Retrying push to origin {branch}")
            _, retry_err = self._run_command(["git", "push", "origin", branch], repo_path_str)
            if retry_err:
                self._log(f"[{name}] Push failed after rebase: {retry_err}", "error")
                return False
            return True

        self._log(f"[{name}] Push failed: {push_err}", "error")
        return False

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
            tier = self.topological_tiers.get(name, 3)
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
                code_ok = self.audit_code_and_tests(repo_path, name)

                if not (docs_ok and arch_ok and iso_ok and code_ok):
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

            # Inspect working tree status and ahead commits BEFORE mutating Git index
            status, _ = self._run_command(["git", "status", "--porcelain"], repo_path_str)
            if self.staged_only:
                staged_out, _ = self._run_command(["git", "diff", "--cached", "--name-only"], repo_path_str)
                has_changes = bool(staged_out.strip())
                safety_status = "\n".join(
                    line for line in status.splitlines()
                    if len(line) >= 2 and line[0] not in (" ", "?")
                )
            else:
                has_changes = bool(status.strip())
                safety_status = status

            local_head, _ = self._run_command(["git", "rev-parse", "HEAD"], repo_path_str)
            remote_head, rem_err = self._run_command(["git", "rev-parse", f"origin/{branch}"], repo_path_str)
            has_unpushed_commits = bool(local_head) and (bool(rem_err) or local_head != remote_head)

            if has_changes and not self._audit_worktree_safety(repo_path, name, safety_status):
                results.append(f"{name}: [ERROR] Unsafe working tree files (QUARANTINED)")
                continue

            if self.dry_run:
                if (has_changes or has_unpushed_commits) and not self.skip_tests and not is_excluded:
                    self._step(name, "[DRY RUN] Would run CI-aligned pre-push unit tests")
                if has_changes:
                    if self.staged_only:
                        self._step(name, "[DRY RUN] Would commit pre-staged changes (--staged-only) and push")
                    else:
                        self._step(name, "[DRY RUN] Would stage, commit, and push changes")
                    results.append(f"{name}: [DRY-RUN] Would push to {branch}")
                elif has_unpushed_commits:
                    self._step(name, "[DRY RUN] Would push unpushed local commit(s)")
                    results.append(f"{name}: [DRY-RUN] Would push to {branch}")
                else:
                    if self.staged_only and status.strip():
                        self._step(name, "[DRY RUN] Leaving unstaged edits untouched (--staged-only)")
                    results.append(f"{name}: [OK] No changes")
                continue

            if (has_changes or has_unpushed_commits) and not self.skip_tests and not is_excluded:
                if not self.verify_repo_unit_tests(repo_path=repo_path, repo_name=name):
                    self._log(f"[{name}] Failed pre-push CI unit test gate. Commit/push blocked.", "error")
                    results.append(f"{name}: [ERROR] Pre-push unit tests failed (QUARANTINED)")
                    continue

            commit_ok = True
            pushed_any = False
            if has_changes:
                if self.staged_only:
                    self._step(name, "Using pre-staged index changes (--staged-only)")
                else:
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
            elif self.staged_only and status.strip():
                self._step(name, "Leaving unstaged edits untouched (--staged-only)")

            if commit_ok and (has_changes or has_unpushed_commits):
                pushed_any = self._push_with_rebase_fallback(
                    repo_path=repo_path,
                    name=name,
                    branch=branch,
                )
                if pushed_any:
                    upstream_shas = self._collect_upstream_develop_shas()
                else:
                    results.append(f"{name}: [ERROR] Push failed")
                    commit_ok = False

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
                    if pushed_any:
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
        choices=["status", "sync", "sync-deps", "vault-sync", "push", "github-sync", "pr"],
        help="Action to perform: status, sync, sync-deps, vault-sync, push, github-sync, pr (default: status)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Simulate operations without making changes")
    parser.add_argument("--repo", "-r", type=str, help="Target a specific repository (or 'active' for workspace repos)")
    parser.add_argument("--fleet", action="store_true", help="Explicitly target the entire fleet")
    parser.add_argument("--message", "-m", type=str, help="Commit message")
    parser.add_argument("--tag", "-t", type=str, help="Attach a Git tag to the commit and push it")
    parser.add_argument("--force-tag", action="store_true", help="Allow --tag to differ from VERSION.txt (v<semver>)")
    parser.add_argument("--skip-dep-sync", action="store_true", help="Skip automatic Go/Rust lockfile sync and standalone build checks")
    parser.add_argument("--skip-tests", action="store_true", help="Emergency opt-out: skip CI-aligned pre-push unit test gate")
    parser.add_argument("--staged-only", action="store_true", help="For push: commit only pre-staged Git index changes instead of running 'git add .'")
    parser.add_argument("--no-wait-ci", action="store_true", help="For status/pr: skip waiting for GitHub Actions completion")
    parser.add_argument("--local-only", action="store_true", help="For status: check local git state only without calling GitHub Actions API")
    parser.add_argument("--ci-timeout", type=int, default=900, help="For status/pr: max seconds to wait for GitHub Actions CI/GHCR completion (default: 900)")
    parser.add_argument("--head", type=str, default="develop", help="For pr: source head branch (default: develop)")
    parser.add_argument("--base", type=str, default="main", help="For pr: target base branch (default: main)")
    parser.add_argument("--title", type=str, default="", help="For pr: custom Pull Request title")
    parser.add_argument("--body", type=str, default="", help="For pr: custom Pull Request body")
    parser.add_argument("--prune-dependabot", action="store_true", help="For pr: close superseded Dependabot PRs and delete dependabot/* branches")
    parser.add_argument("--prune-restore-tags", action="store_true", help="For pr: delete temporary restore* tags remotely & locally (preserves v* tags)")
    parser.add_argument("--clean-github", action="store_true", help="For pr: full GitHub hygiene (Dependabot, restore tags, draft releases, stale caches, obsolete runs, metadata)")
    parser.add_argument("--reinit-base", action="store_true", help="For pr (--repo only): cleanly re-initialize base branch to head's initial root commit while preserving branch protection")
    parser.add_argument("--reinit-sha", type=str, default="", help="For pr (--reinit-base): optional explicit ancestor commit SHA for base branch re-initialization")

    args = parser.parse_args()

    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    base_dir = str(workspace_root)

    app_cfg = None
    try:
        app_cfg = get_config()
    except Exception as cfg_err:
        get_logger("FleetCommander").warning(f"FleetCommander : Proceeding without AppConfig ({cfg_err})")

    commander = FleetCommander(
        base_dir,
        config=app_cfg,
        dry_run=args.dry_run,
        target_repo=args.repo,
        is_fleet=args.fleet,
        commit_msg=args.message,
        tag=args.tag,
        allow_tag_mismatch=args.force_tag,
        skip_dep_sync=args.skip_dep_sync,
        staged_only=args.staged_only,
        skip_tests=args.skip_tests,
    )

    def _dispatch_action() -> None:
        if args.action == "status":
            failures = commander.execute_fleet_status(
                wait_ci=not args.no_wait_ci,
                local_only=args.local_only,
                ci_timeout_sec=args.ci_timeout,
            )
            if failures > 0:
                sysExit(1)
        elif args.action == "sync":
            commander.execute_fleet_sync()
        elif args.action == "sync-deps":
            failures = commander.execute_sync_deps()
            if failures > 0:
                sysExit(1)
        elif args.action == "vault-sync":
            commander.execute_vault_sync(commit_msg=args.message)
        elif args.action == "github-sync":
            failures = commander.execute_github_sync()
            if failures > 0:
                sysExit(1)
        elif args.action == "pr":
            failures = commander.execute_github_pr(
                head_branch=args.head,
                base_branch=args.base,
                title=args.title,
                body=args.body,
                prune_dependabot=args.prune_dependabot,
                prune_restore_tags=args.prune_restore_tags,
                clean_github=args.clean_github,
                reinit_base=args.reinit_base,
                reinit_sha=args.reinit_sha,
                wait_ci=not args.no_wait_ci,
                ci_timeout_sec=args.ci_timeout,
            )
            if failures > 0:
                sysExit(1)
        elif args.action == "push":
            try:
                failures = commander.execute_fleet_push()
            except ValueError:
                sysExit(1)
            if failures > 0:
                sysExit(1)

    mutating_actions = {"sync", "sync-deps", "vault-sync", "push"}
    if args.action in mutating_actions and not args.dry_run:
        try:
            with FleetWorkspaceLock(workspace_root=workspace_root, action=args.action, logger=commander.logger):
                _dispatch_action()
        except RuntimeError as lock_err:
            commander._log(str(lock_err), "error")
            sysExit(1)
    else:
        _dispatch_action()


if __name__ == "__main__":
    main()
