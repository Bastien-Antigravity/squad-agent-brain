#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Concurrent GitHub Actions CI and chained GHCR workflow_run status resolver and bounded
completion waiter for FleetCommander (`./fleet.sh git-status`).
Boundary failure policy: Fail-Fast + Bounded HTTP Timeout (15s per API call, bounded wait deadline).

DATA FLOW:
1. Input: Target repository entries (name, path, target SHA, commit age, unpushed flag).
2. Logic: Queries GitHub REST API `/actions/runs?head_sha=<sha>` concurrently across repositories
   that declare `.github/workflows/{ci,docker-publish}.yml`, filters out Dependabot `dynamic`
   events, deduplicates re-runs, and polls active or freshly-spawning CI/GHCR runs until settled.
3. Output: Per-repo status dictionary (`label`, `ok`, `pending`) and list of failed run tuples.

KEY PARAMETERS:
- commander: FleetCommander instance supplying repo remotes, config, and git helpers.
- repo_entries: List of repo metadata dictionaries collected by execute_fleet_status_impl.
- wait_ci: When True, waits for queued/in-progress/spawning CI and chained GHCR runs to complete.
- timeout_sec: Maximum seconds to wait for GitHub Actions completion (default 900).
- poll_interval_sec: Seconds between polling passes (default 10).
"""

from concurrent.futures import ThreadPoolExecutor as futuresThreadPoolExecutor, as_completed as futuresAsCompleted
from datetime import datetime as dtDateTime, timezone as dtTimezone
from json import loads as jsonLoads
from pathlib import Path as pathlibPath
from time import monotonic as timeMonotonic, sleep as timeSleep
from typing import Any as typeAny, Callable as typeCallable, Dict as typeDict, List as typeList, Optional as typeOptional, Tuple as typeTuple
from urllib.error import HTTPError as urllibHTTPError, URLError as urllibURLError
from urllib.request import Request as urllibRequest, urlopen as urllibUrlopen

from src.fleet.github_sync import (
    _GITHUB_API_BASE,
    _GITHUB_HTTP_TIMEOUT_SEC,
    _TLS_CONTEXT,
    _resolve_github_api_token,
    _resolve_owner_repo,
)

# -----------------------------------------------------------------------------------------------

_TRACKED_EVENTS = frozenset({"push", "workflow_run", "workflow_dispatch"})
_SUCCESS_CONCLUSIONS = frozenset({"success", "neutral"})
_SPAWN_GRACE_SEC = 45.0
_FRESH_COMMIT_WINDOW_SEC = 180.0
_GHCR_HANDOFF_WINDOW_SEC = 90.0

# -----------------------------------------------------------------------------------------------


def _parse_iso_age_sec(*, iso_ts: str, now_ts: float) -> float:
    """Returns elapsed seconds since an ISO-8601 UTC timestamp, or a large value if unparseable."""
    if not iso_ts:
        return 999999.0
    try:
        parsed = dtDateTime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dtTimezone.utc)
        return max(0.0, now_ts - parsed.timestamp())
    except ValueError:
        return 999999.0


# -----------------------------------------------------------------------------------------------


def _fetch_repo_workflow_runs(
    *,
    slug: str,
    head_sha: str,
    token: str,
) -> typeTuple[typeOptional[typeList[typeDict[str, typeAny]]], typeOptional[str]]:
    """Fetches GitHub Actions workflow runs for an exact commit SHA with a bounded timeout."""
    url = f"{_GITHUB_API_BASE}/repos/{slug}/actions/runs?head_sha={head_sha}&per_page=30"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Bastien-Antigravity-FleetCommander",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllibRequest(url, method="GET", headers=headers)
    try:
        with urllibUrlopen(req, timeout=_GITHUB_HTTP_TIMEOUT_SEC, context=_TLS_CONTEXT) as resp:
            payload = jsonLoads(resp.read().decode("utf-8", errors="replace"))
            raw_runs = payload.get("workflow_runs", []) if isinstance(payload, dict) else []
            return raw_runs, None
    except urllibHTTPError as err:
        return None, f"HTTP {err.code}"
    except (urllibURLError, OSError, ValueError) as err:
        return None, str(err)


# -----------------------------------------------------------------------------------------------


def _dedupe_tracked_runs(*, raw_runs: typeList[typeDict[str, typeAny]]) -> typeList[typeDict[str, typeAny]]:
    """Filters out Dependabot dynamic events and keeps the newest attempt per workflow name."""
    by_name: typeDict[str, typeDict[str, typeAny]] = {}
    for run in raw_runs:
        if run.get("event") not in _TRACKED_EVENTS:
            continue
        wf_name = str(run.get("name") or run.get("workflow_id") or "workflow")
        rank = (int(run.get("id") or 0), int(run.get("run_attempt") or 0))
        prev = by_name.get(wf_name)
        if prev is None or rank > (int(prev.get("id") or 0), int(prev.get("run_attempt") or 0)):
            by_name[wf_name] = run
    return list(by_name.values())


# -----------------------------------------------------------------------------------------------


def _is_docker_workflow(*, run: typeDict[str, typeAny]) -> bool:
    """Returns True when a workflow run represents the chained GHCR Docker publish pipeline."""
    name_l = str(run.get("name") or "").lower()
    return run.get("event") == "workflow_run" or "docker" in name_l or "ghcr" in name_l


# -----------------------------------------------------------------------------------------------


def _format_run_token(*, prefix: str, run: typeDict[str, typeAny]) -> typeTuple[str, bool]:
    """Formats a compact status token and ok flag for a single completed or active workflow run."""
    status = str(run.get("status") or "")
    conclusion = str(run.get("conclusion") or "")
    if status != "completed":
        return f"{prefix}:{status.upper() or 'RUNNING'}", False
    if conclusion in _SUCCESS_CONCLUSIONS:
        return f"{prefix}:OK", True
    if conclusion == "skipped":
        return f"{prefix}:SKIP", False
    return f"{prefix}:FAIL", False


# -----------------------------------------------------------------------------------------------


def evaluate_repo_ci_state(
    *,
    repo_name: str,
    has_ci: bool,
    has_docker: bool,
    commit_age_sec: float,
    elapsed_sec: float,
    ghcr_wait_started_at: typeOptional[float],
    now_mono: float,
    now_epoch: float,
    raw_runs: typeOptional[typeList[typeDict[str, typeAny]]],
    api_err: typeOptional[str],
) -> typeTuple[typeDict[str, typeAny], typeList[typeTuple[str, str, str]], typeOptional[float]]:
    """Evaluates whether a repository's CI & GHCR workflows are pending, passing, or failing."""
    if api_err is not None or raw_runs is None:
        return (
            {"label": f"CI:ERR({api_err or 'API'})", "ok": False, "pending": False},
            [(repo_name, "GitHub API", api_err or "unreachable")],
            ghcr_wait_started_at,
        )

    runs = _dedupe_tracked_runs(raw_runs=raw_runs)
    ci_runs = [r for r in runs if not _is_docker_workflow(run=r)]
    docker_runs = [r for r in runs if _is_docker_workflow(run=r)]

    active = [r for r in runs if r.get("status") != "completed"]
    if active:
        tokens = [
            _format_run_token(prefix="GHCR" if _is_docker_workflow(run=r) else "CI", run=r)[0]
            for r in active
        ]
        return {"label": " ".join(tokens), "ok": False, "pending": True}, [], ghcr_wait_started_at

    if has_ci and not ci_runs:
        if commit_age_sec < _FRESH_COMMIT_WINDOW_SEC and elapsed_sec < _SPAWN_GRACE_SEC:
            return {"label": "CI:SPAWNING", "ok": False, "pending": True}, [], ghcr_wait_started_at
        return (
            {"label": "CI:MISSING", "ok": False, "pending": False},
            [(repo_name, "Fleet CI", "No workflow run found for HEAD SHA")],
            ghcr_wait_started_at,
        )

    ci_ok = all(r.get("conclusion") in _SUCCESS_CONCLUSIONS for r in ci_runs) if ci_runs else True
    if has_docker and ci_ok and not docker_runs:
        ci_updated = max(
            (_parse_iso_age_sec(iso_ts=str(r.get("updated_at") or ""), now_ts=now_epoch) for r in ci_runs),
            default=999999.0,
        )
        wait_start = ghcr_wait_started_at if ghcr_wait_started_at is not None else now_mono
        if ci_updated < _GHCR_HANDOFF_WINDOW_SEC and (now_mono - wait_start) < _SPAWN_GRACE_SEC:
            return {"label": "GHCR:SPAWNING", "ok": False, "pending": True}, [], wait_start

    tokens: typeList[str] = []
    failed: typeList[typeTuple[str, str, str]] = []
    all_ok = True

    for run in ci_runs:
        tok, ok = _format_run_token(prefix="CI", run=run)
        tokens.append(tok)
        if not ok:
            all_ok = False
            failed.append((repo_name, str(run.get("name") or "Fleet CI"), str(run.get("html_url") or "")))

    for run in docker_runs:
        tok, ok = _format_run_token(prefix="GHCR", run=run)
        tokens.append(tok)
        if not ok:
            all_ok = False
            if str(run.get("conclusion") or "") != "skipped":
                failed.append((repo_name, str(run.get("name") or "GHCR"), str(run.get("html_url") or "")))

    if has_docker and ci_ok and not docker_runs:
        tokens.append("GHCR:MISSING")
        all_ok = False
        failed.append((repo_name, "Docker Publish", "No workflow_run triggered after Fleet CI"))

    label = " ".join(tokens) if tokens else "N/A"
    return {"label": label, "ok": all_ok, "pending": False}, failed, ghcr_wait_started_at


