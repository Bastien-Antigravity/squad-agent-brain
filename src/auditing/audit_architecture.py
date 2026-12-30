#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Cross-Repository "Big-Picture" Architecture & Invariant Auditor.
Enforces systemic invariants that single-file linters cannot see:
1. Universal SoC Ring Dependency DAG (Foundation rings models/interfaces never import
   Adapter/Runtime rings rest/router/grpc_control/server/cmd/core, plus cycle detection).
2. Topological Tier Dependency Boundary (Tier N never depends on Tier >N; no Tier 3 -> Tier 3).
3. Code <-> Config Capability & Zero-Knowledge Secret-Key Mount Parity across native.yaml,
   host-bridge.yaml, Docker service YAML slices, config-server.yaml, and docker-compose.yaml.
4. AST Test-Count Non-Regression Gate (0 removed tests vs origin/develop) & Hollow-Test Advisory.

DATA FLOW:
1. Resolves workspace root, vault root, and inventory.json.
2. Audits intra-repo import DAGs, cross-repo manifest tiers, config capability slices, and tests.
3. Separates hard architectural ERRORs from evolutionary ADVISORIES.
4. Emits pure JSON (--json) or formatted report and exits 1 iff total_errors > 0.

KEY PARAMETERS:
- path: Optional target repository path.
- is_fleet: Audit the entire fleet (default when path omitted).
- json_output: Emit pure JSON on stdout.
"""

from argparse import ArgumentParser as argArgumentParser
from ast import (
    AsyncFunctionDef as astAsyncFunctionDef,
    ClassDef as astClassDef,
    Constant as astConstant,
    Expr as astExpr,
    FunctionDef as astFunctionDef,
    If as astIf,
    Import as astImport,
    ImportFrom as astImportFrom,
    Module as astModule,
    parse as astParse,
    unparse as astUnparse,
    walk as astWalk,
)
from json import dumps as jsonDumps, load as jsonLoad
from os import walk as osWalk
from pathlib import Path as pathPath
from re import (
    DOTALL as reDotall,
    MULTILINE as reMultiline,
    compile as reCompile,
    findall as reFindall,
    finditer as reFinditer,
    sub as reSub,
)
from subprocess import run as subprocessRun
from sys import exit as sysExit
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional, Set as typeSet, Tuple as typeTuple
from yaml import safe_load as yamlSafeLoad

from microservice_toolbox.utils.bootstrap import bootstrap_microservice as toolboxBootstrapMicroservice

toolboxBootstrapMicroservice(__file__, app_name="squad_agent_audit_architecture")

from lib.orchestration_lib import resolve_vault_and_workspace
from src.fleet.fleet_commander import TOPOLOGICAL_TIERS

# -----------------------------------------------------------------------------------------------

EXCLUDED_DIRS = frozenset({
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "target",
    "dist",
    "build",
    "archive",
    "integration",
})

FOUNDATION_RINGS = frozenset({"models", "interfaces", "schemas"})
ADAPTER_RUNTIME_RINGS = frozenset({
    "rest",
    "router",
    "grpc_control",
    "server",
    "servers",
    "mfe",
    "shipper",
    "supervisor",
    "postgres_browser",
    "cmd",
})

_INFRA_ONLY_SLICES = frozenset({"nats.yaml"})

# -----------------------------------------------------------------------------------------------


def _load_optional_json(*, file_path: pathPath) -> typeOptional[typeDict[str, typeAny]]:
    """Loads an optional JSON manifest if present on disk, returning None when absent."""
    try:
        with open(file_path, "r", encoding="utf-8") as fh:
            data = jsonLoad(fh)
        return data if isinstance(data, dict) else None
    except FileNotFoundError:
        return None


# -----------------------------------------------------------------------------------------------


def discover_container_service_slices(
    *,
    vault_root: pathPath,
    workspace_root: pathPath,
) -> typeList[typeTuple[str, pathPath, str]]:
    """Dynamically maps docker-deployment service YAML slices to owning microservice repositories."""
    slices_dir = workspace_root / "docker-deployment" / "modes" / "docker" / "config" / "services"
    if not slices_dir.is_dir():
        return []

    inv_entries: typeList[typeTuple[str, pathPath]] = []
    inv_path = vault_root / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
    inv_data = _load_optional_json(file_path=inv_path)
    if inv_data is not None:
        for repo in inv_data.get("repositories", []):
            rname = str(repo.get("name", "")).strip()
            rrel = str(repo.get("path", "")).strip()
            if rname and rrel:
                rpath = (workspace_root / rrel).resolve()
                if rpath.is_dir():
                    inv_entries.append((rname, rpath))

    mapped: typeList[typeTuple[str, pathPath, str]] = []
    for slice_path in sorted(slices_dir.glob("*.yaml")):
        slice_file = slice_path.name
        if slice_file in _INFRA_ONLY_SLICES:
            continue
        slug = slice_path.stem.lower()
        matched_name = ""
        matched_path: typeOptional[pathPath] = None
        for rname, rpath in inv_entries:
            rlower = rname.lower()
            if rlower == slug or rlower.endswith(f"-{slug}"):
                matched_name = rname
                matched_path = rpath
                break
        if matched_path is None:
            direct = workspace_root / slice_path.stem
            if direct.is_dir():
                matched_name = direct.name
                matched_path = direct.resolve()
        if matched_path is not None:
            mapped.append((matched_name, matched_path, slice_file))
    return mapped

# -----------------------------------------------------------------------------------------------


def _strip_comments_and_docstrings(*, ext: str, content: str) -> str:
    """Strips comments (and Python docstrings) before scanning literal capability lookups."""
    if ext == ".py":
        try:
            tree = astParse(content)
            doc_ranges: typeList[typeTuple[int, int]] = []
            for parent in astWalk(tree):
                if isinstance(parent, (astModule, astClassDef, astFunctionDef, astAsyncFunctionDef)):
                    if parent.body and isinstance(parent.body[0], astExpr):
                        val = parent.body[0].value
                        if isinstance(val, astConstant) and isinstance(val.value, str):
                            start = getattr(val, "lineno", 0)
                            end = getattr(val, "end_lineno", start)
                            if start:
                                doc_ranges.append((start, end))
            lines = content.splitlines()
            cleaned: typeList[str] = []
            for idx, line in enumerate(lines, 1):
                if any(s <= idx <= e for s, e in doc_ranges):
                    cleaned.append("")
                else:
                    cleaned.append(reSub(r"#.*$", "", line))
            return "\n".join(cleaned)
        except SyntaxError:
            return reSub(r"#.*$", "", content, flags=reMultiline)

    no_block = reSub(r"/\*.*?\*/", "", content, flags=reDotall)
    return reSub(r"(?<!:)//.*$", "", no_block, flags=reMultiline)


# -----------------------------------------------------------------------------------------------


def _find_graph_cycles(*, graph: typeDict[str, typeSet[str]]) -> typeList[typeList[str]]:
    """Finds unique directed cycles in an internal package dependency graph."""
    visited: typeSet[str] = set()
    stack: typeList[str] = []
    in_stack: typeSet[str] = set()
    cycles: typeList[typeList[str]] = []
    seen_canonical: typeSet[typeTuple[str, ...]] = set()

    def dfs(node: str) -> None:
        visited.add(node)
        stack.append(node)
        in_stack.add(node)
        for nxt in sorted(graph.get(node, set())):
            if nxt not in graph:
                continue
            if nxt in in_stack:
                idx = stack.index(nxt)
                cyc = stack[idx:]
                min_i = cyc.index(min(cyc))
                canon = tuple(cyc[min_i:] + cyc[:min_i])
                if canon not in seen_canonical:
                    seen_canonical.add(canon)
                    cycles.append(list(canon) + [canon[0]])
            elif nxt not in visited:
                dfs(nxt)
        stack.pop()
        in_stack.remove(node)

    for node in sorted(graph.keys()):
        if node not in visited:
            dfs(node)
    return cycles


# -----------------------------------------------------------------------------------------------


def audit_soc_rings(*, repo_path: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Checks Foundation -> Adapter/Runtime SoC ring violations and internal package cycles."""
    violations: typeList[typeDict[str, typeAny]] = []
    repo_name = repo_path.name
    if repo_name == "sandbox-testing":
        return violations

    src_dir = repo_path / "src"
    if not src_dir.is_dir():
        return violations

    go_pkg_graph: typeDict[str, typeSet[str]] = {}
    py_mod_graph: typeDict[str, typeSet[str]] = {}
    go_import_re = reCompile(rf'"github\.com/Bastien-Antigravity/{repo_name}/src/([a-zA-Z0-9_-]+)')
    rust_use_re = reCompile(r"\buse\s+crate::([a-zA-Z0-9_]+)")

    for root, dirs, files in osWalk(src_dir):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith(".")]
        rel_dir = pathPath(root).relative_to(src_dir)
        if not rel_dir.parts:
            continue
        pkg = rel_dir.parts[0]

        for fn in sorted(files):
            fp = pathPath(root) / fn
            if fn.endswith(("_test.go", "_test.py", ".pb.go", ".capnp.go", "_pb2.py", "_pb2_grpc.py")) or fn.startswith("test_"):
                continue
            if not fn.endswith((".go", ".py", ".rs")):
                continue
            try:
                content = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

            # Explicit compatibility re-export shims (e.g. Wave 3 interfaces/__init__.py) are documented boundary bridges
            is_compat_shim = (
                fn == "__init__.py" and pkg == "interfaces" and repo_name == "08-Squad-Agent"
            ) or "compat:reexport" in content[:1500]

            imported_pkgs: typeList[typeTuple[str, int]] = []
            if fn.endswith(".go"):
                go_pkg_graph.setdefault(pkg, set())
                for match in reFinditer(go_import_re, content):
                    target_pkg = match.group(1)
                    line_num = content[:match.start()].count("\n") + 1
                    imported_pkgs.append((target_pkg, line_num))
                    if target_pkg != pkg and not is_compat_shim:
                        go_pkg_graph[pkg].add(target_pkg)
            elif fn.endswith(".rs"):
                for match in reFinditer(rust_use_re, content):
                    target_pkg = match.group(1)
                    line_num = content[:match.start()].count("\n") + 1
                    imported_pkgs.append((target_pkg, line_num))
            elif fn.endswith(".py"):
                try:
                    tree = astParse(content, filename=str(fp))
                except SyntaxError:
                    continue
                rel_mod_parts = ("src",) + fp.relative_to(src_dir).with_suffix("").parts
                cur_mod = ".".join(rel_mod_parts)
                if fn != "__init__.py":
                    py_mod_graph.setdefault(cur_mod, set())
                for node in tree.body:
                    # Skip TYPE_CHECKING-only imports
                    if isinstance(node, astIf) and "TYPE_CHECKING" in astUnparse(node.test):
                        continue
                    if isinstance(node, astImportFrom) and node.module and node.module.startswith("src."):
                        parts = node.module.split(".")
                        if len(parts) >= 2:
                            imported_pkgs.append((parts[1], node.lineno))
                            if fn != "__init__.py" and not is_compat_shim and node.module != cur_mod:
                                py_mod_graph[cur_mod].add(node.module)
                    elif isinstance(node, astImport):
                        for alias in node.names:
                            if alias.name.startswith("src."):
                                parts = alias.name.split(".")
                                if len(parts) >= 2:
                                    imported_pkgs.append((parts[1], node.lineno))
                                    if fn != "__init__.py" and not is_compat_shim and alias.name != cur_mod:
                                        py_mod_graph[cur_mod].add(alias.name)

            for target_pkg, line_num in imported_pkgs:
                if target_pkg == pkg:
                    continue
                if pkg in FOUNDATION_RINGS and target_pkg in ADAPTER_RUNTIME_RINGS and not is_compat_shim:
                    violations.append({
                        "rule": "SOC_RING_VIOLATION",
                        "severity": "ERROR",
                        "repo": repo_name,
                        "file": str(fp),
                        "line": line_num,
                        "message": f"Foundation ring 'src/{pkg}' must not import adapter/runtime ring 'src/{target_pkg}'.",
                    })

    for cyc in _find_graph_cycles(graph=go_pkg_graph) + _find_graph_cycles(graph=py_mod_graph):
        violations.append({
            "rule": "CIRCULAR_PACKAGE_IMPORT",
            "severity": "ERROR",
            "repo": repo_name,
            "file": str(src_dir),
            "line": 1,
            "message": f"Circular internal package dependency detected: {' -> '.join(cyc)}",
        })

    return violations


