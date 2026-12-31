#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Unified Polyglot Fleet Compliance Orchestrator (`fleet-audit` / `./fleet.sh audit`).
Executes all 6 default deterministic mechanical compliance gates (plus optional Gate 7 `--with-tests`)
in a single pass while strictly separating hard ERRORs (exit 1) from evolutionary ADVISORIES (exit 0):
1. Code Compliance (`validate-compliance`): Headers, strict Python imports & lean rules, ports, hosts, schemas, manifests, toolbox bypass.
2. Dead-Code Audit (`audit-dead-code`): Go staticcheck U1000 + Rust cargo dead_code + Python ruff F401/F811/F841.
3. Debloat Audit (`debloat-audit`): Differential AST anti-defensive / concurrency-bloat checks.
4. Architecture Audit (`audit-architecture`): SoC ring DAG, Tier 0-4 DAG, Config/secret parity, 0-removed-tests.
5. Toolbox Governance (`audit-toolbox`): Bypass enforcement, polyglot SDK parity & Rule-of-Three promotion radar.
6. Secret & Credential Hygiene (`audit-secret-leakage`): Source, staged file, and YAML ENC(...) leak verification.
7. Unit Tests (`--with-tests` / `ci-preflight`, optional): CI-aligned polyglot unit-test execution.

DATA FLOW:
1. Resolves target repository path (or full fleet inventory when --fleet or no target is given).
2. Runs all 6 default audit engines (and optional unit_tests gate) in order and normalizes error/advisory totals per gate.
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
from sys import exit as sysExit
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional

from microservice_toolbox.utils.bootstrap import bootstrap_microservice as toolboxBootstrapMicroservice

toolboxBootstrapMicroservice(__file__, app_name="squad_agent_fleet_audit")

from lib.orchestration_lib import resolve_vault_and_workspace
from src.auditing.audit_architecture import run_architecture_audit
from src.auditing.audit_dead_code import load_fleet_code_repos, run_dead_code_audit
from src.auditing.audit_secret_leakage import SecretLeakAuditor
from src.auditing.audit_toolbox import run_toolbox_audit
from src.auditing.debloat_audit import (
    get_default_baseline_path,
    make_debloat_finding_key,
    run_debloat_audit,
)
from src.auditing.validate_compliance import ComplianceAuditor
from src.fleet.ci_preflight import run_repo_ci_preflight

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
        violations.extend(auditor.audit_path(rp, strict_imports=True, strict_lean=True))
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
    repo_paths: typeList[pathPath],
    workspace_root: pathPath,
    full_debloat: bool = False,
) -> typeDict[str, typeAny]:
    """Runs Debloat Sentinel audit across target repositories with workspace-relative baseline filtering."""
    findings: typeList[typeDict[str, typeAny]] = []
    scanned_files: typeDict[str, int] = {}
    for rp in repo_paths:
        raw = run_debloat_audit(str(rp))
        sf = raw.get("scanned_files", {})
        if isinstance(sf, dict):
            for lang, cnt in sf.items():
                scanned_files[lang] = scanned_files.get(lang, 0) + int(cnt)
        elif isinstance(sf, int):
            scanned_files["total"] = scanned_files.get("total", 0) + sf
        findings.extend(raw.get("findings", []))

    if not full_debloat:
        base_p = get_default_baseline_path()
        try:
            raw_baseline = base_p.read_text(encoding="utf-8")
            baseline_data = jsonLoads(raw_baseline)
            known_keys = set(baseline_data.get("keys", []))
            for bf in baseline_data.get("findings", []):
                if isinstance(bf, dict) and bf.get("file"):
                    known_keys.add(
                        make_debloat_finding_key(
                            file_path=bf["file"],
                            category=bf.get("category", ""),
                            title=bf.get("title", ""),
                            workspace_root=workspace_root,
                        )
                    )
            findings = [
                f for f in findings
                if make_debloat_finding_key(
                    file_path=f["file"],
                    category=f["category"],
                    title=f["title"],
                    workspace_root=workspace_root,
                ) not in known_keys
            ]
        except (OSError, ValueError):
            findings = list(findings)

    errors = [f for f in findings if f.get("severity") in ("High", "Medium")]
    advisories = [f for f in findings if f.get("severity") == "Advisory"]
    return {
        "status": "pass" if len(errors) == 0 else "fail",
        "scanned_files": scanned_files,
        "total_errors": len(errors),
        "total_advisories": len(advisories),
        "errors": errors,
        "advisories": advisories,
    }