# -----------------------------------------------------------------------------------------------


def resolve_fleet_ci_statuses(
    *,
    commander: typeAny,
    repo_entries: typeList[typeDict[str, typeAny]],
    wait_ci: bool = True,
    timeout_sec: int = 900,
    poll_interval_sec: int = 10,
    fetcher: typeOptional[typeCallable[..., typeTuple[typeOptional[typeList[typeDict[str, typeAny]]], typeOptional[str]]]] = None,
) -> typeTuple[typeDict[str, typeDict[str, typeAny]], typeList[typeTuple[str, str, str]]]:
    """Resolves GitHub Actions CI & GHCR statuses across repos, optionally waiting for completion."""
    token = _resolve_github_api_token(commander=commander)
    fetch_fn = fetcher if fetcher is not None else _fetch_repo_workflow_runs
    results: typeDict[str, typeDict[str, typeAny]] = {}
    failed_runs: typeList[typeTuple[str, str, str]] = []
    pending_entries: typeDict[str, typeDict[str, typeAny]] = {}
    ghcr_wait_starts: typeDict[str, float] = {}

    for entry in repo_entries:
        name = entry["name"]
        repo_path: pathlibPath = entry["path"]
        has_ci = (repo_path / ".github" / "workflows" / "ci.yml").is_file()
        has_docker = (repo_path / ".github" / "workflows" / "docker-publish.yml").is_file()
        if not has_ci and not has_docker:
            results[name] = {"label": "N/A", "ok": True, "pending": False}
            continue
        if entry.get("is_unpushed"):
            results[name] = {"label": "UNPUSHED", "ok": False, "pending": False}
            continue
        slug = entry.get("slug") or _resolve_owner_repo(
            commander=commander,
            repo_path=repo_path,
            remote_hint=commander.repo_remotes.get(name, ""),
        )
        if not slug or not entry.get("target_sha"):
            results[name] = {"label": "CI:NO-REMOTE", "ok": False, "pending": False}
            continue
        pending_entries[name] = {
            **entry,
            "slug": slug,
            "has_ci": has_ci,
            "has_docker": has_docker,
        }

    if not pending_entries:
        return results, failed_runs

    started = timeMonotonic()
    while pending_entries:
        now_mono = timeMonotonic()
        now_epoch = dtDateTime.now(dtTimezone.utc).timestamp()
        elapsed = now_mono - started
        fetched: typeDict[str, typeTuple[typeOptional[typeList[typeDict[str, typeAny]]], typeOptional[str]]] = {}

        with futuresThreadPoolExecutor(max_workers=min(8, len(pending_entries))) as pool:
            futs = {
                pool.submit(
                    fetch_fn,
                    slug=item["slug"],
                    head_sha=item["target_sha"],
                    token=token,
                ): rname
                for rname, item in pending_entries.items()
            }
            for fut in futuresAsCompleted(futs):
                rname = futs[fut]
                fetched[rname] = fut.result()

        next_pending: typeDict[str, typeDict[str, typeAny]] = {}
        for rname, item in pending_entries.items():
            raw_runs, api_err = fetched[rname]
            state, repo_fails, ghcr_start = evaluate_repo_ci_state(
                repo_name=rname,
                has_ci=item["has_ci"],
                has_docker=item["has_docker"],
                commit_age_sec=item["commit_age_sec"],
                elapsed_sec=elapsed,
                ghcr_wait_started_at=ghcr_wait_starts.get(rname),
                now_mono=now_mono,
                now_epoch=now_epoch,
                raw_runs=raw_runs,
                api_err=api_err,
            )
            if ghcr_start is not None:
                ghcr_wait_starts[rname] = ghcr_start
            results[rname] = state
            if state["pending"]:
                next_pending[rname] = item
            else:
                failed_runs.extend(repo_fails)

        if not next_pending:
            break
        if not wait_ci:
            for rname in next_pending:
                failed_runs.append((rname, results[rname]["label"], "Workflow still running (--no-wait-ci)"))
            break
        if (timeMonotonic() - started) >= timeout_sec:
            for rname in next_pending:
                results[rname] = {"label": "CI:TIMEOUT", "ok": False, "pending": False}
                failed_runs.append((rname, "Timeout", f"Exceeded {timeout_sec}s waiting for GitHub Actions"))
            break

        summary = ", ".join(f"{rname} [{results[rname]['label']}]" for rname in sorted(next_pending))
        print(f"  ⏳ Waiting for GitHub Actions ({len(next_pending)} repo(s), {int(elapsed)}s/{timeout_sec}s): {summary}", flush=True)
        pending_entries = next_pending
        timeSleep(min(poll_interval_sec, max(1.0, timeout_sec - (timeMonotonic() - started))))

    return results, failed_runs
