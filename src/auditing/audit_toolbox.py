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
from json import dumps as jsonDumps
from os import walk as osWalk
from pathlib import Path as pathPath
from re import compile as reCompile, search as reSearch
from sys import exit as sysExit, path as sysPath
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional, Tuple as typeTuple

try:
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice
except ImportError:
    for _parent in pathPath(__file__).resolve().parents:
        _toolbox_py = _parent / "microservice-toolbox" / "python"
        if _toolbox_py.exists():
            sysPath.insert(0, str(_toolbox_py))
            break
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice

bootstrap_microservice(__file__, app_name="squad_agent_audit_toolbox")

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

TIER3_MICROSERVICES = (
    "config-server",
    "notif-server",
    "log-server",
    "tele-remote",
    "watchdog-agent",
    "web-interface",
    "obsidian-brain/08-Squad-Agent",
    "obsidian-brain/09-RAG-Engine",
)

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
        r"DynamicTransportCredentials|peekTLSClientHello|isTLSClientHello",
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


def discover_toolbox_promotion_candidates(*, workspace_root: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Detects recurring infrastructure patterns implemented independently in >=2 Tier 3 services."""
    advisories: typeList[typeDict[str, typeAny]] = []
    compiled = {k: reCompile(v[0]) for k, v in PROMOTION_PATTERNS.items()}
    hits_by_pattern: typeDict[str, typeDict[str, typeList[str]]] = {k: {} for k in PROMOTION_PATTERNS}

    for svc_rel in TIER3_MICROSERVICES:
        svc_dir = workspace_root / svc_rel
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
                    if reSearch(rx, cleaned):
                        rel_str = str(fp.relative_to(workspace_root))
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
    """Executes toolbox bypass enforcement, polyglot SDK parity, and Rule-of-Three promotion radar."""
    _, workspace_root = resolve_vault_and_workspace(__file__)
    errors: typeList[typeDict[str, typeAny]] = []

    if is_fleet:
        scan_dirs = [workspace_root / rel for rel in TIER3_MICROSERVICES if (workspace_root / rel).is_dir()]
        errors.extend(audit_polyglot_toolbox_parity(workspace_root=workspace_root))
        advisories = discover_toolbox_promotion_candidates(workspace_root=workspace_root)
    else:
        resolved = target.resolve() if target else pathPath.cwd().resolve()
        scan_dirs = [resolved]
        if resolved.name == "microservice-toolbox":
            errors.extend(audit_polyglot_toolbox_parity(workspace_root=workspace_root))
        advisories = []

    for sdir in scan_dirs:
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
