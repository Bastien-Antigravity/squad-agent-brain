#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Cross-platform Preflight Check that runs before every squad startup.
Detects and auto-repairs common drift issues across the brain ecosystem.

DATA FLOW:
1. Resolves the workspace root from the script location.
2. Checks submodule initialization status in obsidian-brain.
3. Validates mode consistency between AI-Session-State and MODE-MANUAL.
4. Warns about non-portable paths in inventory.json.
5. Returns a status report (GREEN / YELLOW / RED).

KEY PARAMETERS:
- WORKSPACE_ROOT: Automatically detected from the script's location.
- VAULT_DIR: The obsidian-brain directory.
"""

from json import load as jsonLoad, loads as jsonLoads
from os import walk as osWalk
from os.path import isdir as osPathIsdir, join as osPathJoin
from pathlib import Path as pathPath
from re import (
    IGNORECASE as reIgnoreCase,
    MULTILINE as reMultiline,
    compile as reCompile,
    findall as reFindall,
    search as reSearch,
)
from subprocess import run as subprocessRun
from sys import exit as sysExit, prefix as sysPrefix
from typing import List as typeList, Tuple as typeTuple

from microservice_toolbox.utils.bootstrap import bootstrap_microservice as toolboxBootstrapMicroservice

toolboxBootstrapMicroservice(__file__, app_name="squad_agent_preflight")

from lib.orchestration_lib import resolve_vault_and_workspace, setup_terminal

setup_terminal()

VAULT_DIR, WORKSPACE_ROOT = resolve_vault_and_workspace(__file__)

# Submodule mapping: folder name inside vault -> sibling repo name (all 9 submodules)
SUBMODULE_MAP = {
    "01-Strategic-Nexus": "nexus-strategic-brain",
    "02-Business-BDD": "business-bdd-brain",
    "03-Tech-Stack": "tech-stack-brain",
    "04-Rapid-Prototyping": "rapid-prototyping-brain",
    "05-Fleet-Operation": "fleet-operation-brain",
    "07-Core-KMS": "core-kms-brain",
    "08-Squad-Agent": "squad-agent-brain",
    "09-RAG-Engine": "obsidian-rag-mcp",
    "10-Agent-Factory": "oop-agent-factory",
}

# -----------------------------------------------------------------------------------------------

def _check_submodules() -> typeTuple[str, typeList[str]]:
    """
    Checks if obsidian-brain submodules are initialized.
    Auto-repairs by running 'git submodule update --init' if needed.
    Returns: (status, list_of_messages)
    """
    messages = []
    
    if not VAULT_DIR.exists():
        return "RED", ["obsidian-brain directory not found at {0}".format(VAULT_DIR)]
    
    gitmodules_path = VAULT_DIR / ".gitmodules"
    if not gitmodules_path.exists():
        return "GREEN", ["No .gitmodules found — skipping submodule check."]
    
    empty_submodules = []
    for folder_name, repo_name in SUBMODULE_MAP.items():
        submodule_path = VAULT_DIR / folder_name
        if submodule_path.exists() and osPathIsdir(str(submodule_path)):
            # Check if directory is empty (no files beyond .git)
            contents = list(submodule_path.iterdir())
            if len(contents) == 0:
                empty_submodules.append(folder_name)
            elif len(contents) == 1 and contents[0].name == ".git":
                empty_submodules.append(folder_name)
        elif not submodule_path.exists():
            empty_submodules.append(folder_name)
    
    if not empty_submodules:
        messages.append("All {0} submodules are initialized.".format(len(SUBMODULE_MAP)))
        return "GREEN", messages
    
    # Auto-repair: run git submodule update --init --recursive
    messages.append("{0} empty submodule(s) detected: {1}".format(
        len(empty_submodules), ", ".join(empty_submodules)))
    messages.append("Auto-repairing: running 'git submodule update --init --recursive'...")
    
    try:
        result = subprocessRun(
            ["git", "-C", str(VAULT_DIR), "submodule", "update", "--init", "--recursive"],
            capture_output=True, text=True, timeout=120
        )
        if result.returncode == 0:
            messages.append("Submodules initialized successfully.")
            return "YELLOW", messages
        else:
            messages.append("Submodule init failed: {0}".format(result.stderr.strip()))
            messages.append("TIP: You may need to run 'git -C obsidian-brain submodule sync' first if repo URLs changed.")
            return "RED", messages
    except Exception as e:
        messages.append("Submodule init error: {0}".format(e))
        return "RED", messages

# -----------------------------------------------------------------------------------------------

def _check_mode_consistency() -> typeTuple[str, typeList[str]]:
    """
    Validates that AI-Session-State.md and MODE-MANUAL.md agree on the active mode.
    """
    messages = []
    
    session_state_path = VAULT_DIR / "00-AI-Orchestration" / "AI-Session-State.md"
    mode_manual_path = VAULT_DIR / "00-AI-Orchestration" / "Config" / "MODE-MANUAL.md"
    if not mode_manual_path.exists():
        mode_manual_path = VAULT_DIR / "00-AI-Orchestration" / "MODE-MANUAL.md"
    
    if not session_state_path.exists() or not mode_manual_path.exists():
        messages.append("Mode files not found — skipping consistency check.")
        return "YELLOW", messages
    
    # Read MODE-MANUAL active_mode
    manual_mode = None
    with open(mode_manual_path, "r", encoding="utf-8") as f:
        for line in f:
            match = reSearch(r"active_mode:\s*(\d+)", line)
            if match:
                manual_mode = match.group(1)
                break
    
    # Read AI-Session-State active-protocol
    session_mode = None
    with open(session_state_path, "r", encoding="utf-8") as f:
        for line in f:
            match = reSearch(r"active-protocol:\s*.*Mode[- ]?(\d+)", line)
            if match:
                session_mode = match.group(1)
                break
    
    if manual_mode is None:
        messages.append("Could not read active_mode from MODE-MANUAL.md")
        return "YELLOW", messages
    
    if session_mode is None:
        messages.append("Could not read active-protocol from AI-Session-State.md")
        return "YELLOW", messages
    
    if manual_mode == session_mode:
        messages.append("Mode consistent: Mode {0} in both files.".format(manual_mode))
        return "GREEN", messages
    else:
        messages.append("MODE MISMATCH: MODE-MANUAL says Mode {0}, Session-State says Mode {1}.".format(
            manual_mode, session_mode))
        messages.append("The AI-Session-State should be updated to match.")
        return "YELLOW", messages

# -----------------------------------------------------------------------------------------------

def _check_inventory_portability() -> typeTuple[str, typeList[str]]:
    """
    Checks that inventory.json uses portable (relative) paths.
    """
    messages = []
    
    # Updated path to match submodule structure
    inventory_path = VAULT_DIR / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
    if not inventory_path.exists():
        fallback = WORKSPACE_ROOT / "obsidian-brain" / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
        if fallback.exists():
            inventory_path = fallback
        else:
            messages.append("inventory.json not found — skipping portability check.")
            return "YELLOW", messages
    
    with open(inventory_path, "r", encoding="utf-8") as f:
        try:
            inventory = jsonLoad(f)
        except Exception:
            messages.append("inventory.json is malformed.")
            return "RED", messages
    
    absolute_paths = []
    for repo in inventory.get("repositories", []):
        path = repo.get("path", "")
        if pathPath(path).is_absolute():
            absolute_paths.append(repo.get("name", "unknown"))
    
    if absolute_paths:
        messages.append("{0} repo(s) use absolute paths (not portable): {1}".format(
            len(absolute_paths), ", ".join(absolute_paths[:5])))
        messages.append("TIP: Run 'python fleet-manager.py discover' to regenerate with relative paths.")
        return "YELLOW", messages
    
    # Verify that docker-deployment modes link to this SSoT when in core workspace
    is_isolated_or_domain = bool(inventory.get("isolated_sandbox") or inventory.get("domain_workspace"))
    if not is_isolated_or_domain and (WORKSPACE_ROOT / "docker-deployment").exists():
        mode_links = ["local", "docker", "production"]
        broken_mode_links = []
        for mode in mode_links:
            ml_path = WORKSPACE_ROOT / "docker-deployment" / "modes" / mode / "inventory.json"
            if not ml_path.exists():
                broken_mode_links.append(f"modes/{mode}/inventory.json")
        if broken_mode_links:
            messages.append(f"Missing SSoT symlinks in docker-deployment: {', '.join(broken_mode_links)}")
            return "YELLOW", messages

    messages.append("All {0} inventory paths are portable (relative) and mode symlinks verified.".format(
        len(inventory.get("repositories", []))))
    return "GREEN", messages

# -----------------------------------------------------------------------------------------------

def _check_essential_files() -> typeTuple[str, typeList[str]]:
    """
    Verifies that critical ecosystem files exist.
    """
    messages = []
    mode_manual_ok = (VAULT_DIR / "00-AI-Orchestration" / "Config" / "MODE-MANUAL.md").exists() or (VAULT_DIR / "00-AI-Orchestration" / "MODE-MANUAL.md").exists()
    inv_path = VAULT_DIR / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
    if not inv_path.exists():
        inv_path = WORKSPACE_ROOT / "obsidian-brain" / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
    
    essential = [
        ("AI-Init.md", (VAULT_DIR / "00-AI-Orchestration" / "AI-Init.md").exists()),
        ("AI-Session-State.md", (VAULT_DIR / "00-AI-Orchestration" / "AI-Session-State.md").exists()),
        ("MODE-MANUAL.md", mode_manual_ok),
        ("Ecosystem-Map-MOC.md", (VAULT_DIR / "Ecosystem-Map-MOC.md").exists()),
        ("inventory.json", inv_path.exists()),
    ]
    
    missing = [name for name, ok in essential if not ok]
    
    if missing:
        messages.append("Missing essential files: {0}".format(", ".join(missing)))
        messages.append("Attempted vault path: {0}".format(VAULT_DIR))
        return "RED", messages
    
    messages.append("All {0} essential files present.".format(len(essential)))
    return "GREEN", messages

# -----------------------------------------------------------------------------------------------

def _check_spec_parity() -> typeTuple[str, typeList[str]]:
    """
    Validates that BDD features specify repositories that actually exist in the workspace.
    """
    messages = []
    behavior_specs_dir = VAULT_DIR / "02-Business-BDD" / "02-Behavior-Specs"
    if not behavior_specs_dir.exists():
        messages.append("Behavior specs folder not found — skipping spec parity check.")
        return "YELLOW", messages
        
    missing_repos = set()
    total_checked = 0
    
    # Load core repositories from inventory.json to know what is expected in local workspace
    core_repos = set()
    inventory_path = VAULT_DIR / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
    try:
        with open(inventory_path, "r", encoding="utf-8") as f:
            inv_data = jsonLoad(f)
    except (OSError, ValueError):
        inv_data = {}
    for r in inv_data.get("repositories", []):
        if r.get("is_core"):
            core_repos.add(r.get("name"))

    for root, _, files in osWalk(str(behavior_specs_dir)):
        for file in files:
            if file.endswith(".md") and file != "TEMPLATE.md":
                filepath = osPathJoin(root, file)
                total_checked += 1
                try:
                    with open(filepath, "r", encoding="utf-8") as f:
                        content = f.read()
                    if content.startswith("---"):
                        parts = content.split("---", 2)
                        if len(parts) >= 3:
                            frontmatter = parts[1]
                            repo_name = None
                            for line in frontmatter.splitlines():
                                if line.strip().startswith("repo:"):
                                    repo_name = line.split(":", 1)[1].strip()
                                    # Strip quotes if present
                                    repo_name = repo_name.strip("'\"")
                                    break
                            
                            if repo_name:
                                # Domain/external repos (is_core: false) are not required in base local clone
                                if core_repos and repo_name not in core_repos:
                                    continue
                                repo_exists = (
                                    (WORKSPACE_ROOT / repo_name).exists()
                                    or (VAULT_DIR / "06-Microservices" / repo_name).exists()
                                    or (VAULT_DIR.parent / repo_name).exists()
                                )
                                if not repo_exists:
                                    missing_repos.add((file, repo_name))
                except OSError:
                    continue
                    
    if missing_repos:
        messages.append("Spec-Code drift: {0} specifications reference missing repositories:".format(len(missing_repos)))
        for spec_file, repo_name in sorted(list(missing_repos))[:5]:
            messages.append("  - '{0}' references missing repo '{1}'".format(spec_file, repo_name))
        if len(missing_repos) > 5:
            messages.append("  - ... and {0} more.".format(len(missing_repos) - 5))
        return "YELLOW", messages
        
    messages.append("All {0} feature specifications have matching workspace repositories.".format(total_checked))
    return "GREEN", messages

def _check_manifest_elements() -> typeTuple[str, typeList[str]]:
    """
    Loads process-manifest.json and verifies that all registered associated files exist.
    """
    messages = []
    manifest_path = VAULT_DIR / "00-AI-Orchestration" / "Config" / "process-manifest.json"
    if not manifest_path.exists():
        fallback = WORKSPACE_ROOT / "obsidian-brain" / "00-AI-Orchestration" / "Config" / "process-manifest.json"
        if fallback.exists():
            manifest_path = fallback
        else:
            messages.append("process-manifest.json not found.")
            return "RED", messages

    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = jsonLoad(f)
    except Exception as e:
        messages.append("Failed to load process-manifest.json: {0}".format(e))
        return "RED", messages

    missing_files = []
    total_checked = 0

    for category in ["processes", "agents", "concepts"]:
        elements = manifest.get(category, [])
        for element in elements:
            name = element.get("name")
            assoc_file = element.get("associated_file")
            if assoc_file:
                total_checked += 1
                full_path = VAULT_DIR / assoc_file
                if not full_path.exists():
                    fallback_path = WORKSPACE_ROOT / "obsidian-brain" / assoc_file
                    if not fallback_path.exists():
                        ancestor_found = any(
                            (anc / "obsidian-brain" / assoc_file).exists()
                            for anc in VAULT_DIR.resolve().parents
                        )
                        if not ancestor_found and not (assoc_file.startswith("09-RAG-Engine") and VAULT_DIR.name != "obsidian-brain"):
                            missing_files.append("{0} ({1}): missing {2}".format(name, category, assoc_file))

    if missing_files:
        messages.append("Ecosystem drift: {0} manifest elements have missing files:".format(len(missing_files)))
        for err in missing_files:
            messages.append("  - {0}".format(err))
        return "RED", messages

    messages.append("All {0} manifest-registered files are present and verified.".format(total_checked))
    return "GREEN", messages

def _check_ports_and_capabilities() -> typeTuple[str, typeList[str]]:
    """
    Checks that ports across native.yaml (SSoT), docker-compose.yaml, and service-registry.json
    are in 100% mechanical parity without drift.
    """
    try:
        from auditing.audit_ports import audit_ports
        return audit_ports(auto_sync=False, workspace_root=WORKSPACE_ROOT, vault_root=VAULT_DIR)
    except Exception as e:
        return "RED", ["Port audit execution failed: {0}".format(e)]

def _check_versioning_integrity() -> typeTuple[str, typeList[str]]:
    """
    Verifies that all fleet repositories maintain valid, non-empty VERSION.txt
    files adhering to semantic versioning without DNA drift.
    """
    messages = []
    try:
        from fleet.fleet_version import resolve_target_repos, inspect_repo_version
        targets = resolve_target_repos(VAULT_DIR, WORKSPACE_ROOT, None)
        drifts = []
        for name, p in targets:
            info = inspect_repo_version(p)
            st = info.get("status")
            if st != "OK":
                drifts.append(f"{name}: {st} (VERSION.txt='{info.get('version_txt')}', DNA='{info.get('dna_version')}')")
        
        if drifts:
            messages.append(f"Versioning drift: {len(drifts)} repositories have invalid or drifting versions:")
            for d in drifts:
                messages.append(f"  - {d}")
            return "YELLOW", messages
        
        messages.append(f"All {len(targets)} fleet repositories adhere to dynamic semver specifications.")
        return "GREEN", messages
    except Exception as e:
        return "RED", [f"Versioning integrity check failed: {e}"]

def _check_ecosystem_tooling_parity() -> typeTuple[str, typeList[str]]:
    """
    Gate 9: Scans workspace and submodules using ComplianceAuditor to ensure mandatory
    adoption of dedicated ecosystem tooling (BootstrapService, UniLog, dynamic ports,
    fail-fast resilience) and absolute zero anti-patterns (no bare prints, legacy sys.path climbing,
    or direct YAML parsing).
    """
    messages = []
    try:
        from auditing.validate_compliance import ComplianceAuditor
        auditor = ComplianceAuditor(workspace_root=WORKSPACE_ROOT)
        
        targets = [
            VAULT_DIR / "08-Squad-Agent" / "src",
            VAULT_DIR / "09-RAG-Engine" / "src",
            VAULT_DIR / "04-Rapid-Prototyping" / "src",
            VAULT_DIR / "05-Fleet-Operation" / "00-Repo-Control",
        ]
        
        all_violations = []
        for t in targets:
            if t.exists():
                all_violations.extend(auditor.audit_path(t))
                
        if all_violations:
            messages.append(f"Ecosystem tool compliance drift: {len(all_violations)} violation(s) detected:")
            for v in all_violations[:5]:
                f_name = pathPath(v['file']).name
                messages.append(f"  - [{v['rule']}] {f_name}:{v['line']} - {v['message']}")
            if len(all_violations) > 5:
                messages.append(f"  - ... and {len(all_violations) - 5} more.")
            return "RED", messages
            
        messages.append("All scanned codebase modules 100% compliant with dedicated ecosystem tooling standards.")
        return "GREEN", messages
    except Exception as e:
        return "RED", [f"Ecosystem tool compliance check failed: {e}"]

# -----------------------------------------------------------------------------------------------

def _check_ghcr_and_test_isolation() -> typeTuple[str, typeList[str]]:
    """
    Gate 10: Verifies GHCR Dockerfile & GitHub Actions workflow compliance across all
    containerized services and ensures unit tests outside sandbox-testing are self-contained.
    """
    messages = []
    try:
        from auditing.validate_compliance import ComplianceAuditor
        auditor = ComplianceAuditor(workspace_root=WORKSPACE_ROOT)

        service_dirs = [
            WORKSPACE_ROOT / "config-server",
            WORKSPACE_ROOT / "log-server",
            WORKSPACE_ROOT / "notif-server",
            WORKSPACE_ROOT / "tele-remote",
            WORKSPACE_ROOT / "watchdog-agent",
            WORKSPACE_ROOT / "web-interface",
            VAULT_DIR / "08-Squad-Agent",
            VAULT_DIR / "09-RAG-Engine",
        ]
        # Dynamically include any scaffolded microservices in 06-Microservices/* or inventory.json
        ms_dir = VAULT_DIR / "06-Microservices"
        if ms_dir.is_dir():
            for child in sorted(ms_dir.iterdir()):
                if child.is_dir() and not child.name.startswith(".") and child not in service_dirs:
                    service_dirs.append(child)
        inv_path = VAULT_DIR / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
        try:
            inv_data = jsonLoads(inv_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            inv_data = {}
        for repo in inv_data.get("repositories", []):
            rel_p = repo.get("path", "")
            if rel_p and rel_p != ".":
                cand = (VAULT_DIR / rel_p).resolve() if not (WORKSPACE_ROOT / rel_p).exists() else (WORKSPACE_ROOT / rel_p).resolve()
                if cand.is_dir() and (cand / "Dockerfile").exists() and cand not in service_dirs:
                    service_dirs.append(cand)

        violations = []
        checked_dockerfiles = 0
        for svc_dir in service_dirs:
            if not svc_dir.exists():
                continue
            df = svc_dir / "Dockerfile"
            if df.exists():
                checked_dockerfiles += 1
                violations.extend(auditor.audit_file(df))
            wf_dir = svc_dir / ".github" / "workflows"
            if wf_dir.exists():
                for wf in sorted(wf_dir.glob("*.yml")):
                    violations.extend(auditor.audit_file(wf))

        if violations:
            messages.append(f"GHCR / Workflow compliance drift ({len(violations)} issue(s)):")
            for v in violations[:5]:
                rel = pathPath(v["file"]).name
                messages.append(f"  - [{v['rule']}] {rel}:{v['line']} - {v['message']}")
            if len(violations) > 5:
                messages.append(f"  - ... and {len(violations) - 5} more.")
            return "YELLOW", messages

        messages.append(
            f"All {checked_dockerfiles} containerized services pass GHCR Dockerfile, go.work, and centralized workflow checks."
        )
        return "GREEN", messages
    except Exception as e:
        return "RED", [f"GHCR & workflow compliance check failed: {e}"]

# -----------------------------------------------------------------------------------------------

def _check_hardening_tests_docs_and_benchmarks() -> typeTuple[str, typeList[str]]:
    """
    Gate 11: Mechanically enforces Proposal 4 recurring-audit safeguards across the fleet:
      - Weakness #7: Every active code repository includes >= 1 adversarial/fault test.
      - Weakness #9: Doc-Status & TODO.md parity (no pending TODO item claimed as [COMPLETED]/[ACTIVE] in README/ARCHITECTURE).
      - Weakness #10: Hot-path & sandbox repositories contain reproducible Benchmark* / performance tests.
    """
    messages = []
    try:
        candidate_paths = [
            WORKSPACE_ROOT / "safe-socket",
            WORKSPACE_ROOT / "distributed-config",
            WORKSPACE_ROOT / "universal-logger",
            WORKSPACE_ROOT / "microservice-toolbox",
            WORKSPACE_ROOT / "flexible-logger",
            WORKSPACE_ROOT / "config-server",
            WORKSPACE_ROOT / "log-server",
            WORKSPACE_ROOT / "notif-server",
            WORKSPACE_ROOT / "tele-remote",
            WORKSPACE_ROOT / "watchdog-agent",
            WORKSPACE_ROOT / "web-interface",
            VAULT_DIR / "08-Squad-Agent",
            VAULT_DIR / "09-RAG-Engine",
            WORKSPACE_ROOT / "sandbox-testing",
        ]
        ms_dir = VAULT_DIR / "06-Microservices"
        if ms_dir.is_dir():
            for child in sorted(ms_dir.iterdir()):
                if child.is_dir() and not child.name.startswith(".") and child not in candidate_paths:
                    candidate_paths.append(child)
        inv_path = VAULT_DIR / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
        try:
            inv_data = jsonLoads(inv_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            inv_data = {}
        for repo in inv_data.get("repositories", []):
            if repo.get("exclude_from_compliance", False):
                continue
            rel_p = repo.get("path", "")
            if rel_p and rel_p != ".":
                cand = (VAULT_DIR / rel_p).resolve() if not (WORKSPACE_ROOT / rel_p).exists() else (WORKSPACE_ROOT / rel_p).resolve()
                if cand.is_dir() and cand not in candidate_paths and cand != VAULT_DIR:
                    candidate_paths.append(cand)

        strict_adv_re = reCompile(
            r"(?:func\s+Test|def\s+test_|fn\s+test_)[A-Za-z0-9_]*(?:Timeout|Overflow|Saturat|Corrupt|Malformed|Invalid|Rollback|Disconnect|Offline|Drop|Throttl|Stale|Reject|Fail|Race|Error|Recovery|Broken|Unreachable|Cancel|Tamper|Limit|Exhaust)",
            reIgnoreCase,
        )
        bench_re = reCompile(
            r"(?:func\s+Benchmark[A-Za-z0-9_]+|criterion_group!|#\[bench\]|TestLogServer_Performance)",
            reMultiline,
        )
        excluded_dirs = {".git", ".venv", "venv", "node_modules", "target", "bin", "obj", "dist", "build", "vendor"}

        missing_adversarial = []
        doc_conflicts = []
        total_adv_tests = 0
        total_benchmarks = 0
        checked_repos = 0
        has_hotpath_repo = False

        for repo_path in candidate_paths:
            if not repo_path.exists():
                continue
            checked_repos += 1
            if repo_path.name in ("flexible-logger", "sandbox-testing") or any((repo_path / "cmd").exists() for _ in (1,)):
                has_hotpath_repo = True

            adv_count = 0
            bench_count = 0
            has_cpp_test = False
            for dp, dirs, files in osWalk(repo_path):
                dirs[:] = [d for d in dirs if d not in excluded_dirs and not d.startswith(".")]
                for f in files:
                    if f.endswith(("_test.go", "_test.py", ".rs")) or f.startswith("test_"):
                        txt = (pathPath(dp) / f).read_text(encoding="utf-8", errors="ignore")
                        adv_count += len(strict_adv_re.findall(txt))
                        bench_count += len(bench_re.findall(txt))
                        if f.endswith(".cpp") and "assert(" in txt:
                            has_cpp_test = True

            if adv_count == 0 and has_cpp_test:
                adv_count = 1

            total_adv_tests += adv_count
            total_benchmarks += bench_count
            if adv_count == 0:
                missing_adversarial.append(repo_path.name)

            # Doc-Status & TODO.md parity check
            todo_file = repo_path / "TODO.md"
            try:
                todo_txt = todo_file.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                todo_txt = ""
            if todo_txt:
                pending_feats = set(reFindall(r"-\s*\[\s*\]\s*.*?\b(FEAT-\d{3})\b", todo_txt))
                if pending_feats:
                    for doc_name in ("README.md", "ARCHITECTURE.md"):
                        doc_file = repo_path / doc_name
                        try:
                            doc_txt = doc_file.read_text(encoding="utf-8", errors="ignore")
                        except OSError:
                            continue
                        for feat_id in sorted(pending_feats):
                            if reSearch(rf"\b{feat_id}\b.*?(?:\[COMPLETED\]|\[ACTIVE\])", doc_txt, reIgnoreCase):
                                doc_conflicts.append(f"{repo_path.name}/{doc_name} claims {feat_id} active while TODO.md is pending")

        if missing_adversarial:
            return "YELLOW", [f"Repositories missing adversarial/fault tests: {', '.join(missing_adversarial)}"]
        if doc_conflicts:
            return "YELLOW", [f"Doc/TODO parity conflicts: {'; '.join(doc_conflicts[:3])}"]
        if has_hotpath_repo and total_benchmarks == 0:
            return "YELLOW", ["No reproducible Benchmark* or performance tests detected across hot-path repositories."]

        messages.append(
            f"All {checked_repos} code repos pass adversarial test coverage ({total_adv_tests} fault tests, {total_benchmarks} benchmarks, 0 TODO/doc conflicts)."
        )
        return "GREEN", messages
    except Exception as e:
        return "RED", [f"Hardening tests, docs & benchmarks check failed: {e}"]

def _check_python_venvs() -> typeTuple[str, typeList[str]]:
    """Verifies expected local .venv interpreters exist for executable Python repos and active prefix matches."""
    from microservice_toolbox.utils.bootstrap import resolve_venv_python

    messages: typeList[str] = []
    missing: typeList[str] = []

    expected_repos = (
        ("08-Squad-Agent", VAULT_DIR / "08-Squad-Agent"),
        ("09-RAG-Engine", VAULT_DIR / "09-RAG-Engine"),
    )
    for label, repo_dir in expected_repos:
        if not repo_dir.is_dir():
            continue
        venv_py = resolve_venv_python(repo_dir / ".venv")
        if venv_py is None:
            missing.append(f"{label} (run 'make -C {repo_dir} setup')")

    squad_venv = (VAULT_DIR / "08-Squad-Agent" / ".venv").resolve()
    active_prefix = pathPath(sysPrefix).resolve()
    if (VAULT_DIR / "08-Squad-Agent").is_dir() and active_prefix != squad_venv:
        messages.append(
            f"Active preflight interpreter prefix ({active_prefix}) is not inside {squad_venv}."
        )
        return "RED", messages

    if missing:
        messages.append(f"Missing local Python virtual environment(s): {', '.join(missing)}")
        return "RED", messages

    messages.append("All expected local Python virtual environments verified and active interpreter aligned.")
    return "GREEN", messages

# -----------------------------------------------------------------------------------------------

# ### MAIN ###

def run_preflight(quiet: bool = False) -> bool:
    """
    Runs all preflight checks and prints a status report.
    Returns True if all checks passed (GREEN), False otherwise.
    """
    checks = [
        ("Essential Files", _check_essential_files),
        ("Submodule Status", _check_submodules),
        ("Python Virtual Environments", _check_python_venvs),
        ("Mode Consistency", _check_mode_consistency),
        ("Inventory Portability", _check_inventory_portability),
        ("Spec-Code Parity", _check_spec_parity),
        ("Process Manifest Check", _check_manifest_elements),
        ("4-Layer Port Drift Check", _check_ports_and_capabilities),
        ("Dynamic Versioning Integrity", _check_versioning_integrity),
        ("Ecosystem Tooling & Anti-Pattern Parity", _check_ecosystem_tooling_parity),
        ("GHCR Container & Workflow Governance", _check_ghcr_and_test_isolation),
        ("Adversarial Tests, Doc Parity & Benchmarks", _check_hardening_tests_docs_and_benchmarks),
    ]
    
    overall = "GREEN"
    results = []
    
    for check_name, check_fn in checks:
        status, messages = check_fn()
        results.append((check_name, status, messages))
        if status == "RED":
            overall = "RED"
        elif status == "YELLOW" and overall != "RED":
            overall = "YELLOW"
    
    # Print report
    if not quiet:
        status_icons = {"GREEN": "✅", "YELLOW": "⚠️", "RED": "❌"}
        
        print("\n" + "=" * 60)
        print("🛫 PREFLIGHT CHECK REPORT")
        print("=" * 60)
        
        for check_name, status, messages in results:
            icon = status_icons.get(status, "?")
            print("\n{0} {1}: {2}".format(icon, check_name, status))
            for msg in messages:
                print("    {0}".format(msg))
        
        print("\n" + "=" * 60)
        icon = status_icons.get(overall, "?")
        if overall == "GREEN":
            print("{0} PREFLIGHT: ALL CLEAR. Ready to launch.".format(icon))
        elif overall == "YELLOW":
            print("{0} PREFLIGHT: WARNINGS DETECTED. Review above.".format(icon))
        else:
            print("{0} PREFLIGHT: CRITICAL ISSUES. Fix before proceeding.".format(icon))
        print("=" * 60 + "\n")
    
    if overall == "RED":
        try:
            from microservice_toolbox.notification import NotificationClient
            import src.bootstrap as bootstrap
            client = NotificationClient.from_config(bootstrap.config, bootstrap.logger)
            client.send_alert_sync("CRITICAL", f"🚨 Preflight Check FAILED in Bastien-Antigravity fleet: checks evaluated with fatal RED status.")
        except Exception:  # safe:ignore — best-effort offline alert dispatch
            pass

    return overall == "GREEN"

# -----------------------------------------------------------------------------------------------

def main():
    ok = run_preflight(quiet=False)
    if not ok:
        sysExit(1)


if __name__ == "__main__":
    main()