# -----------------------------------------------------------------------------------------------


def _run_secret_leak_gate(
    *,
    workspace_root: pathPath,
    repo_paths: typeList[pathPath],
    is_fleet: bool,
) -> typeDict[str, typeAny]:
    """Runs SecretLeakAuditor across target repositories and fleet YAML/JSON configs."""
    auditor = SecretLeakAuditor(workspace_root=workspace_root)
    known_secrets = auditor.extract_known_secrets()
    violations: typeList[typeDict[str, typeAny]] = []
    for rp in repo_paths:
        violations.extend(
            auditor.audit_source_secrets(
                repo_path=rp,
                staged_only=False,
                known_secrets=known_secrets,
            )
        )
    repo_names = {rp.name for rp in repo_paths}
    if is_fleet or "docker-deployment" in repo_names or "config-server" in repo_names:
        violations.extend(auditor.audit_config_files())
    return {
        "status": "pass" if len(violations) == 0 else "fail",
        "repos_audited": len(repo_paths),
        "total_errors": len(violations),
        "total_advisories": 0,
        "errors": violations,
        "advisories": [],
    }


# -----------------------------------------------------------------------------------------------


def _run_unit_tests_gate(
    *,
    workspace_root: pathPath,
    repo_paths: typeList[pathPath],
) -> typeDict[str, typeAny]:
    """Runs CI-aligned polyglot unit tests across target repositories via ci_preflight."""
    errors: typeList[typeDict[str, typeAny]] = []
    advisories: typeList[typeDict[str, typeAny]] = []
    suites_run = 0
    for rp in repo_paths:
        res = run_repo_ci_preflight(
            repo_path=rp,
            repo_name=rp.name,
            workspace_root=workspace_root,
        )
        suites_run += int(res.get("suites_run", 0))
        errors.extend(res.get("errors", []))
        advisories.extend(res.get("advisories", []))
    return {
        "status": "pass" if len(errors) == 0 else "fail",
        "repos_audited": len(repo_paths),
        "suites_run": suites_run,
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
    with_tests: bool = False,
) -> typeDict[str, typeAny]:
    """Orchestrates all 6 default mechanical audit gates (plus optional unit_tests) and aggregates pass/fail counts."""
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
    debloat_res = _run_debloat_gate(
        repo_paths=repo_paths,
        workspace_root=workspace_root,
        full_debloat=full_debloat,
    )
    architecture_res = run_architecture_audit(target=target, is_fleet=is_fleet)
    toolbox_res = run_toolbox_audit(target=target, is_fleet=is_fleet)
    secret_res = _run_secret_leak_gate(
        workspace_root=workspace_root,
        repo_paths=repo_paths,
        is_fleet=is_fleet,
    )

    gates = {
        "compliance": compliance_res,
        "dead_code": dead_code_res,
        "debloat": debloat_res,
        "architecture": architecture_res,
        "toolbox": toolbox_res,
        "secret_leakage": secret_res,
    }
    if with_tests:
        gates["unit_tests"] = _run_unit_tests_gate(
            workspace_root=workspace_root,
            repo_paths=repo_paths,
        )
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
    parser.add_argument("--with-tests", action="store_true", help="Execute CI-aligned polyglot unit tests (Go -race, pytest exit-5 guard, Cargo --locked, CTest)")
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
        with_tests=args.with_tests,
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

    gate_labels = [
        ("compliance", "1. Code Compliance (validate-compliance)"),
        ("dead_code", "2. Polyglot Dead Code (audit-dead-code)"),
        ("debloat", "3. Debloat Sentinel (debloat-audit)"),
        ("architecture", "4. Big-Picture Architecture (audit-architecture)"),
        ("toolbox", "5. Microservice-Toolbox Governance (audit-toolbox)"),
        ("secret_leakage", "6. Secret & Credential Hygiene (audit-secret-leakage)"),
    ]
    if "unit_tests" in report["gates"]:
        gate_labels.append(("unit_tests", "7. CI-Aligned Polyglot Unit Tests (ci-preflight)"))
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
