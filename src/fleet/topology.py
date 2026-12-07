#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Dynamic topological tier calculator for FleetCommander. Computes provider-to-consumer
push tiers directly from repository manifests (go.mod, Cargo.toml, pyproject.toml,
requirements*.txt) and inventory metadata using deterministic Tarjan Strongly Connected
Components so mutual library cycles and new L3/L4 microservices land in the exact right
push tier automatically without editing hardcoded Python dictionaries.

DATA FLOW:
1. Input: Workspace base_path, inventory repo_name_to_path, remote URLs, repo_types, seed_tiers.
2. Logic: Parses direct Bastien-Antigravity/* dependency edges across manifests (skipping
   nested submodule directories and go.mod indirect lines), collapses cycles via Tarjan SCC,
   and assigns deterministic tiers (Tier 0 root libs/CI -> Tier 1..N libs -> Services -> Vault -> Sandbox).
3. Output: Dict[str, int] mapping every repository name to its computed topological tier.

KEY PARAMETERS:
- base_path: Workspace root directory containing fleet repositories.
- repo_name_to_path: Mapping from inventory repository name to workspace-relative path.
- seed_tiers: Fallback seed mapping used only when a repository directory is absent on disk.
"""

from pathlib import Path as pathlibPath
from re import findall as reFindall
from typing import Dict as typeDict, List as typeList, Optional as typeOptional, Set as typeSet

from src.fleet.dependency_sync import find_repo_manifests

# -----------------------------------------------------------------------------------------------

_GITHUB_DEP_RE = r"github\.com/Bastien-Antigravity/([A-Za-z0-9._-]+)"


def _extract_slug_from_remote(*, remote_url: str) -> str:
    """Extracts the canonical GitHub repository basename from an HTTPS or SSH remote URL."""
    cleaned = remote_url.strip().rstrip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    if "/" in cleaned:
        return cleaned.rsplit("/", 1)[-1]
    return cleaned


# -----------------------------------------------------------------------------------------------


def _discover_repo_internal_deps(
    *,
    repo_path: pathlibPath,
    repo_name: str,
    slug_to_repo: typeDict[str, str],
    nested_repo_roots: typeSet[pathlibPath],
) -> typeSet[str]:
    """Scans Go, Rust, and Python manifests inside repo_path for direct Bastien-Antigravity dependencies."""
    deps: typeSet[str] = set()
    if not repo_path.is_dir():
        return deps

    valid_targets = set(slug_to_repo.values())
    manifest_names = ("go.mod", "Cargo.toml", "pyproject.toml", "requirements.txt", "requirements-ci.txt")
    for fname in manifest_names:
        for manifest in find_repo_manifests(repo_path=repo_path, filename=fname):
            if nested_repo_roots:
                resolved_manifest = manifest.resolve()
                if any(nr in resolved_manifest.parents for nr in nested_repo_roots):
                    continue
            try:
                content = manifest.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            is_go_mod = manifest.name == "go.mod"
            for raw_line in content.splitlines():
                stripped = raw_line.strip()
                if not stripped or stripped.startswith(("module ", "#", "//")):
                    continue
                if is_go_mod and "// indirect" in stripped:
                    continue
                for raw_slug in reFindall(_GITHUB_DEP_RE, stripped):
                    slug = raw_slug[:-4] if raw_slug.endswith(".git") else raw_slug
                    target = slug_to_repo.get(slug, slug)
                    if target in valid_targets and target != repo_name:
                        deps.add(target)
    return deps


# -----------------------------------------------------------------------------------------------


def _tarjan_sccs(*, nodes: typeList[str], adj: typeDict[str, typeList[str]]) -> typeList[typeList[str]]:
    """Computes Strongly Connected Components deterministically in provider-before-consumer order."""
    index_counter = 0
    indices: typeDict[str, int] = {}
    lowlink: typeDict[str, int] = {}
    stack: typeList[str] = []
    on_stack: typeSet[str] = set()
    sccs: typeList[typeList[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for dep in adj.get(node, []):
            if dep not in indices:
                strongconnect(dep)
                if lowlink[dep] < lowlink[node]:
                    lowlink[node] = lowlink[dep]
            elif dep in on_stack and indices[dep] < lowlink[node]:
                lowlink[node] = indices[dep]

        if lowlink[node] == indices[node]:
            comp: typeList[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                comp.append(member)
                if member == node:
                    break
            sccs.append(sorted(comp))

    for node in nodes:
        if node not in indices:
            strongconnect(node)
    return sccs


# -----------------------------------------------------------------------------------------------


def compute_dynamic_topological_tiers(
    *,
    base_path: pathlibPath,
    repo_name_to_path: typeDict[str, str],
    repo_remotes: typeOptional[typeDict[str, str]] = None,
    repo_types: typeOptional[typeDict[str, str]] = None,
    seed_tiers: typeOptional[typeDict[str, int]] = None,
) -> typeDict[str, int]:
    """Computes deterministic topological push tiers dynamically from on-disk repository manifests."""
    seeds = dict(seed_tiers or {})
    types = dict(repo_types or {})
    remotes = dict(repo_remotes or {})

    slug_to_repo: typeDict[str, str] = {}
    for name, rel in repo_name_to_path.items():
        slug_to_repo[name] = name
        slug_to_repo[pathlibPath(rel).name] = name
        remote = remotes.get(name, "")
        if remote:
            slug = _extract_slug_from_remote(remote_url=remote)
            if slug:
                slug_to_repo[slug] = name

    resolved_repo_dirs: typeDict[str, pathlibPath] = {}
    exists_on_disk: typeDict[str, bool] = {}
    for name, rel in repo_name_to_path.items():
        rp = base_path / rel
        has_dir = rp.is_dir()
        exists_on_disk[name] = has_dir
        if has_dir:
            resolved_repo_dirs[name] = rp.resolve()

    dep_graph: typeDict[str, typeSet[str]] = {}
    for name, rel in repo_name_to_path.items():
        rp = base_path / rel
        if exists_on_disk[name]:
            rp_resolved = resolved_repo_dirs[name]
            nested_roots = {
                other_dir
                for other_name, other_dir in resolved_repo_dirs.items()
                if other_name != name and rp_resolved in other_dir.parents
            }
            dep_graph[name] = _discover_repo_internal_deps(
                repo_path=rp,
                repo_name=name,
                slug_to_repo=slug_to_repo,
                nested_repo_roots=nested_roots,
            )
        else:
            dep_graph[name] = set()

    non_sandbox_nodes = sorted(n for n in repo_name_to_path if n != "sandbox-testing")
    valid_non_sandbox = set(non_sandbox_nodes)
    sorted_adj: typeDict[str, typeList[str]] = {
        n: sorted(d for d in dep_graph.get(n, set()) if d in valid_non_sandbox)
        for n in non_sandbox_nodes
    }

    sccs = _tarjan_sccs(nodes=non_sandbox_nodes, adj=sorted_adj)
    scc_of: typeDict[str, int] = {
        member: cid for cid, comp in enumerate(sccs) for member in comp
    }

    tiers: typeDict[str, int] = dict(seeds)
    comp_tiers: typeDict[int, int] = {}

    for cid, comp in enumerate(sccs):
        if comp == ["05-Fleet-Operation"]:
            comp_tier = 0
        elif len(comp) == 1 and not exists_on_disk.get(comp[0], False):
            comp_tier = seeds.get(comp[0], 3)
        else:
            comp_set = set(comp)
            ext_deps = sorted({
                d
                for m in comp
                for d in dep_graph.get(m, set())
                if d not in comp_set and d in scc_of
            })
            all_libs = all(types.get(m, "") == "library" for m in comp)
            if all_libs:
                comp_tier = 0 if not ext_deps else max(comp_tiers[scc_of[d]] + 1 for d in ext_deps)
            else:
                dep_tier = max((comp_tiers[scc_of[d]] + 1 for d in ext_deps), default=0)
                comp_tier = max(3, dep_tier)

        comp_tiers[cid] = comp_tier
        for m in comp:
            tiers[m] = 0 if m == "05-Fleet-Operation" else comp_tier

    if "obsidian-brain" in tiers and exists_on_disk.get("obsidian-brain", False):
        sub_tiers = [
            tiers[sub]
            for sub, rel in repo_name_to_path.items()
            if sub != "obsidian-brain" and rel.startswith("obsidian-brain/") and sub in tiers
        ]
        if sub_tiers:
            tiers["obsidian-brain"] = max(tiers["obsidian-brain"], max(sub_tiers))

    non_sandbox_max = max((t for k, t in tiers.items() if k != "sandbox-testing"), default=3)
    tiers["sandbox-testing"] = max(4, non_sandbox_max + 1)
    return tiers
