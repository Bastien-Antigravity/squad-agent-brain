#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Microservice-Toolbox Enforcement, Polyglot Parity, and Rule-of-Three Promotion Radar.
Covers both directions of microservice-toolbox governance:
1. Enforcement (ERROR): Detects Tier 3 microservices bypassing existing microservice-toolbox
   modules (raw nats.Connect, raw /api/v1/register or /api/v1/telemetry/wiretap HTTP calls,
   raw signal.Notify/signal.signal) and verifies core polyglot module parity inside toolbox.
2. Promotion Radar (ADVISORY): Scans Tier 3 microservices for recurring infrastructure code
   implemented independently in >=2 services (HTTP M2M auth, Postgres verify-full mTLS builders,
   gRPC auto-hello DynamicTransportCredentials, atomic .tmp+fsync+rename writers) that are
   prime candidates to add into microservice-toolbox.

DATA FLOW:
1. Scans Tier 3 microservice source files with comments/docstrings stripped.
2. Evaluates TOOLBOX_BYPASS_* rules and polyglot SDK parity checks.
3. Aggregates cross-service infrastructure clones for the Rule-of-Three promotion radar.
4. Emits pure JSON (--json) or formatted CLI report and exits 1 iff total_errors > 0.

KEY PARAMETERS:
- path: Optional target repository path.
- is_fleet: Audit full fleet (default when path omitted).
- json_output: Emit pure JSON on stdout.
"""

from argparse import ArgumentParser as argArgumentParser
from json import dumps as jsonDumps, load as jsonLoad
from os import walk as osWalk
from pathlib import Path as pathPath
from re import compile as reCompile, search as reSearch
from sys import exit as sysExit
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional, Set as typeSet, Tuple as typeTuple

from microservice_toolbox.utils.bootstrap import bootstrap_microservice as toolboxBootstrapMicroservice

toolboxBootstrapMicroservice(__file__, app_name="squad_agent_audit_toolbox")

from lib.orchestration_lib import resolve_vault_and_workspace
from src.auditing.audit_architecture import _strip_comments_and_docstrings
from src.auditing.compliance.infra_rules import audit_toolbox_bypass_impl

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
    "tests",
    "test",
    "examples",
})

_NON_SERVICE_GO_CMD_NAMES = frozenset({"config-cli", "config-tool"})

_NON_MICROSERVICE_WORKSPACE_DIRS = frozenset({
    "microservice-toolbox",
    "safe-socket",
    "distributed-config",
    "flexible-logger",
    "universal-logger",
    "docker-deployment",
    "sandbox-testing",
    "obsidian-brain",
    "05-Fleet-Operation",
})

_HARDCODED_STANDALONE_RE = reCompile(r"""\b(?:load_config|toolboxLoadConfig|LoadConfig)\s*\(\s*["']standalone["']""")

PROMOTION_PATTERNS: typeDict[str, typeTuple[str, str, str]] = {
    "httpauth_m2m_guard": (
        r"X-Bastien-Service-Token|ServiceAuthMiddleware|requireServiceToken|verify_m2m_token",
        "microservice-toolbox/{go,python,rust}/httpauth",
        "Constant-time HTTP M2M service token / RBAC middleware duplicated across services.",
    ),
    "postgres_mtls_dsn": (
        r"sslmode=verify-full|sslrootcert=",
        "microservice-toolbox/{go,python}/database",
        "TimescaleDB/PostgreSQL verify-full mTLS DSN & SSLContext builder duplicated across services.",
    ),
    "grpc_auto_hello_mtls": (
        r"\b(?:peekTLSClientHello|isTLSClientHello)\b",
        "microservice-toolbox/go/pkg/network",
        "gRPC dual-mode auto-hello (mTLS + local plaintext) credentials duplicated across Go services.",
    ),
    "atomic_file_persist": (
        r"\.tmp[\"'].*(?:os\.Rename|osReplace)|(?:os\.Rename|osReplace)\([^)]*\.tmp",
        "microservice-toolbox/{go,python,rust}/atomicfile",
        "Crash-safe write-to-.tmp + fsync + atomic rename pattern implemented independently across services.",
    ),
}

# -----------------------------------------------------------------------------------------------


def audit_polyglot_toolbox_parity(*, workspace_root: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Verifies core microservice-toolbox modules remain present across Go, Python, Rust, and C++."""
    errors: typeList[typeDict[str, typeAny]] = []
    tb_root = workspace_root / "microservice-toolbox"
    if not tb_root.is_dir():
        return errors

    expected_paths = {
        "go": [
            "go/pkg/bootstrap",
            "go/pkg/config",
            "go/pkg/conn_manager",
            "go/pkg/connectivity",
            "go/pkg/lifecycle",
            "go/pkg/messaging",
            "go/pkg/network",
            "go/pkg/notification",
            "go/pkg/schemas/logger",
            "go/pkg/schemas/notifier",
            "go/pkg/spec",
            "go/pkg/wiretap",
        ],
        "python": [
            "python/microservice_toolbox/config",
            "python/microservice_toolbox/conn_manager",
            "python/microservice_toolbox/connectivity",
            "python/microservice_toolbox/lifecycle",
            "python/microservice_toolbox/messaging",
            "python/microservice_toolbox/notification",
            "python/microservice_toolbox/spec.py",
            "python/microservice_toolbox/wiretap.py",
        ],
        "rust": [
            "rust/src/config",
            "rust/src/conn_manager",
            "rust/src/connectivity",
            "rust/src/contracts.rs",
            "rust/src/lifecycle",
            "rust/src/messaging",
            "rust/src/notification",
            "rust/src/spec",
            "rust/src/wiretap",
        ],
        "cpp": [
            "cpp/include/microservice_toolbox/spec",
            "cpp/include/microservice_toolbox/wiretap",
        ],
    }

    for lang, rel_list in expected_paths.items():
        for rel in rel_list:
            if not (tb_root / rel).exists():
                errors.append({
                    "rule": "TOOLBOX_POLYGLOT_PARITY_DRIFT",
                    "severity": "ERROR",
                    "repo": "microservice-toolbox",
                    "file": str(tb_root / rel),
                    "line": 1,
                    "message": f"Missing canonical {lang} microservice-toolbox module '{rel}'.",
                })
    return errors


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


def _read_optional_text(*, file_path: pathPath) -> str:
    """Reads an optional UTF-8 source file if present on disk, returning empty string when absent."""
    try:
        return file_path.read_text(encoding="utf-8", errors="ignore")
    except FileNotFoundError:
        return ""


# -----------------------------------------------------------------------------------------------


def discover_fleet_microservices(*, vault_root: pathPath, workspace_root: pathPath) -> typeList[pathPath]:
    """Dynamically discovers active microservice repository directories from inventory.json and service-registry.json."""
    discovered: typeList[pathPath] = []
    seen: typeSet[pathPath] = set()

    def _register(candidate: pathPath) -> None:
        resolved = candidate.resolve()
        if resolved.is_dir() and resolved not in seen:
            seen.add(resolved)
            discovered.append(resolved)

    repo_control = vault_root / "05-Fleet-Operation" / "00-Repo-Control"
    inv_data = _load_optional_json(file_path=repo_control / "inventory.json")
    if inv_data is not None:
        for repo in inv_data.get("repositories", []):
            if repo.get("exclude_from_compliance"):
                continue
            if "microservice" not in str(repo.get("repo_type", "")):
                continue
            raw_rel = str(repo.get("path", "")).strip()
            if raw_rel:
                _register(workspace_root / raw_rel)

    reg_data = _load_optional_json(file_path=repo_control / "service-registry.json")
    if reg_data is not None:
        for app in (reg_data.get("services") or {}).get("application", []):
            svc_name = str(app.get("name", "")).strip()
            if not svc_name:
                continue
            for cand in (workspace_root / svc_name, vault_root / svc_name):
                _register(cand)

    if inv_data is None and reg_data is None and workspace_root.is_dir():
        for child in sorted(workspace_root.iterdir()):
            if child.is_dir() and not child.name.startswith(".") and child.name not in _NON_MICROSERVICE_WORKSPACE_DIRS:
                _register(child)
        for vault_svc in ("08-Squad-Agent", "09-RAG-Engine"):
            _register(vault_root / vault_svc)

    return sorted(discovered)


# -----------------------------------------------------------------------------------------------


def _find_microservice_entrypoints(*, repo_path: pathPath) -> typeList[pathPath]:
    """Locates primary Go, Python, Rust, or C++ service entrypoints in repo_path."""
    entrypoints: typeList[pathPath] = []

    cmd_dir = repo_path / "cmd"
    if cmd_dir.is_dir():
        for main_go in sorted(cmd_dir.glob("*/main.go")):
            cmd_name = main_go.parent.name
            if cmd_name.startswith("lib") or cmd_name in _NON_SERVICE_GO_CMD_NAMES:
                continue
            entrypoints.append(main_go)

    py_main = repo_path / "main.py"
    if py_main.is_file():
        entrypoints.append(py_main)

    rs_main = repo_path / "src" / "main.rs"
    if rs_main.is_file():
        entrypoints.append(rs_main)

    cpp_main = repo_path / "src" / "main.cpp"
    if cpp_main.is_file():
        entrypoints.append(cpp_main)

    return entrypoints


# -----------------------------------------------------------------------------------------------


def audit_microservice_startup_contract(*, repo_path: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Verifies that a microservice entrypoint initializes via canonical microservice-toolbox startup APIs."""
    errors: typeList[typeDict[str, typeAny]] = []
    repo_name = repo_path.name
    entrypoints = _find_microservice_entrypoints(repo_path=repo_path)
    if not entrypoints:
        errors.append({
            "rule": "MICROSERVICE_ENTRYPOINT_MISSING",
            "severity": "ERROR",
            "repo": repo_name,
            "file": str(repo_path),
            "line": 1,
            "message": f"Active microservice '{repo_name}' has no primary entrypoint (cmd/*/main.go, main.py, src/main.rs, or src/main.cpp).",
        })
        return errors

    for ep in entrypoints:
        ext = ep.suffix.lower()
        try:
            raw = ep.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        cleaned = _strip_comments_and_docstrings(ext=ext, content=raw)
        lines = raw.splitlines()

        def _has_safe_ignore(line_idx: int) -> bool:
            cur = lines[line_idx - 1] if 1 <= line_idx <= len(lines) else ""
            prev = lines[line_idx - 2] if 2 <= line_idx <= len(lines) else ""
            return "safe:ignore" in cur or "safe:ignore" in prev

        if ext == ".go":
            if "BootstrapService(" not in cleaned and "BootstrapServiceSafe(" not in cleaned:
                errors.append({
                    "rule": "TOOLBOX_STARTUP_MISSING",
                    "severity": "ERROR",
                    "repo": repo_name,
                    "file": str(ep),
                    "line": 1,
                    "message": "Go microservice entrypoint must boot via microservice-toolbox BootstrapService / BootstrapServiceSafe.",
                })
        elif ext == ".py":
            combined_cleaned = cleaned
            if "src.bootstrap" in cleaned:
                boot_raw = _read_optional_text(file_path=repo_path / "src" / "bootstrap" / "__init__.py")
                if boot_raw:
                    combined_cleaned += "\n" + _strip_comments_and_docstrings(ext=".py", content=boot_raw)
            if "init_microservice(" not in combined_cleaned and "toolboxInitMicroservice(" not in combined_cleaned:
                errors.append({
                    "rule": "TOOLBOX_STARTUP_MISSING",
                    "severity": "ERROR",
                    "repo": repo_name,
                    "file": str(ep),
                    "line": 1,
                    "message": "Python microservice entrypoint (or src/bootstrap/__init__.py) must boot via microservice_toolbox.init_microservice(...).",
                })
        elif ext == ".rs":
            if "microservice_toolbox" not in cleaned or "load_config(" not in cleaned:
                errors.append({
                    "rule": "TOOLBOX_STARTUP_MISSING",
                    "severity": "ERROR",
                    "repo": repo_name,
                    "file": str(ep),
                    "line": 1,
                    "message": "Rust microservice entrypoint must initialize configuration via microservice_toolbox::config::load_config(...).",
                })
        elif ext == ".cpp":
            if "microservice_toolbox::config::LoadConfig(" not in cleaned:
                errors.append({
                    "rule": "TOOLBOX_STARTUP_MISSING",
                    "severity": "ERROR",
                    "repo": repo_name,
                    "file": str(ep),
                    "line": 1,
                    "message": "C++ microservice entrypoint must initialize configuration via microservice_toolbox::config::LoadConfig(...).",
                })

        for idx, line_text in enumerate(cleaned.splitlines(), 1):
            if reSearch(_HARDCODED_STANDALONE_RE, line_text) and not _has_safe_ignore(idx):
                errors.append({
                    "rule": "TOOLBOX_STARTUP_HARDCODED_PROFILE",
                    "severity": "ERROR",
                    "repo": repo_name,
                    "file": str(ep),
                    "line": idx,
                    "message": (
                        "Microservice entrypoint hardcodes load_config(\"standalone\") / LoadConfig(\"standalone\"). "
                        "Use init_microservice / BootstrapService or resolve CONFIG_PROFILE & DOCKER_ENV dynamically."
                    ),
                })

    return errors


# -----------------------------------------------------------------------------------------------


def discover_toolbox_promotion_candidates(
    *,
    workspace_root: pathPath,
    vault_root: typeOptional[pathPath] = None,
) -> typeList[typeDict[str, typeAny]]:
    """Detects recurring infrastructure patterns implemented independently in >=2 active microservices."""
    advisories: typeList[typeDict[str, typeAny]] = []
    compiled = {k: reCompile(v[0]) for k, v in PROMOTION_PATTERNS.items()}
    hits_by_pattern: typeDict[str, typeDict[str, typeList[str]]] = {k: {} for k in PROMOTION_PATTERNS}
    resolved_vault = vault_root if vault_root is not None else (workspace_root / "obsidian-brain")
    microservice_dirs = discover_fleet_microservices(vault_root=resolved_vault, workspace_root=workspace_root)

    for svc_dir in microservice_dirs:
        if not svc_dir.is_dir():
            continue
        svc_name = svc_dir.name
        for root, dirs, files in osWalk(svc_dir):
            dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith(".")]
            for fn in sorted(files):
                if not fn.endswith((".go", ".py", ".rs")):
                    continue
                if fn.endswith(("_test.go", "_test.py")) or fn.startswith("test_"):
                    continue
                fp = pathPath(root) / fn
                if "auditing" in fp.parts:
                    continue
                try:
                    raw = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                cleaned = _strip_comments_and_docstrings(ext=fp.suffix.lower(), content=raw)
                for pat_key, rx in compiled.items():
                    if pat_key == "grpc_auto_hello_mtls" and "microservice-toolbox/go/pkg/network" in raw:
                        continue
                    if reSearch(rx, cleaned):
                        rel_str = fp.relative_to(workspace_root).as_posix()
                        hits_by_pattern[pat_key].setdefault(svc_name, []).append(rel_str)

    for pat_key, svc_hits in hits_by_pattern.items():
        if len(svc_hits) >= 2:
            _, suggested_pkg, desc = PROMOTION_PATTERNS[pat_key]
            sample_files = [flist[0] for flist in svc_hits.values()]
            advisories.append({
                "rule": "TOOLBOX_PROMOTION_CANDIDATE",
                "severity": "ADVISORY",
                "pattern": pat_key,
                "service_count": len(svc_hits),
                "services": sorted(svc_hits.keys()),
                "files": sorted(sample_files),
                "suggested_target": suggested_pkg,
                "message": f"{desc} Found in {len(svc_hits)} services ({', '.join(sorted(svc_hits.keys()))}) -> promote to `{suggested_pkg}`.",
            })

    return advisories


# -----------------------------------------------------------------------------------------------


def run_toolbox_audit(
    *,
    target: typeOptional[pathPath] = None,
    is_fleet: bool = False,
) -> typeDict[str, typeAny]:
    """Executes toolbox bypass enforcement, startup contract checks, polyglot SDK parity, and promotion radar."""
    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    errors: typeList[typeDict[str, typeAny]] = []
    fleet_microservices = discover_fleet_microservices(vault_root=vault_root, workspace_root=workspace_root)
    fleet_ms_set = set(fleet_microservices)

    if is_fleet:
        scan_dirs = fleet_microservices
        errors.extend(audit_polyglot_toolbox_parity(workspace_root=workspace_root))
        advisories = discover_toolbox_promotion_candidates(workspace_root=workspace_root, vault_root=vault_root)
    else:
        resolved = target.resolve() if target else pathPath.cwd().resolve()
        scan_dirs = [resolved]
        if resolved.name == "microservice-toolbox":
            errors.extend(audit_polyglot_toolbox_parity(workspace_root=workspace_root))
        advisories = []

    for sdir in scan_dirs:
        if sdir.is_dir() and sdir.resolve() in fleet_ms_set:
            errors.extend(audit_microservice_startup_contract(repo_path=sdir))

        if sdir.is_file():
            files_to_scan = [sdir]
        else:
            files_to_scan = []
            for root, dirs, files in osWalk(sdir):
                dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith(".")]
                for fn in sorted(files):
                    if fn.endswith((".go", ".py", ".rs")) and not fn.endswith(("_test.go", "_test.py")) and not fn.startswith("test_"):
                        files_to_scan.append(pathPath(root) / fn)

        for fp in files_to_scan:
            try:
                content = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            bypass_hits = audit_toolbox_bypass_impl(
                file_path=fp,
                ext=fp.suffix.lower(),
                content=content,
                lines=content.splitlines(),
            )
            for hit in bypass_hits:
                errors.append({
                    "rule": hit["rule"],
                    "severity": "ERROR",
                    "repo": sdir.name,
                    "file": hit["file"],
                    "line": hit["line"],
                    "message": hit["message"],
                })

    return {
        "status": "pass" if len(errors) == 0 else "fail",
        "repos_audited": len(scan_dirs),
        "total_errors": len(errors),
        "total_advisories": len(advisories),
        "errors": errors,
        "advisories": advisories,
    }


# -----------------------------------------------------------------------------------------------


def main() -> None:
    parser = argArgumentParser(description="Microservice-Toolbox Enforcement, Parity & Rule-of-Three Promotion Radar")
    parser.add_argument("path", nargs="?", default=None, help="Optional target repository or file path")
    parser.add_argument("--repo", "-r", type=str, default=None, help="Target repository name")
    parser.add_argument("--fleet", action="store_true", help="Audit all Tier 3 microservices and toolbox parity")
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
    report = run_toolbox_audit(target=target_path, is_fleet=use_fleet)

    if args.json:
        print(jsonDumps(report, indent=2))
        sysExit(0 if report["total_errors"] == 0 else 1)

    print("=" * 80)
    print("🧰 MICROSERVICE-TOOLBOX ENFORCEMENT & PROMOTION RADAR")
    print("=" * 80)
    print(
        f"Repositories Audited: {report['repos_audited']} | "
        f"Errors: {report['total_errors']} | Promotion Candidates: {report['total_advisories']}\n"
    )
    for err in report["errors"]:
        print(f"  ❌ [{err['rule']}] ({err['repo']}) {err['file']}:{err['line']} — {err['message']}")
    if report["advisories"]:
        print("📡 Rule-of-Three Promotion Candidates (Consider adding to microservice-toolbox):")
        for adv in report["advisories"]:
            print(f"  💡 [{adv['pattern']}] ({adv['service_count']} services -> {adv['suggested_target']})")
            print(f"     {adv['message']}")
            print(f"     Sources: {', '.join(adv['files'])}")
    if report["total_errors"] == 0:
        print("\n✅ Toolbox Gate: ALL CLEAR (0 bypass violations, polyglot parity intact).")
    print("=" * 80)
    sysExit(0 if report["total_errors"] == 0 else 1)


if __name__ == "__main__":
    main()
