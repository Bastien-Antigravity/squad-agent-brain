#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Standard FleetCommander GitHub Release PR and Remote Hygiene engine (`./fleet.sh pr`).
Verifies green Fleet CI on the head branch, optionally prunes superseded Dependabot PRs/branches
and temporary restore* tags (preserving semver v* release tags), and idempotently opens or
updates a release Pull Request from develop -> main.
Boundary Failure Policy: Fail-Fast + ERROR with bounded 20s GitHub REST API timeouts.

DATA FLOW:
1. Input: FleetCommander target repository list, branch/title/body options, and hygiene flags.
2. Logic: Resolves GitHub API credentials, waits for Fleet CI if enabled, prunes stale
   dependabot/* PRs/branches and restore* tags when requested, and opens/updates the PR.
3. Output: Structured per-repository PR/hygiene summary and failure count (0 == success).

KEY PARAMETERS:
- head_branch / base_branch: Source and destination GitHub branches (default: develop -> main).
- prune_dependabot / prune_restore_tags: Opt-in remote & local hygiene toggles.
- wait_ci / ci_timeout_sec: Fleet CI gate controls before proposing the PR.
"""

from datetime import datetime as dtDateTime, timezone as dtTimezone
from json import dumps as jsonDumps, loads as jsonLoads
from os.path import join as osPathJoin
from pathlib import Path as pathlibPath
from typing import Any as typeAny, Callable as typeCallable, Dict as typeDict, List as typeList, Optional as typeOptional, Tuple as typeTuple
from urllib.error import HTTPError as urllibHTTPError, URLError as urllibURLError
from urllib.request import Request as urllibRequest, urlopen as urllibUrlopen

from src.fleet.github_ci_status import resolve_fleet_ci_statuses
from src.fleet.github_sync import (
    _GITHUB_API_BASE,
    _TLS_CONTEXT,
    _resolve_github_api_token,
    _resolve_owner_repo,
    extract_repo_github_metadata,
)

# -----------------------------------------------------------------------------------------------

_PR_HTTP_TIMEOUT_SEC = 20
_RESTORE_TAG_PREFIXES = ("restore-", "restore/")


def _is_restore_tag(*, tag_name: str) -> bool:
    """Returns True strictly for temporary restore* checkpoint tags (never semver v* tags)."""
    return tag_name.startswith(_RESTORE_TAG_PREFIXES)


# -----------------------------------------------------------------------------------------------


def _github_json_request(
    *,
    method: str,
    url: str,
    token: str,
    payload: typeOptional[typeDict[str, typeAny]] = None,
) -> typeTuple[int, typeAny]:
    """Executes a bounded JSON REST request against GitHub API and returns (status_code, body)."""
    data = jsonDumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Bastien-Antigravity-FleetCommander",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"

    req = urllibRequest(url, data=data, method=method, headers=headers)
    try:
        with urllibUrlopen(req, timeout=_PR_HTTP_TIMEOUT_SEC, context=_TLS_CONTEXT) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return resp.status, (jsonLoads(raw) if raw else {})
    except urllibHTTPError as err:
        raw = err.read().decode("utf-8", errors="replace").strip()
        try:
            return err.code, jsonLoads(raw)
        except ValueError:
            return err.code, raw[:300]
    except (urllibURLError, OSError) as err:
        return 0, str(err)


# -----------------------------------------------------------------------------------------------


def _prune_dependabot_for_repo(
    *,
    commander: typeAny,
    repo_name: str,
    repo_path_str: str,
    owner_repo: str,
    head_sha: str,
    token: str,
    request_fn: typeCallable[..., typeTuple[int, typeAny]],
) -> typeTuple[int, int]:
    """Closes open Dependabot PRs, deletes remote dependabot/* branches, and prunes local tracking refs."""
    base_url = f"{_GITHUB_API_BASE}/repos/{owner_repo}"
    closed_prs = 0
    deleted_branches = 0

    st_prs, open_prs = request_fn(method="GET", url=f"{base_url}/pulls?state=open&per_page=50", token=token)
    if st_prs == 200 and isinstance(open_prs, list):
        for pr in open_prs:
            head_ref = str((pr.get("head") or {}).get("ref") or "")
            author = str((pr.get("user") or {}).get("login") or "")
            if not (head_ref.startswith("dependabot/") or "dependabot" in author.lower()):
                continue
            pr_num = pr.get("number")
            if commander.dry_run:
                commander._step(repo_name, f"[DRY-RUN] Would close Dependabot PR #{pr_num} ({head_ref})")
                closed_prs += 1
                continue
            comment = (
                f"Superseded during FleetCommander release promotion of `{head_sha[:7]}` "
                "(dependencies harmonized with fleet baseline)."
            )
            request_fn(method="POST", url=f"{base_url}/issues/{pr_num}/comments", token=token, payload={"body": comment})
            st_close, _ = request_fn(method="PATCH", url=f"{base_url}/pulls/{pr_num}", token=token, payload={"state": "closed"})
            if st_close in (200, 201):
                closed_prs += 1

    st_br, branches = request_fn(method="GET", url=f"{base_url}/branches?per_page=100", token=token)
    if st_br == 200 and isinstance(branches, list):
        for br in branches:
            br_name = str(br.get("name") or "")
            if not br_name.startswith("dependabot/"):
                continue
            if commander.dry_run:
                commander._step(repo_name, f"[DRY-RUN] Would delete remote branch {br_name}")
                deleted_branches += 1
                continue
            st_del, _ = request_fn(method="DELETE", url=f"{base_url}/git/refs/heads/{br_name}", token=token)
            if st_del in (204, 200):
                deleted_branches += 1

    # Prune stale local remotes/origin/dependabot/* tracking refs without requiring network fetch
    local_refs, _ = commander._run_command(["git", "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin/dependabot/"], repo_path_str)
    for ref in [r.strip() for r in local_refs.splitlines() if r.strip()]:
        if commander.dry_run:
            commander._step(repo_name, f"[DRY-RUN] Would prune local remote-tracking ref {ref}")
        else:
            commander._run_command(["git", "branch", "-d", "-r", ref], repo_path_str)

    return closed_prs, deleted_branches


# -----------------------------------------------------------------------------------------------


def _prune_restore_tags_for_repo(
    *,
    commander: typeAny,
    repo_name: str,
    repo_path_str: str,
    owner_repo: str,
    token: str,
    request_fn: typeCallable[..., typeTuple[int, typeAny]],
) -> typeTuple[int, int]:
    """Deletes temporary restore* tags remotely and locally while strictly preserving semver v* tags."""
    base_url = f"{_GITHUB_API_BASE}/repos/{owner_repo}"
    remote_deleted = 0
    local_deleted = 0

    st_tags, remote_tags = request_fn(method="GET", url=f"{base_url}/tags?per_page=100", token=token)
    if st_tags == 200 and isinstance(remote_tags, list):
        for item in remote_tags:
            tag_name = str(item.get("name") or "")
            if not _is_restore_tag(tag_name=tag_name):
                continue
            if commander.dry_run:
                commander._step(repo_name, f"[DRY-RUN] Would delete remote restore tag {tag_name}")
                remote_deleted += 1
                continue
            st_del, _ = request_fn(method="DELETE", url=f"{base_url}/git/refs/tags/{tag_name}", token=token)
            if st_del in (204, 200):
                remote_deleted += 1

    local_tags_out, _ = commander._run_command(["git", "tag", "-l"], repo_path_str)
    for tag_name in [t.strip() for t in local_tags_out.splitlines() if t.strip()]:
        if not _is_restore_tag(tag_name=tag_name):
            continue
        if commander.dry_run:
            commander._step(repo_name, f"[DRY-RUN] Would delete local restore tag {tag_name}")
            local_deleted += 1
            continue
        _, err = commander._run_command(["git", "tag", "-d", tag_name], repo_path_str)
        if not err:
            local_deleted += 1

    return remote_deleted, local_deleted


# -----------------------------------------------------------------------------------------------


def _prune_draft_releases_for_repo(
    *,
    commander: typeAny,
    repo_name: str,
    owner_repo: str,
    token: str,
    request_fn: typeCallable[..., typeTuple[int, typeAny]],
) -> int:
    """Deletes untagged/obsolete draft GitHub releases while preserving published semver releases."""
    base_url = f"{_GITHUB_API_BASE}/repos/{owner_repo}"
    deleted = 0
    st, releases = request_fn(method="GET", url=f"{base_url}/releases?per_page=100", token=token)
    if st != 200 or not isinstance(releases, list):
        return 0

    for rel in releases:
        if not isinstance(rel, dict) or not rel.get("draft", False):
            continue
        rel_id = rel.get("id")
        tag_name = str(rel.get("tag_name") or rel.get("name") or rel_id)
        if commander.dry_run:
            commander._step(repo_name, f"[DRY-RUN] Would delete obsolete draft release '{tag_name}' (id={rel_id})")
            deleted += 1
            continue
        st_del, _ = request_fn(method="DELETE", url=f"{base_url}/releases/{rel_id}", token=token)
        if st_del in (200, 204):
            deleted += 1
    return deleted


# -----------------------------------------------------------------------------------------------


def _prune_stale_actions_caches_for_repo(
    *,
    commander: typeAny,
    repo_name: str,
    owner_repo: str,
    head_branch: str,
    base_branch: str,
    token: str,
    request_fn: typeCallable[..., typeTuple[int, typeAny]],
) -> int:
    """Deletes Actions caches attached to closed PRs or deleted branches (preserving head/base branch caches)."""
    base_url = f"{_GITHUB_API_BASE}/repos/{owner_repo}"
    keep_refs = {f"refs/heads/{head_branch}", f"refs/heads/{base_branch}"}
    deleted = 0

    for page in range(1, 6):
        st, body = request_fn(method="GET", url=f"{base_url}/actions/caches?per_page=100&page={page}", token=token)
        if st != 200 or not isinstance(body, dict):
            break
        caches = body.get("actions_caches") or []
        if not caches:
            break
        for cache in caches:
            if not isinstance(cache, dict):
                continue
            ref = str(cache.get("ref") or "")
            if ref in keep_refs:
                continue
            cache_id = cache.get("id")
            if commander.dry_run:
                commander._step(repo_name, f"[DRY-RUN] Would delete stale Actions cache {cache_id} ({ref})")
                deleted += 1
                continue
            st_del, _ = request_fn(method="DELETE", url=f"{base_url}/actions/caches/{cache_id}", token=token)
            if st_del in (200, 204):
                deleted += 1
        if len(caches) < 100:
            break
    return deleted


# -----------------------------------------------------------------------------------------------


def _prune_obsolete_workflow_runs_for_repo(
    *,
    commander: typeAny,
    repo_name: str,
    owner_repo: str,
    head_branch: str,
    head_sha: str,
    token: str,
    request_fn: typeCallable[..., typeTuple[int, typeAny]],
) -> int:
    """Deletes historical/Dependabot/failed workflow runs while preserving active runs and latest green Fleet CI."""
    base_url = f"{_GITHUB_API_BASE}/repos/{owner_repo}"
    all_runs: typeList[typeDict[str, typeAny]] = []
    for page in range(1, 11):
        st, body = request_fn(method="GET", url=f"{base_url}/actions/runs?per_page=100&page={page}", token=token)
        if st != 200 or not isinstance(body, dict):
            break
        runs = body.get("workflow_runs") or []
        if not runs:
            break
        all_runs.extend(r for r in runs if isinstance(r, dict))
        if len(runs) < 100:
            break

    keep_ids: set = set()
    kept_latest_ci = False
    kept_latest_ghcr = False
    for run in all_runs:
        rid = run.get("id")
        status = str(run.get("status") or "").lower()
        if status in ("queued", "in_progress", "waiting", "pending"):
            keep_ids.add(rid)
            continue
        event = str(run.get("event") or "").lower()
        same_head = (
            str(run.get("head_branch") or "") == head_branch
            and str(run.get("head_sha") or "") == head_sha
            and str(run.get("conclusion") or "").lower() == "success"
        )
        if (
            not kept_latest_ci
            and same_head
            and str(run.get("name") or "") == "Fleet CI"
            and event in ("push", "workflow_dispatch")
        ):
            keep_ids.add(rid)
            kept_latest_ci = True
        elif (
            not kept_latest_ghcr
            and same_head
            and event == "workflow_run"
        ):
            keep_ids.add(rid)
            kept_latest_ghcr = True

    deleted = 0
    for run in all_runs:
        rid = run.get("id")
        if rid in keep_ids:
            continue
        if commander.dry_run:
            deleted += 1
            continue
        st_del, _ = request_fn(method="DELETE", url=f"{base_url}/actions/runs/{rid}", token=token)
        if st_del in (200, 204):
            deleted += 1
    return deleted


# -----------------------------------------------------------------------------------------------


def _build_protection_restore_payload(*, raw_prot: typeDict[str, typeAny]) -> typeDict[str, typeAny]:
    """Builds a GitHub REST PUT /branches/{branch}/protection payload from a GET snapshot."""
    rsc_raw = raw_prot.get("required_status_checks")
    rsc_payload: typeOptional[typeDict[str, typeAny]] = None
    if isinstance(rsc_raw, dict):
        rsc_payload = {
            "strict": bool(rsc_raw.get("strict", False)),
            "contexts": list(rsc_raw.get("contexts") or []),
        }

    pr_raw = raw_prot.get("required_pull_request_reviews")
    pr_payload: typeOptional[typeDict[str, typeAny]] = None
    if isinstance(pr_raw, dict):
        pr_payload = {
            "dismiss_stale_reviews": bool(pr_raw.get("dismiss_stale_reviews", False)),
            "require_code_owner_reviews": bool(pr_raw.get("require_code_owner_reviews", False)),
            "require_last_push_approval": bool(pr_raw.get("require_last_push_approval", False)),
            "required_approving_review_count": int(pr_raw.get("required_approving_review_count", 0)),
        }

    return {
        "required_status_checks": rsc_payload,
        "enforce_admins": bool((raw_prot.get("enforce_admins") or {}).get("enabled", False)),
        "required_pull_request_reviews": pr_payload,
        "restrictions": None,
        "required_linear_history": bool((raw_prot.get("required_linear_history") or {}).get("enabled", False)),
        "allow_force_pushes": bool((raw_prot.get("allow_force_pushes") or {}).get("enabled", False)),
        "allow_deletions": bool((raw_prot.get("allow_deletions") or {}).get("enabled", False)),
        "block_creations": bool((raw_prot.get("block_creations") or {}).get("enabled", False)),
        "required_conversation_resolution": bool((raw_prot.get("required_conversation_resolution") or {}).get("enabled", False)),
        "lock_branch": bool((raw_prot.get("lock_branch") or {}).get("enabled", False)),
        "allow_fork_syncing": bool((raw_prot.get("allow_fork_syncing") or {}).get("enabled", False)),
    }


# -----------------------------------------------------------------------------------------------


def _reinit_base_branch_for_repo(
    *,
    commander: typeAny,
    repo_name: str,
    repo_path_str: str,
    owner_repo: str,
    owner: str,
    head_branch: str,
    base_branch: str,
    head_sha: str,
    reinit_sha: str,
    token: str,
    request_fn: typeCallable[..., typeTuple[int, typeAny]],
) -> typeTuple[bool, str]:
    """Cleanly re-initializes base_branch to head_branch's initial root commit while preserving branch protection."""
    base_url = f"{_GITHUB_API_BASE}/repos/{owner_repo}"
    target_sha = reinit_sha.strip()
    if not target_sha:
        roots_out, roots_err = commander._run_command(["git", "rev-list", "--max-parents=0", f"origin/{head_branch}"], repo_path_str)
        if roots_err or not roots_out.strip():
            roots_out, roots_err = commander._run_command(["git", "rev-list", "--max-parents=0", "HEAD"], repo_path_str)
        if roots_err or not roots_out.strip():
            return False, f"could not resolve initial root commit for {head_branch}"
        target_sha = roots_out.splitlines()[0].strip()

    if target_sha == head_sha:
        return False, f"re-init SHA ({target_sha[:7]}) equals head SHA ({head_sha[:7]}); cannot open PR with empty diff"

    _, anc_err = commander._run_command(["git", "merge-base", "--is-ancestor", target_sha, head_sha], repo_path_str)
    if anc_err:
        return False, f"re-init SHA ({target_sha[:7]}) is not an ancestor of {head_branch} ({head_sha[:7]})"

    if commander.dry_run:
        commander._step(repo_name, f"[DRY-RUN] Would re-init {base_branch} to {target_sha[:7]} (preserving protection)")
        return True, f"reinit_base={target_sha[:7]}(dry-run)"

    # Close any existing open PR targeting old diverged base_branch so the fresh PR has a clean diff
    st_open, open_prs = request_fn(
        method="GET",
        url=f"{base_url}/pulls?state=open&head={owner}:{head_branch}&base={base_branch}",
        token=token,
    )
    if st_open == 200 and isinstance(open_prs, list):
        for pr in open_prs:
            pr_num = pr.get("number")
            request_fn(
                method="POST",
                url=f"{base_url}/issues/{pr_num}/comments",
                token=token,
                payload={"body": f"Closing prior PR to re-initialize `{base_branch}` cleanly to `{target_sha[:7]}` before opening fresh release PR."},
            )
            request_fn(method="PATCH", url=f"{base_url}/pulls/{pr_num}", token=token, payload={"state": "closed"})

    # Snapshot branch protection before force-updating ref; ALWAYS restore in finally
    st_prot, prot_body = request_fn(method="GET", url=f"{base_url}/branches/{base_branch}/protection", token=token)
    had_protection = st_prot == 200 and isinstance(prot_body, dict)
    restore_payload = _build_protection_restore_payload(raw_prot=prot_body) if had_protection else None
    protection_lifted = False

    try:
        if had_protection:
            commander._step(repo_name, f"Temporarily lifting {base_branch} branch protection for clean re-init...")
            st_del_prot, del_body = request_fn(method="DELETE", url=f"{base_url}/branches/{base_branch}/protection", token=token)
            if st_del_prot not in (200, 204):
                return False, f"failed to lift {base_branch} protection: HTTP {st_del_prot} {del_body}"
            protection_lifted = True

        commander._step(repo_name, f"Re-initializing remote {base_branch} -> {target_sha[:7]}...")
        st_patch, patch_body = request_fn(
            method="PATCH",
            url=f"{base_url}/git/refs/heads/{base_branch}",
            token=token,
            payload={"sha": target_sha, "force": True},
        )
        if st_patch in (404, 422):
            st_patch, patch_body = request_fn(
                method="POST",
                url=f"{base_url}/git/refs",
                token=token,
                payload={"ref": f"refs/heads/{base_branch}", "sha": target_sha},
            )
        if st_patch not in (200, 201):
            return False, f"failed to reset remote {base_branch}: HTTP {st_patch} {patch_body}"

        commander._run_command(
            ["git", "fetch", "origin", f"+refs/heads/{base_branch}:refs/remotes/origin/{base_branch}"],
            repo_path_str,
        )
        cur_branch, _ = commander._run_command(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo_path_str)
        if cur_branch != base_branch:
            commander._run_command(["git", "branch", "-f", base_branch, target_sha], repo_path_str)
    finally:
        if had_protection and protection_lifted and restore_payload is not None:
            commander._step(repo_name, f"Restoring {base_branch} branch protection...")
            st_rest, rest_body = request_fn(
                method="PUT",
                url=f"{base_url}/branches/{base_branch}/protection",
                token=token,
                payload=restore_payload,
            )
            if st_rest not in (200, 201):
                commander._log(f"[{repo_name}] CRITICAL: Failed to restore {base_branch} protection: HTTP {st_rest} {rest_body}", "error")
                return False, f"re-initialized {base_branch} to {target_sha[:7]} BUT failed to restore protection: HTTP {st_rest}"

    prot_note = "+protection_restored" if had_protection else ""
    return True, f"reinit_base={target_sha[:7]}{prot_note}"


# -----------------------------------------------------------------------------------------------


def execute_github_pr_impl(
    *,
    commander: typeAny,
    repo_remotes: typeDict[str, str],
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
    request_fn: typeOptional[typeCallable[..., typeTuple[int, typeAny]]] = None,
    ci_resolver: typeOptional[typeCallable[..., typeAny]] = None,
) -> int:
    """Executes CI-gated GitHub remote hygiene and idempotent release PR creation (head -> base)."""
    mode_tag = " (DRY RUN)" if commander.dry_run else ""
    commander._log(f"Starting FleetCommander Release PR & GitHub Hygiene ({head_branch} -> {base_branch}){mode_tag}...", "info")

    if reinit_base and (not getattr(commander, "single_mode", True) or len(commander.repos) != 1):
        commander._log("--reinit-base is strictly restricted to single-repository mode (--repo <name>). Aborting.", "error")
        return 1

    if clean_github:
        prune_dependabot = True
        prune_restore_tags = True

    req_fn = request_fn if request_fn is not None else _github_json_request
    ci_fn = ci_resolver if ci_resolver is not None else resolve_fleet_ci_statuses
    token = _resolve_github_api_token(commander=commander)
    if not token and not commander.dry_run:
        commander._log("No GitHub API token resolved (GITHUB_TOKEN/GHCR_TOKEN/AppConfig). Aborting PR workflow.", "error")
        return 1

    failures = 0
    results: typeList[str] = []

    for repo in commander.repos:
        repo_path = pathlibPath(osPathJoin(commander.base_path, repo))
        repo_path_str = str(repo_path)
        name = repo_path.name
        if not repo_path.exists():
            results.append(f"{name}: [SKIP] Path missing")
            continue

        owner_repo = _resolve_owner_repo(
            commander=commander,
            repo_path=repo_path,
            remote_hint=repo_remotes.get(name, ""),
        )
        if not owner_repo or "/" not in owner_repo:
            results.append(f"{name}: [SKIP] No GitHub remote")
            continue
        owner = owner_repo.split("/", 1)[0]

        head_sha, sha_err = commander._run_command(["git", "rev-parse", f"origin/{head_branch}"], repo_path_str)
        if sha_err or not head_sha:
            head_sha, sha_err = commander._run_command(["git", "rev-parse", "HEAD"], repo_path_str)
        if sha_err or not head_sha:
            results.append(f"{name}: [ERROR] Could not resolve commit SHA for {head_branch}")
            failures += 1
            continue

        commit_ts_raw, _ = commander._run_command(["git", "log", "-1", "--format=%ct", head_sha], repo_path_str)
        try:
            commit_age = max(0.0, dtDateTime.now(dtTimezone.utc).timestamp() - float(commit_ts_raw.strip()))
        except ValueError:
            commit_age = 3600.0

        # 1. Fleet CI gate before proposing release PR
        if wait_ci:
            commander._step(name, f"Verifying Fleet CI on {head_branch} ({head_sha[:7]})...")
            ci_statuses, ci_fails = ci_fn(
                commander=commander,
                repo_entries=[{
                    "name": name,
                    "path": repo_path,
                    "slug": owner_repo,
                    "target_sha": head_sha,
                    "commit_age_sec": commit_age,
                    "is_unpushed": False,
                }],
                wait_ci=True,
                timeout_sec=ci_timeout_sec,
            )
            repo_ci = ci_statuses.get(name, {"ok": True, "label": "N/A"})
            if not repo_ci.get("ok", False):
                detail = "; ".join(f"{r[1]}: {r[2]}" for r in ci_fails) if ci_fails else repo_ci.get("label", "FAILED")
                results.append(f"{name}: [ERROR] Fleet CI gate failed ({detail})")
                failures += 1
                continue
            commander._step(name, f"Fleet CI verified ({repo_ci.get('label', 'OK')})")

        # 2. Optional Dependabot PR & branch hygiene
        hygiene_notes: typeList[str] = []
        if prune_dependabot:
            closed_prs, del_branches = _prune_dependabot_for_repo(
                commander=commander,
                repo_name=name,
                repo_path_str=repo_path_str,
                owner_repo=owner_repo,
                head_sha=head_sha,
                token=token,
                request_fn=req_fn,
            )
            hygiene_notes.append(f"dependabot_prs_closed={closed_prs}, branches_deleted={del_branches}")

        # 3. Optional temporary restore* tag hygiene (strictly preserves v* tags)
        if prune_restore_tags:
            rem_tags, loc_tags = _prune_restore_tags_for_repo(
                commander=commander,
                repo_name=name,
                repo_path_str=repo_path_str,
                owner_repo=owner_repo,
                token=token,
                request_fn=req_fn,
            )
            hygiene_notes.append(f"restore_tags_deleted=remote:{rem_tags}/local:{loc_tags}")

        # 3b. Optional full GitHub artifact hygiene (draft releases, stale caches, obsolete runs, metadata)
        if clean_github:
            drafts_del = _prune_draft_releases_for_repo(
                commander=commander,
                repo_name=name,
                owner_repo=owner_repo,
                token=token,
                request_fn=req_fn,
            )
            caches_del = _prune_stale_actions_caches_for_repo(
                commander=commander,
                repo_name=name,
                owner_repo=owner_repo,
                head_branch=head_branch,
                base_branch=base_branch,
                token=token,
                request_fn=req_fn,
            )
            runs_del = _prune_obsolete_workflow_runs_for_repo(
                commander=commander,
                repo_name=name,
                owner_repo=owner_repo,
                head_branch=head_branch,
                head_sha=head_sha,
                token=token,
                request_fn=req_fn,
            )
            desc, topics = extract_repo_github_metadata(repo_path=repo_path, repo_name=name)
            if not commander.dry_run:
                req_fn(method="PATCH", url=f"{_GITHUB_API_BASE}/repos/{owner_repo}", token=token, payload={"description": desc})
                req_fn(method="PUT", url=f"{_GITHUB_API_BASE}/repos/{owner_repo}/topics", token=token, payload={"names": topics})
            hygiene_notes.append(f"draft_releases_deleted={drafts_del}, caches_deleted={caches_del}, runs_deleted={runs_del}")

        # 3c. Optional single-repo clean base branch re-initialization (preserving branch protection)
        if reinit_base:
            ok_reinit, reinit_note = _reinit_base_branch_for_repo(
                commander=commander,
                repo_name=name,
                repo_path_str=repo_path_str,
                owner_repo=owner_repo,
                owner=owner,
                head_branch=head_branch,
                base_branch=base_branch,
                head_sha=head_sha,
                reinit_sha=reinit_sha,
                token=token,
                request_fn=req_fn,
            )
            if not ok_reinit:
                results.append(f"{name}: [ERROR] Base branch re-init failed ({reinit_note})")
                failures += 1
                continue
            hygiene_notes.append(reinit_note)

        # Align local base branch with origin/<base_branch> when present
        if not commander.dry_run:
            orig_base, orig_err = commander._run_command(["git", "rev-parse", f"origin/{base_branch}"], repo_path_str)
            if not orig_err and orig_base:
                cur_branch, _ = commander._run_command(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo_path_str)
                if cur_branch != base_branch:
                    commander._run_command(["git", "branch", "-f", base_branch, f"origin/{base_branch}"], repo_path_str)

        # 4. Idempotent Release PR creation or update (head_branch -> base_branch)
        pr_title = title.strip() or f"release({name}): promote {head_branch} ({head_sha[:7]}) to {base_branch}"
        pr_body = body.strip()
        if not pr_body:
            log_summary, _ = commander._run_command(
                ["git", "log", "--oneline", "--max-count=15", f"origin/{base_branch}..{head_sha}"],
                repo_path_str,
            )
            commits_md = "\n".join(f"- `{line}`" for line in log_summary.splitlines() if line.strip()) or f"- `{head_sha[:7]}`"
            pr_body = (
                f"## FleetCommander Release Promotion (`{head_branch}` -> `{base_branch}`)\n\n"
                f"**Repository**: `{owner_repo}`\n"
                f"**Head Commit**: `{head_sha}`\n"
                f"**Fleet CI**: Verified\n\n"
                f"### Included Commits\n{commits_md}\n"
            )

        base_url = f"{_GITHUB_API_BASE}/repos/{owner_repo}"
        st_existing, existing_prs = req_fn(
            method="GET",
            url=f"{base_url}/pulls?state=open&head={owner}:{head_branch}&base={base_branch}",
            token=token,
        )

        if commander.dry_run:
            note_str = f" ({'; '.join(hygiene_notes)})" if hygiene_notes else ""
            results.append(f"{name}: [DRY-RUN] Would propose PR '{pr_title}' ({head_branch} -> {base_branch}){note_str}")
            continue

        if st_existing == 200 and isinstance(existing_prs, list) and existing_prs:
            pr = existing_prs[0]
            pr_num = pr.get("number")
            pr_url = pr.get("html_url", "")
            req_fn(
                method="PATCH",
                url=f"{base_url}/pulls/{pr_num}",
                token=token,
                payload={"title": pr_title, "body": pr_body},
            )
            note_str = f" | {'; '.join(hygiene_notes)}" if hygiene_notes else ""
            results.append(f"{name}: [SUCCESS] Updated PR #{pr_num} {pr_url}{note_str}")
        else:
            st_create, created = req_fn(
                method="POST",
                url=f"{base_url}/pulls",
                token=token,
                payload={
                    "title": pr_title,
                    "head": head_branch,
                    "base": base_branch,
                    "body": pr_body,
                },
            )
            if st_create in (200, 201) and isinstance(created, dict):
                pr_num = created.get("number")
                pr_url = created.get("html_url", "")
                note_str = f" | {'; '.join(hygiene_notes)}" if hygiene_notes else ""
                results.append(f"{name}: [SUCCESS] Created PR #{pr_num} {pr_url}{note_str}")
            else:
                results.append(f"{name}: [ERROR] Failed to create PR ({head_branch} -> {base_branch}): HTTP {st_create} {created}")
                failures += 1

    print("\n" + "=" * 80)
    commander._log("GITHUB RELEASE PR & HYGIENE SUMMARY", "info")
    print("=" * 80)
    for line in results:
        print(f"  {line}")
    print("=" * 80 + "\n")
    return failures