# -----------------------------------------------------------------------------------------------


def audit_tier_boundaries(*, workspace_root: pathPath, repo_paths: typeList[pathPath]) -> typeList[typeDict[str, typeAny]]:
    """Verifies manifest dependencies obey the Tier 0 -> Tier 4 topological DAG without inversions."""
    violations: typeList[typeDict[str, typeAny]] = []
    dep_re = reCompile(r"github\.com/Bastien-Antigravity/([A-Za-z0-9._-]+)")
    # Tier 2 Go libraries form an intentional bootstrap/logger facade cluster documented in AGENTS.md
    allowed_same_tier_libs = frozenset({"flexible-logger", "universal-logger", "microservice-toolbox"})

    for repo_path in repo_paths:
        repo_name = repo_path.name
        repo_tier = TOPOLOGICAL_TIERS.get(repo_name, 3)

        manifest_names = ("go.mod", "Cargo.toml", "pyproject.toml", "requirements.txt", "requirements-ci.txt")
        for mname in manifest_names:
            for mp in repo_path.rglob(mname):
                rel = mp.relative_to(repo_path)
                if len(rel.parts) > 4 or (set(rel.parts[:-1]) & EXCLUDED_DIRS):
                    continue
                try:
                    lines = mp.read_text(encoding="utf-8", errors="ignore").splitlines()
                except OSError:
                    continue
                for idx, line in enumerate(lines, 1):
                    stripped = line.strip()
                    if not stripped or stripped.startswith(("//", "#", "module ")):
                        continue
                    for match in reFinditer(dep_re, stripped):
                        dep_repo = match.group(1).removesuffix(".git")
                        if dep_repo == repo_name or dep_repo not in TOPOLOGICAL_TIERS:
                            continue
                        dep_tier = TOPOLOGICAL_TIERS[dep_repo]
                        if dep_tier > repo_tier:
                            violations.append({
                                "rule": "TIER_BOUNDARY_VIOLATION",
                                "severity": "ERROR",
                                "repo": repo_name,
                                "file": str(mp),
                                "line": idx,
                                "message": f"Tier {repo_tier} repo '{repo_name}' must not depend on higher-tier Tier {dep_tier} repo '{dep_repo}'.",
                            })
                        elif repo_tier == 3 and dep_tier == 3:
                            violations.append({
                                "rule": "TIER_BOUNDARY_VIOLATION",
                                "severity": "ERROR",
                                "repo": repo_name,
                                "file": str(mp),
                                "line": idx,
                                "message": f"Tier 3 microservice '{repo_name}' must not import sibling Tier 3 microservice '{dep_repo}' (extract shared code into microservice-toolbox).",
                            })
                        elif dep_tier == repo_tier and repo_name not in allowed_same_tier_libs and dep_repo not in allowed_same_tier_libs:
                            violations.append({
                                "rule": "TIER_BOUNDARY_VIOLATION",
                                "severity": "ERROR",
                                "repo": repo_name,
                                "file": str(mp),
                                "line": idx,
                                "message": f"Same-tier dependency '{repo_name}' -> '{dep_repo}' (Tier {repo_tier}) violates strict DAG.",
                            })

    return violations


