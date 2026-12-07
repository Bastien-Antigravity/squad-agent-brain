#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Topological cross-repository Go go.mod/go.sum and Rust Cargo.lock synchronization and
standalone GOWORK=off build verification extracted from FleetCommander.

DATA FLOW:
1. Collects upstream HEAD and origin/develop SHAs across all inventory git repositories.
2. Discovers go.mod and Cargo.lock manifests up to depth 3 inside each target repository.
3. Updates stale Bastien-Antigravity pins and runs standalone GOWORK=off build verification.

KEY PARAMETERS:
- commander: FleetCommander instance providing base_path, dry_run, single_mode, _run_command, _log, and _step.
"""

from os import environ as osEnviron
from os.path import join as osPathJoin
from pathlib import Path as pathlibPath
from re import findall as reFindall, match as reMatch
from typing import Any as typeAny, Dict as typeDict, List as typeList, Tuple as typeTuple

# -----------------------------------------------------------------------------------------------


def collect_upstream_develop_shas(*, commander: typeAny) -> typeDict[str, typeTuple[str, str, bool]]:
    """Collects (head_sha, origin_develop_sha, has_unpushed_or_dirty) for all inventory repos."""
    shas: typeDict[str, typeTuple[str, str, bool]] = {}
    for repo_name, rel_path in commander.repo_name_to_path.items():
        repo_dir = pathlibPath(osPathJoin(commander.base_path, rel_path))
        if not (repo_dir / ".git").exists():
            continue
        head_sha, head_err = commander._run_command(["git", "rev-parse", "HEAD"], str(repo_dir))
        if head_err or not head_sha:
            continue
        remote_sha, rem_err = commander._run_command(["git", "rev-parse", "origin/develop"], str(repo_dir))
        if rem_err or not remote_sha:
            remote_sha = head_sha
        status_out, _ = commander._run_command(["git", "status", "--porcelain"], str(repo_dir))
        has_unpushed = (head_sha != remote_sha) or bool(status_out.strip())
        shas[repo_name] = (head_sha, remote_sha, has_unpushed)
    return shas


# -----------------------------------------------------------------------------------------------


def find_repo_manifests(*, repo_path: pathlibPath, filename: str) -> typeList[pathlibPath]:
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


def sync_repo_go_manifests(
    *,
    commander: typeAny,
    repo_path: pathlibPath,
    repo_name: str,
    upstream_shas: typeDict[str, typeTuple[str, str, bool]],
) -> bool:
    """Synchronizes stale Bastien-Antigravity go.mod pins and verifies GOWORK=off build."""
    go_mods = find_repo_manifests(repo_path=repo_path, filename="go.mod")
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
            commander._log(f"[{repo_name}] Failed to read {go_mod}: {e}", "error")
            return False

        stale_deps: typeList[typeTuple[str, str, str]] = []
        pending_unpushed_deps: typeList[str] = []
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
            if commander.single_mode and has_unpushed:
                commander._log(
                    f"[{repo_name}] Upstream library '{dep_repo}' has unpushed commits or local edits. "
                    f"Push '{dep_repo}' first or run '--fleet' topological push.",
                    "error",
                )
                return False

            if not commander.single_mode and has_unpushed and commander.dry_run:
                if dep_repo not in pending_unpushed_deps:
                    pending_unpushed_deps.append(dep_repo)
                    commander._step(
                        repo_name,
                        f"[DRY RUN] Would bump {mod_dir.name}/go.mod: {dep_repo} ({dep_ver}) -> <pending {dep_repo} push>",
                    )
                continue

            short_sha = remote_sha[:12]
            if short_sha not in dep_ver:
                stale_deps.append((dep_repo, dep_ver, remote_sha))

        bumped = False
        for dep_repo, dep_ver, remote_sha in stale_deps:
            if commander.dry_run:
                commander._step(
                    repo_name,
                    f"[DRY RUN] Would bump {mod_dir.name}/go.mod: {dep_repo} ({dep_ver}) -> {remote_sha[:12]}",
                )
                continue
            commander._step(repo_name, f"Syncing {mod_dir.name}/go.mod: {dep_repo} -> {remote_sha[:12]}")
            _, get_err = commander._run_command(
                ["go", "get", f"github.com/Bastien-Antigravity/{dep_repo}@{remote_sha}"],
                str(mod_dir),
                env=go_env,
            )
            if get_err:
                commander._log(f"[{repo_name}] go get {dep_repo}@{remote_sha[:12]} failed: {get_err}", "error")
                return False
            bumped = True

        if bumped and not commander.dry_run:
            _, tidy_err = commander._run_command(["go", "mod", "tidy"], str(mod_dir), env=go_env)
            if tidy_err:
                commander._log(f"[{repo_name}] go mod tidy failed in {mod_dir}: {tidy_err}", "error")
                return False

        if commander.dry_run and (stale_deps or pending_unpushed_deps):
            commander._step(
                repo_name,
                f"[DRY RUN] Standalone GOWORK=off build deferred in {mod_dir.name} (run sync-deps first)",
            )
            continue

        if repo_name == "microservice-toolbox" and mod_dir == repo_path:
            build_cmd = ["go", "build", "./go/..."]
        else:
            build_cmd = ["go", "build", "./..."]

        commander._step(repo_name, f"Verifying standalone Go build ({mod_dir.name})")
        _, build_err = commander._run_command(build_cmd, str(mod_dir), env=go_env)
        if build_err:
            commander._log(f"[{repo_name}] Standalone GOWORK=off build failed in {mod_dir}: {build_err}", "error")
            return False

        if repo_name == "sandbox-testing" and mod_dir.name == "go":
            commander._step(repo_name, "Verifying standalone scenario compilation")
            _, test_err = commander._run_command(
                ["go", "test", "-c", "-o", "/dev/null", "."],
                str(mod_dir),
                env=go_env,
            )
            if test_err:
                commander._log(f"[{repo_name}] Scenario test compile failed: {test_err}", "error")
                return False

    return True


# -----------------------------------------------------------------------------------------------


def sync_repo_rust_lockfiles(
    *,
    commander: typeAny,
    repo_path: pathlibPath,
    repo_name: str,
    upstream_shas: typeDict[str, typeTuple[str, str, bool]],
) -> bool:
    """Synchronizes stale Bastien-Antigravity git pins in Cargo.lock without workspace path overrides."""
    cargo_locks = find_repo_manifests(repo_path=repo_path, filename="Cargo.lock")
    if not cargo_locks:
        return True

    for cargo_lock in cargo_locks:
        crate_dir = cargo_lock.parent
        try:
            content = cargo_lock.read_text(encoding="utf-8")
        except OSError as e:
            commander._log(f"[{repo_name}] Failed to read {cargo_lock}: {e}", "error")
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
            if commander.single_mode and has_unpushed:
                commander._log(
                    f"[{repo_name}] Upstream Rust crate '{dep_repo}' has unpushed commits or local edits. "
                    f"Push '{dep_repo}' first or run '--fleet' topological push.",
                    "error",
                )
                return False
            if not commander.single_mode and has_unpushed and commander.dry_run:
                commander._step(
                    repo_name,
                    f"[DRY RUN] Would update {crate_dir.name}/Cargo.lock: "
                    f"{pkg_name} ({locked_sha[:12]} -> <pending {dep_repo} push>)",
                )
                continue
            if remote_sha and locked_sha != remote_sha:
                stale_pkgs.append((pkg_name, dep_repo, locked_sha, remote_sha))

        for pkg_name, dep_repo, locked_sha, remote_sha in stale_pkgs:
            if commander.dry_run:
                commander._step(
                    repo_name,
                    f"[DRY RUN] Would update {crate_dir.name}/Cargo.lock: "
                    f"{pkg_name} ({locked_sha[:12]} -> {remote_sha[:12]})",
                )
                continue
            commander._step(repo_name, f"Updating {crate_dir.name}/Cargo.lock: {pkg_name} -> {remote_sha[:12]}")
            _, cargo_err = commander._run_command(
                ["cargo", "update", "--config", "paths=[]", "-p", pkg_name],
                str(crate_dir),
            )
            if cargo_err:
                commander._log(f"[{repo_name}] cargo update -p {pkg_name} failed: {cargo_err}", "error")
                return False

    return True
