#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
One-command idempotent GitHub repository metadata and Actions secret synchronization
for FleetCommander (`github-sync`). Derives GitHub repository descriptions and topics
directly from each repository's README.md frontmatter/summary and optionally syncs
FLEET_ACCESS_TOKEN via the `gh` CLI so public portfolio metadata never drifts.

DATA FLOW:
1. Input: FleetCommander inventory repos, README.md/AI-Project-DNA.md metadata, optional FLEET_ACCESS_TOKEN.
2. Logic: Extracts normalized description & kebab-case topics; previews (--dry-run) or applies via `gh`.
3. Output: Per-repository sync summary and integer failure count (0 == success).

KEY PARAMETERS:
- commander: FleetCommander instance providing repos, base_path, dry_run, _run_command, _log, _step.
"""

from os import environ as osEnviron
from os.path import join as osPathJoin
from pathlib import Path as pathlibPath
from re import match as reMatch, sub as reSub
from shutil import which as shutilWhich
from typing import Any as typeAny, Dict as typeDict, List as typeList, Tuple as typeTuple

# -----------------------------------------------------------------------------------------------

_OWNER_REPO_RE = r"github\.com[:/]([A-Za-z0-9._-]+/[A-Za-z0-9._-]+?)(?:\.git)?$"


def _normalize_topic(*, raw: str) -> str:
    """Normalizes a tag/label into a valid GitHub repository topic slug (lowercase kebab-case)."""
    cleaned = raw.strip().lstrip("#").strip("'\"")
    if "/" in cleaned:
        cleaned = cleaned.split("/", 1)[-1]
    cleaned = cleaned.lower().replace("_", "-").replace(" ", "-")
    cleaned = reSub(r"[^a-z0-9-]+", "-", cleaned).strip("-")
    if not cleaned or len(cleaned) > 50:
        return ""
    return cleaned


# -----------------------------------------------------------------------------------------------


def extract_repo_github_metadata(
    *,
    repo_path: pathlibPath,
    repo_name: str,
    repo_type: str = "",
) -> typeTuple[str, typeList[str]]:
    """Extracts a concise 1-line description and valid GitHub topic list from README.md."""
    readme = repo_path / "README.md"
    description = ""
    topics: typeList[str] = ["bastien-antigravity"]

    def add_topic(val: str) -> None:
        slug = _normalize_topic(raw=val)
        if slug and slug not in topics and len(topics) < 10:
            topics.append(slug)

    if repo_type:
        add_topic(repo_type)

    try:
        lines = readme.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        lines = []

    if lines:
        in_frontmatter = False
        in_tags = False
        body_start = 0

        if lines and lines[0].strip() == "---":
            in_frontmatter = True
            for idx in range(1, len(lines)):
                stripped = lines[idx].strip()
                if stripped == "---":
                    in_frontmatter = False
                    body_start = idx + 1
                    break
                if stripped.startswith("language:"):
                    in_tags = False
                    add_topic(stripped.split(":", 1)[1])
                elif stripped.startswith("type:"):
                    in_tags = False
                    add_topic(stripped.split(":", 1)[1])
                elif stripped.startswith("tags:"):
                    in_tags = True
                elif in_tags and stripped.startswith("-"):
                    add_topic(stripped.lstrip("-").strip())
                elif not stripped.startswith("-"):
                    in_tags = False

        if not in_frontmatter:
            in_code = False
            for line in lines[body_start:]:
                s = line.strip()
                if s.startswith("```"):
                    in_code = not in_code
                    continue
                if in_code or not s:
                    continue
                if s.startswith(("#", ">", "-", "*", "|", "![", "[![", "---", "<!--", "<")):
                    continue
                # Strip lightweight markdown emphasis/links for clean GitHub repo summary
                clean = reSub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
                clean = clean.replace("**", "").replace("`", "").strip()
                if len(clean) >= 20:
                    description = clean[:300]
                    break

    if not description:
        description = f"Bastien-Antigravity {repo_type or 'ecosystem'} component: {repo_name}."

    return description, topics


# -----------------------------------------------------------------------------------------------


def _resolve_owner_repo(*, commander: typeAny, repo_path: pathlibPath, remote_hint: str) -> str:
    """Resolves '<owner>/<repo>' from inventory remote URL or git origin URL."""
    candidates: typeList[str] = []
    if remote_hint:
        candidates.append(remote_hint)
    if (repo_path / ".git").exists():
        origin_url, err = commander._run_command(["git", "remote", "get-url", "origin"], str(repo_path))
        if not err and origin_url:
            candidates.append(origin_url)

    for url in candidates:
        m = reMatch(r".*" + _OWNER_REPO_RE, url.strip())
        if m:
            return m.group(1)
    return ""


# -----------------------------------------------------------------------------------------------


def execute_github_sync_impl(
    *,
    commander: typeAny,
    repo_remotes: typeDict[str, str],
    repo_types: typeDict[str, str],
) -> int:
    """Idempotently syncs GitHub repo descriptions, topics, and optional FLEET_ACCESS_TOKEN secret."""
    mode_tag = " (DRY RUN)" if commander.dry_run else ""
    commander._log(f"Starting GitHub Metadata & Secret Sync{mode_tag}...", "info")

    gh_bin = shutilWhich("gh")
    if not commander.dry_run and not gh_bin:
        commander._log("GitHub CLI ('gh') is not installed. Install gh and run 'gh auth login' first.", "error")
        return 1

    fleet_token = osEnviron.get("FLEET_ACCESS_TOKEN", "").strip()
    failures = 0
    results: typeList[str] = []

    for repo in commander.repos:
        repo_path = pathlibPath(osPathJoin(commander.base_path, repo))
        name = repo_path.name
        if not repo_path.exists():
            results.append(f"{name}: [SKIP] Path missing")
            continue

        owner_repo = _resolve_owner_repo(
            commander=commander,
            repo_path=repo_path,
            remote_hint=repo_remotes.get(name, ""),
        )
        if not owner_repo:
            results.append(f"{name}: [SKIP] No GitHub remote")
            continue

        desc, topics = extract_repo_github_metadata(
            repo_path=repo_path,
            repo_name=name,
            repo_type=repo_types.get(name, ""),
        )
        topics_csv = ",".join(topics)

        if commander.dry_run:
            secret_note = " + secret FLEET_ACCESS_TOKEN" if fleet_token else ""
            commander._step(
                name,
                f"[DRY RUN] {owner_repo} | topics=[{topics_csv}]{secret_note} | desc='{desc[:60]}'",
            )
            results.append(f"{name}: [DRY-RUN] {owner_repo}")
            continue

        commander._step(name, f"Updating GitHub description & topics on {owner_repo}")
        cmd = ["gh", "repo", "edit", owner_repo, "--description", desc]
        for topic in topics:
            cmd.extend(["--add-topic", topic])
        _, edit_err = commander._run_command(cmd, str(repo_path))
        if edit_err:
            commander._log(f"[{name}] gh repo edit failed: {edit_err}", "error")
            failures += 1
            results.append(f"{name}: [ERROR] Metadata sync failed")
            continue

        if fleet_token:
            commander._step(name, f"Syncing FLEET_ACCESS_TOKEN secret on {owner_repo}")
            _, sec_err = commander._run_command(
                ["gh", "secret", "set", "FLEET_ACCESS_TOKEN", "--repo", owner_repo, "--body", fleet_token],
                str(repo_path),
            )
            if sec_err:
                commander._log(f"[{name}] gh secret set failed: {sec_err}", "error")
                failures += 1
                results.append(f"{name}: [ERROR] Secret sync failed")
                continue

        results.append(f"{name}: [SYNCED] {owner_repo}")

    print("\n" + "=" * 80)
    commander._log("GITHUB SYNC SUMMARY", "info")
    print("=" * 80)
    for res in results:
        print(f"  {res}")
    print("=" * 80 + "\n")
    return failures