# -----------------------------------------------------------------------------------------------


def _load_yaml_caps(*, yaml_path: pathPath) -> typeSet[str]:
    """Returns declared capability names from a YAML configuration file."""
    if not yaml_path.exists():
        return set()
    try:
        doc = yamlSafeLoad(yaml_path.read_text(encoding="utf-8")) or {}
    except Exception:
        return set()
    if not isinstance(doc, dict):
        return set()
    caps = set((doc.get("capabilities") or {}).keys())
    for k, v in doc.items():
        if k not in ("common", "local", "capabilities") and isinstance(v, dict):
            caps.add(k)
    return caps


# -----------------------------------------------------------------------------------------------


def audit_config_slice_and_secret_parity(*, workspace_root: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Cross-checks code capability lookups against native.yaml, host-bridge.yaml, and Docker YAML slices."""
    violations: typeList[typeDict[str, typeAny]] = []
    deploy_dir = workspace_root / "docker-deployment"
    if not deploy_dir.is_dir():
        return violations

    native_caps = _load_yaml_caps(yaml_path=deploy_dir / "modes" / "local" / "config" / "native.yaml")
    bridge_caps = _load_yaml_caps(yaml_path=deploy_dir / "modes" / "docker" / "config" / "host-bridge.yaml")
    slices_dir = deploy_dir / "modes" / "docker" / "config" / "services"
    prod_slices_dir = deploy_dir / "modes" / "production" / "config" / "services"
    broadcast_caps = _load_yaml_caps(yaml_path=slices_dir / "config-server.yaml")
    prod_broadcast_caps = _load_yaml_caps(yaml_path=prod_slices_dir / "config-server.yaml")

    cap_call_re = reCompile(
        r"""(?:GetListenAddr|GetGRPCListenAddr|GetRESTAddr|GetCapability|get_listen_addr|get_grpc_listen_addr|get_rest_addr|get_capability)\s*\(\s*["']([a-z][a-z0-9_]+)["']"""
    )

    vault_root = workspace_root / "obsidian-brain"
    for repo_name, repo_path, slice_file in discover_container_service_slices(
        vault_root=vault_root,
        workspace_root=workspace_root,
    ):
        if not repo_path.is_dir():
            continue
        slice_path = slices_dir / slice_file
        slice_caps = _load_yaml_caps(yaml_path=slice_path)
        docker_effective_caps = slice_caps | broadcast_caps
        prod_slice_path = prod_slices_dir / slice_file
        prod_slice_caps = _load_yaml_caps(yaml_path=prod_slice_path) if prod_slice_path.is_file() else set()
        prod_effective_caps = (prod_slice_caps | prod_broadcast_caps) if prod_slice_path.is_file() else set()

        for root, dirs, files in osWalk(repo_path):
            dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and d not in ("tests", "test", "examples") and not d.startswith(".")]
            for fn in sorted(files):
                if not fn.endswith((".go", ".py", ".rs")):
                    continue
                if fn.endswith(("_test.go", "_test.py")) or fn.startswith("test_") or fn == "validate_compliance.py":
                    continue
                fp = pathPath(root) / fn
                if "auditing" in fp.parts and "compliance" in fp.parts:
                    continue
                try:
                    raw = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                cleaned = _strip_comments_and_docstrings(ext=fp.suffix.lower(), content=raw)
                for match in reFinditer(cap_call_re, cleaned):
                    cap = match.group(1)
                    if cap in ("capability_name", "service_name", "my_service"):
                        continue
                    line_num = cleaned[:match.start()].count("\n") + 1
                    if native_caps and cap not in native_caps:
                        violations.append({
                            "rule": "CONFIG_CAPABILITY_MISSING_NATIVE",
                            "severity": "ERROR",
                            "repo": repo_name,
                            "file": str(fp),
                            "line": line_num,
                            "message": f"Code queries capability '{cap}' which is missing from native.yaml.",
                        })
                    if docker_effective_caps and cap not in docker_effective_caps:
                        violations.append({
                            "rule": "CONFIG_CAPABILITY_MISSING_DOCKER",
                            "severity": "ERROR",
                            "repo": repo_name,
                            "file": str(fp),
                            "line": line_num,
                            "message": f"Code queries capability '{cap}' which is absent from both {slice_file} and config-server.yaml broadcast.",
                        })
                    if prod_effective_caps and cap not in prod_effective_caps:
                        violations.append({
                            "rule": "CONFIG_CAPABILITY_MISSING_PRODUCTION",
                            "severity": "ERROR",
                            "repo": repo_name,
                            "file": str(fp),
                            "line": line_num,
                            "message": f"Code queries capability '{cap}' which is absent from production {slice_file} and config-server.yaml broadcast.",
                        })
                    if bridge_caps and cap not in bridge_caps and cap not in ("file_system", "fleet_operation"):
                        violations.append({
                            "rule": "CONFIG_CAPABILITY_MISSING_BRIDGE",
                            "severity": "ERROR",
                            "repo": repo_name,
                            "file": str(fp),
                            "line": line_num,
                            "message": f"Code queries capability '{cap}' which is missing from modes/docker/config/host-bridge.yaml.",
                        })

    # Verify Phase 2-4 Hybrid Distributed Security mount invariants across docker-compose files
    for rel_compose in ("modes/docker/docker-compose.yaml", "modes/production/docker-compose.yaml", "docker-compose.yaml"):
        compose_path = deploy_dir / rel_compose
        if not compose_path.exists():
            continue
        try:
            doc = yamlSafeLoad(compose_path.read_text(encoding="utf-8")) or {}
        except Exception:
            continue
        services = doc.get("services", {}) or {}
        for svc_name, svc_cfg in services.items():
            if not isinstance(svc_cfg, dict):
                continue
            for vol in svc_cfg.get("volumes", []) or []:
                vol_str = str(vol)
                sanitized_vol = reSub(r"\$\{[^}]+\}", "ENV", vol_str)
                parts = sanitized_vol.split(":")
                container_target = parts[1] if len(parts) >= 2 else ""
                if "ca.key" in vol_str or container_target in ("/etc/bastien/tls", "/etc/bastien/keys"):
                    violations.append({
                        "rule": "CONTAINER_SECRET_MOUNT_VIOLATION",
                        "severity": "ERROR",
                        "repo": "docker-deployment",
                        "file": str(compose_path),
                        "line": 1,
                        "message": f"Container '{svc_name}' must NEVER mount CA private key or raw key directory: '{vol_str}'.",
                    })
                if svc_name == "web-interface":
                    is_global_or_foreign_pem = (
                        "private.pem" in vol_str
                        or (
                            ".pem" in container_target
                            and "public" not in container_target
                            and not container_target.endswith("/web-interface.pem")
                        )
                    )
                    if is_global_or_foreign_pem:
                        violations.append({
                            "rule": "ZERO_KNOWLEDGE_KEY_LEAK",
                            "severity": "ERROR",
                            "repo": "docker-deployment",
                            "file": str(compose_path),
                            "line": 1,
                            "message": f"Container 'web-interface' must NOT mount global or cross-service RSA private key '{vol_str}'.",
                        })

    # Verify config-server.yaml broadcast capabilities (docker & production) never expose cross-service secrets
    for cs_slice_path in (slices_dir / "config-server.yaml", prod_slices_dir / "config-server.yaml"):
        try:
            cs_doc = yamlSafeLoad(cs_slice_path.read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            continue
        except Exception:
            cs_doc = {}
        cs_caps = cs_doc.get("capabilities", {}) or {}
        forbidden_secret_keys = frozenset({"token", "password", "chat_id", "allowed_users"})
        for cap_name, cap_val in cs_caps.items():
            if not isinstance(cap_val, dict):
                continue
            for k, v in cap_val.items():
                if k in forbidden_secret_keys or "ENC(" in str(v):
                    violations.append({
                        "rule": "BROADCAST_SECRET_LEAK",
                        "severity": "ERROR",
                        "repo": "docker-deployment",
                        "file": str(cs_slice_path),
                        "line": 1,
                        "message": f"config-server.yaml capabilities.{cap_name}.{k} must not broadcast secret values.",
                    })

    # Verify zero unencrypted secrets exist in committed docker-deployment YAML config slices
    from src.auditing.audit_secret_leakage import SecretLeakAuditor
    sec_auditor = SecretLeakAuditor(workspace_root=workspace_root)
    for sec_v in sec_auditor.audit_config_files(include_runtime_store=False):
        violations.append({
            "rule": sec_v.get("rule", "UNENCRYPTED_CONFIG_SECRET"),
            "severity": "ERROR",
            "repo": "docker-deployment",
            "file": sec_v.get("file", str(deploy_dir)),
            "line": int(sec_v.get("line", 1)),
            "message": sec_v.get("message", "Unencrypted secret detected in configuration file."),
        })

    return violations


# -----------------------------------------------------------------------------------------------


def count_tests_in_source(*, ext: str, content: str) -> int:
    """Counts test function definitions in Go, Python, Rust, or JS test source text."""
    if ext == ".go":
        return len(reFindall(r"^\s*func\s+Test[A-Za-z0-9_]*\s*\(", content, flags=reMultiline))
    if ext == ".py":
        try:
            tree = astParse(content)
            return sum(
                1 for n in astWalk(tree)
                if isinstance(n, (astFunctionDef, astAsyncFunctionDef)) and n.name.startswith("test_")
            )
        except SyntaxError:
            return len(reFindall(r"^\s*(?:async\s+)?def\s+test_[A-Za-z0-9_]*\s*\(", content, flags=reMultiline))
    if ext == ".rs":
        return len(reFindall(r"#\[(?:tokio::)?test\]", content))
    if ext == ".js":
        return len(reFindall(r"\b(?:test|it)\s*\(", content))
    return 0


# -----------------------------------------------------------------------------------------------


def audit_test_integrity(*, repo_path: pathPath) -> typeDict[str, typeList[typeDict[str, typeAny]]]:
    """Enforces 0-removed-tests non-regression vs origin/develop (ERROR) and flags 0-assertion hollow tests (ADVISORY)."""
    errors: typeList[typeDict[str, typeAny]] = []
    advisories: typeList[typeDict[str, typeAny]] = []
    repo_name = repo_path.name

    # 1. AST test-count non-regression against origin/develop on modified, deleted, and untracked test files
    if (repo_path / ".git").exists():
        try:
            diff_res = subprocessRun(
                ["git", "diff", "--name-only", "origin/develop"],
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                check=False,
            )
            status_res = subprocessRun(
                ["git", "status", "--porcelain"],
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                check=False,
            )
            untracked_res = subprocessRun(
                ["git", "ls-files", "--others", "--exclude-standard"],
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError:
            return {"errors": errors, "advisories": advisories}
        if diff_res.returncode == 0:
            raw_changed: set[str] = set()
            for rel in diff_res.stdout.splitlines():
                if rel.strip():
                    raw_changed.add(rel.strip())
            if status_res.returncode == 0:
                for line in status_res.stdout.splitlines():
                    if len(line) >= 4:
                        rel_part = line[3:].strip()
                        if " -> " in rel_part:
                            old_p, new_p = rel_part.split(" -> ", 1)
                            raw_changed.add(old_p.strip())
                            raw_changed.add(new_p.strip())
                        elif rel_part:
                            raw_changed.add(rel_part)
            if untracked_res.returncode == 0:
                for rel in untracked_res.stdout.splitlines():
                    if rel.strip():
                        raw_changed.add(rel.strip())

            changed_test_files = [
                rel for rel in sorted(raw_changed)
                if (
                    rel.endswith(("_test.go", "_test.py", ".test.js"))
                    or pathPath(rel).name.startswith("test_")
                    or (rel.endswith(".rs") and ("tests/" in rel or rel.startswith("tests/")))
                )
            ]
            if changed_test_files:
                base_total = 0
                wt_total = 0
                for rel in changed_test_files:
                    ext = pathPath(rel).suffix.lower()
                    show_res = subprocessRun(
                        ["git", "show", f"origin/develop:{rel}"],
                        cwd=str(repo_path),
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if show_res.returncode == 0:
                        base_total += count_tests_in_source(ext=ext, content=show_res.stdout)
                    wt_file = repo_path / rel
                    try:
                        wt_content = wt_file.read_text(encoding="utf-8", errors="ignore")
                    except OSError:
                        wt_content = None
                    if wt_content is not None:
                        wt_total += count_tests_in_source(ext=ext, content=wt_content)
                if wt_total < base_total:
                    errors.append({
                        "rule": "TEST_REMOVAL_REGRESSION",
                        "severity": "ERROR",
                        "repo": repo_name,
                        "file": str(repo_path),
                        "line": 1,
                        "message": f"Test count regressed relative to origin/develop ({base_total} -> {wt_total} across modified test files). Deleting tests is prohibited.",
                    })

    # 2. Hollow-test advisory detector (Python tests with zero assertions inside function body)
    assertion_tokens = (
        "assert",
        "require.",
        "t.Error",
        "t.Fatal",
        "t.Fail",
        "t.Run",
        "pytest.raises",
        "pytestRaises",
        "Raises(",
        "raises(",
        "self.assert",
        "assertRaises",
        "assert_called",
        "assert_not_called",
        "pytest.fail",
        "self.fail(",
    )
    for root, dirs, files in osWalk(repo_path):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith(".")]
        for fn in sorted(files):
            if not (fn.startswith("test_") and fn.endswith(".py")):
                continue
            fp = pathPath(root) / fn
            try:
                content = fp.read_text(encoding="utf-8", errors="ignore")
                tree = astParse(content, filename=str(fp))
            except (OSError, SyntaxError):
                continue
            for node in astWalk(tree):
                if not isinstance(node, (astFunctionDef, astAsyncFunctionDef)) or not node.name.startswith("test_"):
                    continue
                body_src = "\n".join(astUnparse(stmt) for stmt in node.body)
                if not any(tok in body_src for tok in assertion_tokens):
                    advisories.append({
                        "rule": "HOLLOW_TEST",
                        "severity": "ADVISORY",
                        "repo": repo_name,
                        "file": str(fp),
                        "line": node.lineno,
                        "message": f"Test '{node.name}' contains no detectable assertion calls.",
                    })

    return {"errors": errors, "advisories": advisories}


# -----------------------------------------------------------------------------------------------


def run_architecture_audit(
    *,
    target: typeOptional[pathPath] = None,
    is_fleet: bool = False,
) -> typeDict[str, typeAny]:
    """Executes all cross-repo big-picture architectural audits."""
    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    if is_fleet:
        inv_path = vault_root / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
        repo_paths: typeList[pathPath] = []
        try:
            with open(inv_path, "r", encoding="utf-8") as f:
                data = jsonLoad(f)
        except FileNotFoundError:
            data = {}
        for entry in data.get("repositories", []):
            if entry.get("exclude_from_compliance", False):
                continue
            rel = entry.get("path", "").lstrip("./")
            rp = (workspace_root / rel).resolve()
            if rp.is_dir():
                repo_paths.append(rp)
    else:
        repo_paths = [target.resolve() if target else pathPath.cwd().resolve()]

    errors: typeList[typeDict[str, typeAny]] = []
    advisories: typeList[typeDict[str, typeAny]] = []

    for rp in repo_paths:
        errors.extend(audit_soc_rings(repo_path=rp))
        test_res = audit_test_integrity(repo_path=rp)
        errors.extend(test_res["errors"])
        advisories.extend(test_res["advisories"])

    errors.extend(audit_tier_boundaries(workspace_root=workspace_root, repo_paths=repo_paths))
    if is_fleet or any(rp.name == "docker-deployment" for rp in repo_paths):
        errors.extend(audit_config_slice_and_secret_parity(workspace_root=workspace_root))

    return {
        "status": "pass" if len(errors) == 0 else "fail",
        "repos_audited": len(repo_paths),
        "total_errors": len(errors),
        "total_advisories": len(advisories),
        "errors": errors,
        "advisories": advisories,
    }


# -----------------------------------------------------------------------------------------------


def main() -> None:
    parser = argArgumentParser(description="Big-Picture Cross-Repository Architecture & Invariant Auditor")
    parser.add_argument("path", nargs="?", default=None, help="Optional target repository path")
    parser.add_argument("--repo", "-r", type=str, default=None, help="Target repository name")
    parser.add_argument("--fleet", action="store_true", help="Audit full ecosystem architecture")
    parser.add_argument("--json", "-j", action="store_true", help="Emit pure JSON output on stdout")
    args = parser.parse_args()

    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    target_path: typeOptional[pathPath] = None
    if args.repo:
        for cand in (workspace_root / args.repo, vault_root / args.repo):
            if cand.exists():
                target_path = cand
                break
        if target_path is None:
            target_path = pathPath(args.repo)
    elif args.path:
        target_path = pathPath(args.path)

    use_fleet = args.fleet or (target_path is None)
    report = run_architecture_audit(target=target_path, is_fleet=use_fleet)

    if args.json:
        print(jsonDumps(report, indent=2))
        sysExit(0 if report["total_errors"] == 0 else 1)

    print("=" * 80)
    print("🏛️ BIG-PICTURE CROSS-REPO ARCHITECTURE AUDIT")
    print("=" * 80)
    print(
        f"Repositories Audited: {report['repos_audited']} | "
        f"Errors: {report['total_errors']} | Advisories: {report['total_advisories']}\n"
    )
    for err in report["errors"]:
        print(f"  ❌ [{err['rule']}] ({err['repo']}) {err['file']}:{err['line']} — {err['message']}")
    for adv in report["advisories"][:20]:
        print(f"  ℹ️  [{adv['rule']}] ({adv['repo']}) {adv['file']}:{adv['line']} — {adv['message']}")
    if report["total_errors"] == 0:
        print("✅ Architecture Gate: ALL CLEAR (SoC rings, Tier DAG, Config slices, Test non-regression verified).")
    print("=" * 80)
    sysExit(0 if report["total_errors"] == 0 else 1)


if __name__ == "__main__":
    main()
