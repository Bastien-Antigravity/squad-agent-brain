#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Unified Polyglot Fleet Compliance Orchestrator (`fleet-audit` / `./fleet.sh audit`).
Executes all 5 deterministic mechanical compliance gates in a single pass while strictly
separating hard ERRORs (exit 1) from evolutionary ADVISORIES (exit 0):
1. Code Compliance (`validate-compliance`): Headers, ports, hosts, schemas, manifests, toolbox bypass.
2. Dead-Code Audit (`audit-dead-code`): Go staticcheck U1000 + Rust cargo dead_code + Python ruff F401/F811/F841.
3. Debloat Audit (`debloat-audit`): Differential AST anti-defensive / concurrency-bloat checks.
4. Architecture Audit (`audit-architecture`): SoC ring DAG, Tier 0-4 DAG, Config/secret parity, 0-removed-tests.
5. Toolbox Governance (`audit-toolbox`): Bypass enforcement, polyglot SDK parity & Rule-of-Three promotion radar.

DATA FLOW:
1. Resolves target repository path (or full fleet inventory when --fleet or no target is given).
2. Runs all 5 audit engines in order and normalizes error/advisory totals per gate.
3. Emits pure JSON (--json) or a concise summary table and exits 1 iff aggregate total_errors > 0.

KEY PARAMETERS:
- path: Optional target repository or directory path.
- repo: Optional repository name resolved against workspace or obsidian-brain.
- is_fleet: Audit all non-excluded code repositories across the ecosystem.
- diff_only: Restrict Python unused-import/local checks strictly to git-modified files.
- full_debloat: Run debloat-audit without baseline differential filtering.
- include_unreachable: Include Go whole-program RTA deadcode advisory scan.
"""

from argparse import ArgumentParser as argArgumentParser
from json import dumps as jsonDumps, loads as jsonLoads
from pathlib import Path as pathPath
from sys import exit as sysExit, path as sysPath
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional

try:
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice
except ImportError:
    for _parent in pathPath(__file__).resolve().parents:
        _toolbox_py = _parent / "microservice-toolbox" / "python"
        if _toolbox_py.exists():
            sysPath.insert(0, str(_toolbox_py))
            break
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice

bootstrap_microservice(__file__, app_name="squad_agent_fleet_audit")

from lib.orchestration_lib import resolve_vault_and_workspace
from src.auditing.audit_architecture import run_architecture_audit
from src.auditing.audit_dead_code import load_fleet_code_repos, run_dead_code_audit
from src.auditing.audit_toolbox import run_toolbox_audit
from src.auditing.debloat_audit import get_default_baseline_path, run_debloat_audit
from src.auditing.validate_compliance import ComplianceAuditor

# -----------------------------------------------------------------------------------------------


def _run_compliance_gate(
    *,
    workspace_root: pathPath,
    repo_paths: typeList[pathPath],
) -> typeDict[str, typeAny]:
    """Runs ComplianceAuditor across the selected repositories."""
    auditor = ComplianceAuditor(workspace_root=workspace_root)
    violations: typeList[typeDict[str, typeAny]] = []
    for rp in repo_paths:
        violations.extend(auditor.audit_path(rp))
    return {
        "status": "pass" if len(violations) == 0 else "fail",
        "repos_audited": len(repo_paths),
        "total_errors": len(violations),
        "total_advisories": 0,
        "errors": violations,
        "advisories": [],
    }


# -----------------------------------------------------------------------------------------------


def _run_debloat_gate(
    *,
    target_path: pathPath,
    full_debloat: bool = False,
) -> typeDict[str, typeAny]:
    """Runs Debloat Sentinel audit with differential baseline filtering by default."""
    raw = run_debloat_audit(str(target_path))
    findings = raw.get("findings", [])

    if not full_debloat:
        base_p = get_default_baseline_path()
        if base_p.exists():
            try:
                baseline_data = jsonLoads(base_p.read_text(encoding="utf-8"))
                known_keys = set(baseline_data.get("keys", []))
                findings = [
                    f for f in findings
                    if f"{pathPath(f['file']).name}::{f['category']}::{f['title']}" not in known_keys
                ]
            except (OSError, ValueError):
                findings = raw.get("findings", [])

    errors = [f for f in findings if f.get("severity") in ("High", "Medium")]
    advisories = [f for f in findings if f.get("severity") == "Advisory"]
    return {
        "status": "pass" if len(errors) == 0 else "fail",
        "scanned_files": raw.get("scanned_files", 0),
        "total_errors": len(errors),
        "total_advisories": len(advisories),
        "errors": errors,
        "advisories": advisories,
    }


# -----------------------------------------------------------------------------------------------


def run_fleet_audit(
    *,
    target: typeOptional[pathPath] = None,
    is_fleet: bool = False,
    diff_only: bool = False,
    full_debloat: bool = False,
    include_unreachable: bool = False,
) -> typeDict[str, typeAny]:
    """Orchestrates all 5 mechanical audit gates and aggregates pass/fail counts."""
    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    if is_fleet:
        repo_paths = load_fleet_code_repos(vault_root=vault_root, workspace_root=workspace_root)
        debloat_target = workspace_root
    else:
        resolved = target.resolve() if target else pathPath.cwd().resolve()
        repo_paths = [resolved]
        debloat_target = resolved

    compliance_res = _run_compliance_gate(workspace_root=workspace_root, repo_paths=repo_paths)
    dead_code_res = run_dead_code_audit(
        target=target,
        is_fleet=is_fleet,
        include_unreachable=include_unreachable,
        diff_only=diff_only,
    )
    debloat_res = _run_debloat_gate(target_path=debloat_target, full_debloat=full_debloat)
    architecture_res = run_architecture_audit(target=target, is_fleet=is_fleet)
    toolbox_res = run_toolbox_audit(target=target, is_fleet=is_fleet)

    gates = {
        "compliance": compliance_res,
        "dead_code": dead_code_res,
        "debloat": debloat_res,
        "architecture": architecture_res,
        "toolbox": toolbox_res,
    }
    total_errors = sum(int(g.get("total_errors", 0)) for g in gates.values())
    total_advisories = sum(int(g.get("total_advisories", 0)) for g in gates.values())

    return {
        "status": "pass" if total_errors == 0 else "fail",
        "scope": "fleet" if is_fleet else str(debloat_target),
        "repos_audited": len(repo_paths),
        "total_errors": total_errors,
        "total_advisories": total_advisories,
        "gates": gates,
    }


# -----------------------------------------------------------------------------------------------


def _print_gate_errors(*, gate_name: str, gate_data: typeDict[str, typeAny]) -> None:
    """Prints detailed error diagnostics for any failing audit gate."""
    if gate_name == "dead_code":
        for rep in gate_data.get("reports", []):
            for err in rep.get("errors", []):
                print(f"    ❌ [{err['rule']}] ({rep['repo']}) {err['file']}:{err['line']} — {err['message']}")
        return

    for err in gate_data.get("errors", []):
        rule = err.get("rule") or err.get("category", "ERROR")
        fpath = err.get("file", "")
        line = err.get("line", 1)
        msg = err.get("message") or err.get("title", "")
        print(f"    ❌ [{rule}] {fpath}:{line} — {msg}")


# -----------------------------------------------------------------------------------------------


def main() -> None:
    parser = argArgumentParser(description="Unified Polyglot Fleet Compliance, Dead-Code & Architecture Auditor")
    parser.add_argument("path", nargs="?", default=None, help="Optional target repository or directory path")
    parser.add_argument("--repo", "-r", type=str, default=None, help="Target repository name")
    parser.add_argument("--fleet", action="store_true", help="Audit all non-excluded code repositories in the fleet")
    parser.add_argument("--diff", action="store_true", help="Restrict Python unused-import/local checks strictly to modified files")
    parser.add_argument("--full-debloat", action="store_true", help="Disable baseline differential filter in debloat-audit")
    parser.add_argument("--unreachable", action="store_true", help="Include Go whole-program RTA deadcode advisory scan")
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
    report = run_fleet_audit(
        target=target_path,
        is_fleet=use_fleet,
        diff_only=args.diff,
        full_debloat=args.full_debloat,
        include_unreachable=args.unreachable,
    )

    if args.json:
        print(jsonDumps(report, indent=2))
        sysExit(0 if report["total_errors"] == 0 else 1)

    print("=" * 80)
    print("🔬 UNIFIED FLEET COMPLIANCE & GOVERNANCE AUDIT")
    print("=" * 80)
    print(
        f"Scope: {report['scope']} | Repos: {report['repos_audited']} | "
        f"Total Errors: {report['total_errors']} | Advisories: {report['total_advisories']}\n"
    )

    gate_labels = (
        ("compliance", "1. Code Compliance (validate-compliance)"),
        ("dead_code", "2. Polyglot Dead Code (audit-dead-code)"),
        ("debloat", "3. Debloat Sentinel (debloat-audit)"),
        ("architecture", "4. Big-Picture Architecture (audit-architecture)"),
        ("toolbox", "5. Microservice-Toolbox Governance (audit-toolbox)"),
    )
    for key, label in gate_labels:
        gdata = report["gates"][key]
        icon = "✅" if gdata["total_errors"] == 0 else "❌"
        print(f"  {icon} {label:50s} Errors: {gdata['total_errors']:3d} | Advisories: {gdata['total_advisories']:3d}")
        if gdata["total_errors"] > 0:
            _print_gate_errors(gate_name=key, gate_data=gdata)

    toolbox_advisories = report["gates"]["toolbox"].get("advisories", [])
    if toolbox_advisories:
        print("\n📡 Microservice-Toolbox Promotion Radar (Rule of Three):")
        for adv in toolbox_advisories:
            print(f"  💡 [{adv['pattern']}] ({adv['service_count']} services) -> {adv['suggested_target']}")

    print()
    if report["total_errors"] == 0:
        print("✅ UNIFIED FLEET AUDIT: ALL CLEAR (0 blocking errors).")
    else:
        print(f"❌ UNIFIED FLEET AUDIT: FAILED ({report['total_errors']} blocking error(s) detected).")
    print("=" * 80)
    sysExit(0 if report["total_errors"] == 0 else 1)


if __name__ == "__main__":
    main()
