#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Provides isolated git worktree patch verification, toolchain selection, upstream dependency
connectivity probing, and Watchdog REST restart dispatch helpers for AutoRepairCoordinator.

DATA FLOW:
1. Resolves repository git roots inside workspace_root and applies unified diffs cleanly.
2. Creates detached temporary git worktrees in /tmp to execute Go/Rust/Python test suites safely.
3. Probes upstream listeners (timescale_db, nats, config_server) and triggers watchdog restarts.

KEY PARAMETERS:
- git_root: Enclosing repository root path.
- diff_text: Validated unified diff text.
- capabilities: RuntimeCapabilities describing writable workspace and detected toolchains.
"""

from json import dumps as jsonDumps
from os import getpid as osGetpid
from pathlib import Path as pathlibPath
from shutil import rmtree as shutilRmtree
from socket import create_connection as socketCreateConnection
from subprocess import (
    DEVNULL as subprocessDevnull,
    PIPE as subprocessPipe,
    STDOUT as subprocessStdout,
    CompletedProcess as subprocessCompletedProcess,
    run as subprocessRun,
)
from tempfile import gettempdir as tempfileGettempdir
from typing import Any as typeAny, List as typeList, Optional as typeOptional, Tuple as typeTuple
from urllib.error import URLError as urllibErrorUrlError
from urllib.request import Request as urllibRequestRequest, urlopen as urllibRequestUrlopen

from .autorepair_models import RuntimeCapabilities, validate_proposed_diff

# -----------------------------------------------------------------------------------------------


def resolve_git_root(*, workspace_root: pathlibPath, repo_dir: pathlibPath) -> typeTuple[typeOptional[pathlibPath], pathlibPath]:
    """Resolves the enclosing git repository root inside workspace_root and its relative service subdir."""
    res = subprocessRun(
        ["git", "-C", str(repo_dir), "rev-parse", "--show-toplevel"],
        stdout=subprocessPipe,
        stderr=subprocessDevnull,
        text=True,
        timeout=10,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return None, pathlibPath(".")
    git_root = pathlibPath(res.stdout.strip()).resolve()
    try:
        git_root.relative_to(workspace_root.resolve())
        rel_subdir = repo_dir.resolve().relative_to(git_root)
    except ValueError:
        return None, pathlibPath(".")
    return git_root, rel_subdir


# -----------------------------------------------------------------------------------------------


def apply_patch_in_dir(*, git_root: pathlibPath, diff_text: str) -> subprocessCompletedProcess:
    """Applies a unified diff at git_root, handling workspace-prefixed paths (-p2 / -p3) cleanly."""
    cmd = ["git", "apply", "--whitespace=nowarn", "-"]
    nested_prefix = f"{git_root.parent.name}/{git_root.name}/"
    if f"--- a/{nested_prefix}" in diff_text and f"+++ b/{nested_prefix}" in diff_text:
        cmd = ["git", "apply", "-p3", "--whitespace=nowarn", "-"]
    elif f"--- a/{git_root.name}/" in diff_text and f"+++ b/{git_root.name}/" in diff_text:
        cmd = ["git", "apply", "-p2", "--whitespace=nowarn", "-"]
    return subprocessRun(
        cmd,
        cwd=str(git_root),
        input=diff_text,
        stdout=subprocessPipe,
        stderr=subprocessStdout,
        text=True,
        timeout=20,
    )


# -----------------------------------------------------------------------------------------------


def select_verification_command(*, repo_dir: pathlibPath, capabilities: RuntimeCapabilities) -> typeOptional[typeList[str]]:
    """Selects the native test verification command matching the repository language and detected toolchains."""
    if (repo_dir / "go.mod").is_file() and "go" in capabilities.toolchains:
        return [capabilities.toolchains["go"], "test", "-count=1", "./..."]
    if (repo_dir / "Cargo.toml").is_file() and "cargo" in capabilities.toolchains:
        return [capabilities.toolchains["cargo"], "test"]
    if "pytest" in capabilities.toolchains and (repo_dir / "tests").is_dir():
        return [capabilities.toolchains["pytest"], "-q"]
    if "python3" in capabilities.toolchains and (repo_dir / "tests").is_dir():
        return [capabilities.toolchains["python3"], "-m", "unittest", "discover", "-s", "tests"]
    return None


# -----------------------------------------------------------------------------------------------


def verify_patch_in_worktree(
    *,
    workspace_root: pathlibPath,
    capabilities: RuntimeCapabilities,
    repo_dir: typeOptional[pathlibPath],
    service_name: str,
    diff_text: str,
    incident_id: str,
    worktree_seq: int,
) -> typeTuple[bool, str]:
    """Verifies a candidate unified diff inside an isolated temporary git worktree without mutating HEAD."""
    if not diff_text.strip() or not capabilities.workspace_writable or not capabilities.git_available:
        return False, "Skipped isolated verification: writable workspace or git unavailable."

    if repo_dir is None:
        return False, f"No repository directory found for service '{service_name}'."
    git_root, rel_subdir = resolve_git_root(workspace_root=workspace_root, repo_dir=repo_dir)
    if git_root is None:
        return False, f"No independent git repository found for service '{service_name}'."

    diff_ok, diff_reason, _ = validate_proposed_diff(diff_text, git_root, repo_dir)
    if not diff_ok:
        return False, f"Patch safety gate rejected candidate diff: {diff_reason}"

    tmp_base = pathlibPath(tempfileGettempdir()) / f"squad-autorepair-{incident_id}-{osGetpid()}-{worktree_seq}"
    worktree_added = False
    try:
        add_res = subprocessRun(
            ["git", "worktree", "add", "--detach", str(tmp_base), "HEAD"],
            cwd=str(git_root),
            stdout=subprocessPipe,
            stderr=subprocessStdout,
            text=True,
            timeout=30,
        )
        if add_res.returncode != 0:
            return False, f"git worktree add failed: {add_res.stdout.strip()}"
        worktree_added = True

        apply_res = apply_patch_in_dir(git_root=tmp_base, diff_text=diff_text)
        if apply_res.returncode != 0:
            return False, f"Candidate diff rejected by git apply: {apply_res.stdout.strip()}"

        target_test_dir = tmp_base / rel_subdir if str(rel_subdir) != "." else tmp_base
        test_cmd = select_verification_command(repo_dir=target_test_dir, capabilities=capabilities)
        if not test_cmd:
            return False, "No test toolchain available for isolated verification."

        test_res = subprocessRun(
            test_cmd,
            cwd=str(target_test_dir),
            stdout=subprocessPipe,
            stderr=subprocessStdout,
            text=True,
            timeout=120,
        )
        output = test_res.stdout.strip()[-2000:]
        return test_res.returncode == 0, output
    except Exception as e:
        return False, f"Isolated worktree verification error: {e}"
    finally:
        if worktree_added:
            subprocessRun(
                ["git", "worktree", "remove", "--force", str(tmp_base)],
                cwd=str(git_root),
                stdout=subprocessDevnull,
                stderr=subprocessDevnull,
            )
        shutilRmtree(tmp_base, ignore_errors=True)
        subprocessRun(
            ["git", "worktree", "prune"],
            cwd=str(git_root),
            stdout=subprocessDevnull,
            stderr=subprocessDevnull,
        )


# -----------------------------------------------------------------------------------------------


def check_upstream_dependencies(*, config: typeAny) -> typeTuple[bool, str]:
    """Checks configured upstream dependency listeners cleanly before restarting a Tier 3 service."""
    if not config:
        return True, "No AppConfig attached"
    for dep in ("timescale_db", "nats", "config_server"):
        try:
            addr = config.get_listen_addr(dep)
            host, port_str = addr.rsplit(":", 1)
            with socketCreateConnection((host, int(port_str)), timeout=1.5):
                pass
        except Exception as e:
            return False, f"Upstream dependency '{dep}' unreachable ({e})"
    return True, "All upstream dependencies reachable"


# -----------------------------------------------------------------------------------------------


def trigger_watchdog_restart(*, watchdog_rest_url: str, service_name: str) -> typeTuple[bool, str]:
    """Dispatches a service restart POST request to the local Watchdog REST endpoint."""
    if not watchdog_rest_url:
        return False, "Watchdog REST URL unavailable in current runtime configuration."
    url = f"{watchdog_rest_url}/api/v1/watchdog/restart"
    body = jsonDumps({"name": service_name}).encode("utf-8")
    req = urllibRequestRequest(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllibRequestUrlopen(req, timeout=5) as resp:
            resp_body = resp.read().decode("utf-8", errors="replace")
            return resp.status < 300, resp_body
    except (urllibErrorUrlError, TimeoutError, OSError) as e:
        return False, f"Watchdog restart call failed: {e}"
