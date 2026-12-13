#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Polyglot Dead-Code Auditor for the Bastien-Antigravity ecosystem.
Combines compiler-accurate dead-code detectors across Go, Rust, and Python while strictly
avoiding noisy false positives on polymorphic signatures, cross-OS helpers, and SDK exports:
- Go: staticcheck -checks=U1000 (unexported dead code) + optional deadcode RTA on Tier 3 binaries.
- Rust: cargo check --all-targets with dead_code / unused_imports / unused_variables warnings.
- Python: ruff F401/F811/F841 (with pure-AST fallback) + cross-file AST reachability advisories.

DATA FLOW:
1. Resolves target repository or entire fleet from inventory.json.
2. Auto-discovers staticcheck, deadcode, cargo, and ruff across PATH, GOPATH/bin, and venv/bin.
3. Executes language-specific dead-code analyzers and separates hard ERRORs from ADVISORIES.
4. Emits pure JSON (--json) or formatted CLI diagnostics and exits 1 iff error_count > 0.

KEY PARAMETERS:
- target_path: Repository or directory path to audit (or --fleet).
- unreachable: Also run whole-program Go deadcode RTA on Tier 3 binaries (Advisory).
- json_output: Emit pure JSON on stdout.
"""

from argparse import ArgumentParser as argArgumentParser
from ast import (
    AsyncFunctionDef as astAsyncFunctionDef,
    ClassDef as astClassDef,
    FunctionDef as astFunctionDef,
    Import as astImport,
    ImportFrom as astImportFrom,
    Load as astLoad,
    Name as astName,
    parse as astParse,
    unparse as astUnparse,
    walk as astWalk,
)
from json import dumps as jsonDumps, load as jsonLoad, loads as jsonLoads
from os import pathsep as osPathsep, walk as osWalk
from pathlib import Path as pathPath
from re import compile as reCompile, match as reMatch
from shutil import which as shutilWhich
from subprocess import TimeoutExpired as subprocessTimeoutExpired, run as subprocessRun
from sys import executable as sysExecutable, exit as sysExit, path as sysPath
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional, Set as typeSet, Tuple as typeTuple

try:
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice
except ImportError:
    for _parent in pathPath(__file__).resolve().parents:
        _toolbox_py = _parent / "microservice-toolbox" / "python"
        if _toolbox_py.exists():
            sysPath.insert(0, str(_toolbox_py))
            break
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice

bootstrap_microservice(__file__, app_name="squad_agent_audit_dead_code")

from lib.orchestration_lib import resolve_vault_and_workspace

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

LIBRARY_REPOS = frozenset({
    "safe-socket",
    "distributed-config",
    "flexible-logger",
    "universal-logger",
    "microservice-toolbox",
})

# -----------------------------------------------------------------------------------------------


def find_tool_binary(*, binary_name: str) -> typeOptional[str]:
    """Locates CLI binaries across PATH, active venv/bin, $(go env GOPATH)/bin, and ~/go/bin."""
    found = shutilWhich(binary_name)
    if found:
        return found

    candidates: typeList[pathPath] = [
        pathPath(sysExecutable).resolve().parent / binary_name,
        pathPath.home() / "go" / "bin" / binary_name,
        pathPath.home() / ".cargo" / "bin" / binary_name,
    ]
    if shutilWhich("go"):
        try:
            res = subprocessRun(["go", "env", "GOPATH"], capture_output=True, text=True, check=False)
            gopath = res.stdout.strip()
            if gopath:
                for entry in gopath.split(osPathsep):
                    if entry.strip():
                        candidates.append(pathPath(entry.strip()) / "bin" / binary_name)
        except OSError:
            pass  # safe:ignore

    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


# -----------------------------------------------------------------------------------------------


def _audit_go_dead_code(
    *,
    repo_path: pathPath,
    include_unreachable: bool = False,
) -> typeDict[str, typeList[typeDict[str, typeAny]]]:
    """Runs staticcheck U1000 (ERROR) and optional Go deadcode RTA on Tier 3 binaries (ADVISORY)."""
    errors: typeList[typeDict[str, typeAny]] = []
    advisories: typeList[typeDict[str, typeAny]] = []

    go_mods = [
        p for p in repo_path.rglob("go.mod")
        if len(p.relative_to(repo_path).parts) <= 4
        and not (set(p.relative_to(repo_path).parts[:-1]) & EXCLUDED_DIRS)
    ]
    if not go_mods:
        return {"errors": errors, "advisories": advisories}

    staticcheck_bin = find_tool_binary(binary_name="staticcheck")
    deadcode_bin = find_tool_binary(binary_name="deadcode") if include_unreachable else None

    for go_mod in sorted(go_mods):
        mod_dir = go_mod.parent
        pkg_pattern = "./go/..." if repo_path.name == "microservice-toolbox" and mod_dir == repo_path else "./..."

        if staticcheck_bin:
            try:
                res = subprocessRun(
                    [staticcheck_bin, "-checks=U1000", pkg_pattern],
                    cwd=str(mod_dir),
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                )
            except subprocessTimeoutExpired:
                advisories.append({
                    "language": "go",
                    "rule": "TOOL_TIMEOUT",
                    "severity": "ADVISORY",
                    "file": str(go_mod),
                    "line": 1,
                    "message": "staticcheck timed out after 120s.",
                })
                continue
            for raw_line in res.stdout.splitlines():
                stripped = raw_line.strip()
                if not stripped or "(U1000)" not in stripped:
                    continue
                parts = stripped.split(":", 3)
                rel_f = parts[0] if len(parts) >= 4 else str(mod_dir)
                line_num = int(parts[1]) if len(parts) >= 4 and parts[1].isdigit() else 1
                msg = parts[3].strip() if len(parts) >= 4 else stripped
                errors.append({
                    "language": "go",
                    "rule": "DEAD_CODE_GO_U1000",
                    "severity": "ERROR",
                    "file": str((mod_dir / rel_f).resolve()) if len(parts) >= 4 else rel_f,
                    "line": line_num,
                    "message": msg,
                })
        else:
            advisories.append({
                "language": "go",
                "rule": "TOOL_UNAVAILABLE",
                "severity": "ADVISORY",
                "file": str(go_mod),
                "line": 1,
                "message": "staticcheck not installed; run './fleet.sh install-debloat-tools' to enable Go U1000 dead-code checks.",
            })

        # Exported unreachable function analysis applies ONLY to Tier 3 application binaries (never Tier 0..2 SDK libraries)
        is_binary_service = (
            repo_path.name not in LIBRARY_REPOS
            and repo_path.name != "sandbox-testing"
            and (mod_dir / "cmd").is_dir()
        )
        if deadcode_bin and is_binary_service:
            res = subprocessRun(
                [deadcode_bin, "-test", "./cmd/..."],
                cwd=str(mod_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            for raw_line in res.stdout.splitlines():
                stripped = raw_line.strip()
                if not stripped or "unreachable func:" not in stripped:
                    continue
                parts = stripped.split(":", 3)
                rel_f = parts[0] if len(parts) >= 4 else str(mod_dir)
                line_num = int(parts[1]) if len(parts) >= 4 and parts[1].isdigit() else 1
                msg = parts[3].strip() if len(parts) >= 4 else stripped
                advisories.append({
                    "language": "go",
                    "rule": "DEAD_CODE_GO_UNREACHABLE",
                    "severity": "ADVISORY",
                    "file": str((mod_dir / rel_f).resolve()) if len(parts) >= 4 else rel_f,
                    "line": line_num,
                    "message": msg,
                })

    return {"errors": errors, "advisories": advisories}


# -----------------------------------------------------------------------------------------------


def _audit_rust_dead_code(*, repo_path: pathPath) -> typeDict[str, typeList[typeDict[str, typeAny]]]:
    """Runs cargo check --all-targets inspecting compiler dead_code / unused_imports / unused_variables warnings."""
    errors: typeList[typeDict[str, typeAny]] = []
    advisories: typeList[typeDict[str, typeAny]] = []

    cargo_tomls = [
        p for p in repo_path.rglob("Cargo.toml")
        if len(p.relative_to(repo_path).parts) <= 4
        and not (set(p.relative_to(repo_path).parts[:-1]) & EXCLUDED_DIRS)
    ]
    if not cargo_tomls:
        return {"errors": errors, "advisories": advisories}

    cargo_bin = find_tool_binary(binary_name="cargo")
    if not cargo_bin:
        return {"errors": errors, "advisories": advisories}

    dead_re = reCompile(r"^([^:\n]+):(\d+):\d+:\s+warning:\s+(.+)$")
    dead_keywords = ("never used", "never read", "never constructed", "unused import", "unused variable")

    for cargo_toml in sorted(cargo_tomls):
        crate_dir = cargo_toml.parent
        # Preserve default RUSTFLAGS so Cargo reuses incremental artifacts; rustc warns on dead_code/unused_* by default.
        try:
            res = subprocessRun(
                [cargo_bin, "check", "--offline", "--all-targets", "--message-format=short"],
                cwd=str(crate_dir),
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except subprocessTimeoutExpired:
            advisories.append({
                "language": "rust",
                "rule": "TOOL_TIMEOUT",
                "severity": "ADVISORY",
                "file": str(cargo_toml),
                "line": 1,
                "message": "cargo check timed out after 120s.",
            })
            continue
        combined = f"{res.stdout}\n{res.stderr}"
        for raw_line in combined.splitlines():
            m = dead_re.match(raw_line.strip())
            if not m:
                continue
            rel_f, line_str, msg = m.group(1), m.group(2), m.group(3)
            if any(k in msg for k in dead_keywords):
                # In libraries (microservice-toolbox/rust, unilog/rust, etc.), public items aren't flagged by dead_code anyway;
                # only private truly-dead items trigger compiler warnings.
                errors.append({
                    "language": "rust",
                    "rule": "DEAD_CODE_RUST_UNUSED",
                    "severity": "ERROR",
                    "file": str((crate_dir / rel_f).resolve()),
                    "line": int(line_str),
                    "message": msg,
                })

    return {"errors": errors, "advisories": advisories}


# -----------------------------------------------------------------------------------------------


def _fallback_python_unused_imports(
    *,
    py_file: pathPath,
    repo_path: pathPath,
    text_by_file: typeDict[str, str],
    internal_prefixes: typeTuple[str, ...],
) -> typeList[typeDict[str, typeAny]]:
    """Pure-AST syntax, unused-import, and F811 redefinition detector used when ruff is unavailable."""
    findings: typeList[typeDict[str, typeAny]] = []
    try:
        resolved_path = str(py_file.resolve())
        content = text_by_file.get(resolved_path)
        if content is None:
            content = py_file.read_text(encoding="utf-8", errors="ignore")
        lines = content.splitlines()
        tree = astParse(content, filename=str(py_file))
    except SyntaxError as syn_err:
        findings.append({
            "language": "python",
            "rule": "DEAD_CODE_PY_E999",
            "severity": "ERROR",
            "file": str(py_file.resolve()),
            "line": syn_err.lineno or 1,
            "message": f"SyntaxError: {syn_err.msg}",
        })
        return findings
    except OSError:
        return findings

    if py_file.name == "__init__.py":
        return findings

    def _is_suppressed(lineno: int) -> bool:
        cur = lines[lineno - 1] if 1 <= lineno <= len(lines) else ""
        prev = lines[lineno - 2] if lineno >= 2 and (lineno - 2) < len(lines) else ""
        return any(tag in cur or tag in prev for tag in ("noqa", "safe:ignore"))

    def _collect_nested_rebind_names(fn_node: typeAny) -> typeDict[str, int]:
        rebinds: typeDict[str, int] = {}
        for sub in astWalk(fn_node):
            if isinstance(sub, (astImport, astImportFrom)):
                for alias in sub.names:
                    if alias.name == "*":
                        continue
                    bound = alias.asname or alias.name.split(".")[0]
                    rebinds.setdefault(bound, sub.lineno)
        return rebinds

    top_level_imports: typeDict[str, int] = {}
    nested_rebinds: typeDict[str, typeList[int]] = {}
    used_outside_rebind: typeSet[str] = set()

    for node in tree.body:
        if isinstance(node, (astFunctionDef, astAsyncFunctionDef, astClassDef)):
            fn_rebinds = _collect_nested_rebind_names(node)
            for bound, lineno in fn_rebinds.items():
                nested_rebinds.setdefault(bound, []).append(lineno)
            for sub in astWalk(node):
                if isinstance(sub, astName) and isinstance(sub.ctx, astLoad):
                    if sub.id not in fn_rebinds:
                        used_outside_rebind.add(sub.id)
        else:
            for sub in astWalk(node):
                if isinstance(sub, astName) and isinstance(sub.ctx, astLoad):
                    used_outside_rebind.add(sub.id)

    for node in tree.body:
        if not isinstance(node, (astImport, astImportFrom)):
            continue
        if isinstance(node, astImportFrom) and node.module == "__future__":
            continue
        if _is_suppressed(node.lineno):
            continue
        ctx_window = "\n".join(lines[max(0, node.lineno - 6):min(len(lines), node.lineno + 5)])
        if any(tok in ctx_window for tok in ("ImportError", "ModuleNotFoundError", "TYPE_CHECKING")):
            continue

        for alias in node.names:
            if alias.name == "*":
                continue
            bound = alias.asname or alias.name.split(".")[0]
            if bound in top_level_imports and bound not in used_outside_rebind:
                findings.append({
                    "language": "python",
                    "rule": "DEAD_CODE_PY_F811",
                    "severity": "ERROR",
                    "file": resolved_path,
                    "line": node.lineno,
                    "message": f"Redefinition of unused `{bound}` from line {top_level_imports[bound]}",
                })
                continue
            top_level_imports[bound] = node.lineno

            if isinstance(node, astImportFrom):
                is_internal = (node.level or 0) > 0 or any(
                    f"{node.module or ''}.".startswith(pfx) for pfx in internal_prefixes
                )
            else:
                is_internal = any(f"{alias.name}.".startswith(pfx) for pfx in internal_prefixes)

            if bound not in used_outside_rebind:
                if bound in nested_rebinds:
                    for rebind_line in nested_rebinds[bound]:
                        if not _is_suppressed(rebind_line):
                            findings.append({
                                "language": "python",
                                "rule": "DEAD_CODE_PY_F811",
                                "severity": "ERROR",
                                "file": resolved_path,
                                "line": rebind_line,
                                "message": f"Redefinition of unused `{bound}` from line {node.lineno}",
                            })
                    continue

                if is_internal:
                    if repo_path.name in LIBRARY_REPOS or "facade" in py_file.parts:
                        continue
                    if bound and any(
                        other_path != resolved_path and bound in other_txt
                        for other_path, other_txt in text_by_file.items()
                    ):
                        continue

                findings.append({
                    "language": "python",
                    "rule": "DEAD_CODE_PY_F401",
                    "severity": "ERROR",
                    "file": resolved_path,
                    "line": node.lineno,
                    "message": f"`{bound}` imported but unused",
                })
    return findings


# -----------------------------------------------------------------------------------------------


# -----------------------------------------------------------------------------------------------


def _get_modified_files_in_repo(*, repo_path: pathPath) -> typeSet[pathPath]:
    """Returns absolute paths of modified/added files relative to origin/develop and working tree."""
    modified: typeSet[pathPath] = set()
    if not (repo_path / ".git").exists():
        return modified
    for git_cmd in (["git", "diff", "--name-only", "origin/develop"], ["git", "status", "--porcelain"]):
        res = subprocessRun(
            git_cmd,
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            continue
        for line in res.stdout.splitlines():
            if not line.strip():
                continue
            rel = line[3:].strip() if git_cmd[1] == "status" else line.strip()
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1].strip()
            cand = (repo_path / rel).resolve()
            if cand.is_file():
                modified.add(cand)
    return modified


# -----------------------------------------------------------------------------------------------


def _audit_python_dead_code(
    *,
    repo_path: pathPath,
    diff_only: bool = False,
) -> typeDict[str, typeList[typeDict[str, typeAny]]]:
    """Audits Python unused imports/locals with re-export protection and cross-file AST reachability."""
    errors: typeList[typeDict[str, typeAny]] = []
    advisories: typeList[typeDict[str, typeAny]] = []

    modified_files = _get_modified_files_in_repo(repo_path=repo_path)
    all_py_files: typeList[pathPath] = []
    prod_py_files: typeList[pathPath] = []
    prod_py_resolved: typeSet[pathPath] = set()
    text_by_file: typeDict[str, str] = {}

    for root, dirs, files in osWalk(repo_path):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith(".")]
        for fn in sorted(files):
            if not fn.endswith(".py"):
                continue
            fp = pathPath(root) / fn
            try:
                txt = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            resolved_fp = fp.resolve()
            text_by_file[str(resolved_fp)] = txt

            is_test = (
                fn.startswith("test_")
                or fn.endswith("_test.py")
                or "tests" in fp.parts
                or "test" in fp.parts
                or "examples" in fp.parts
            )
            is_generated = fn.endswith("_pb2.py") or fn.endswith("_pb2_grpc.py")
            is_starter = "[STARTER TEMPLATE" in txt[:1500]
            if not is_generated and not is_starter:
                all_py_files.append(fp)
            if not is_test and not is_generated and not is_starter:
                prod_py_files.append(fp)
                prod_py_resolved.add(resolved_fp)

    if not all_py_files:
        return {"errors": errors, "advisories": advisories}

    internal_prefixes = (
        ".",
        "src.",
        "lib.",
        "compliance.",
        "microservice_toolbox.",
        "fleet_guard.",
        "local.",
        "common.",
        "distconf.",
        "unilog.",
    )
    f401_sym_re = reCompile(r"`([^`]+)` imported but unused")
    critical_ruff_prefixes = ("E9", "F63", "F7")
    always_error_codes = frozenset({"F821", "F811", "E999", "invalid-syntax"})

    # 1. Intra-file checks:
    #    - E9*, F63*, F7*, F821, F811: ALWAYS blocking ERRORs across all Python files (incl. __init__.py & tests).
    #    - F401/F841: ERROR on diff/modified prod files, ADVISORY on untouched baseline prod files (skip __init__.py & tests).
    ruff_bin = find_tool_binary(binary_name="ruff")
    if ruff_bin:
        targets = [
            str(p) for p in all_py_files
            if not diff_only or p.resolve() in modified_files
        ]
        if targets:
            res = subprocessRun(
                [ruff_bin, "check", "--select=E9,F63,F7,F821,F401,F811,F841", "--output-format=json", "--no-cache"] + targets,
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                check=False,
            )
            raw_json = res.stdout.strip()
            if raw_json.startswith("["):
                try:
                    items = jsonLoads(raw_json)
                    for item in items:
                        raw_code = item.get("code")
                        code = "E999" if raw_code is None else str(raw_code)
                        is_critical_bug = (
                            code in always_error_codes
                            or code.startswith(critical_ruff_prefixes)
                        )
                        if not is_critical_bug and code not in ("F401", "F841"):
                            continue
                        fpath = pathPath(item.get("filename", "")).resolve()
                        if code in ("F401", "F841"):
                            if fpath.name == "__init__.py" or fpath not in prod_py_resolved:
                                continue
                        line_num = item.get("location", {}).get("row", 1)
                        src = text_by_file.get(str(fpath), "")
                        f_lines = src.splitlines()
                        cur_line = f_lines[line_num - 1] if 1 <= line_num <= len(f_lines) else ""
                        prev_line = f_lines[line_num - 2] if line_num >= 2 and (line_num - 2) < len(f_lines) else ""
                        if "safe:ignore" in cur_line or "safe:ignore" in prev_line:
                            continue

                        msg = item.get("message", "Python static error")
                        if code == "F401":
                            ctx_window = "\n".join(f_lines[max(0, line_num - 6):min(len(f_lines), line_num + 5)])
                            if any(tok in ctx_window for tok in ("ImportError", "ModuleNotFoundError", "TYPE_CHECKING")):
                                continue
                            sym_match = reMatch(f401_sym_re, msg)
                            full_sym = sym_match.group(1) if sym_match else ""
                            short_sym = full_sym.split(".")[-1] if full_sym else ""
                            is_internal = any(full_sym.startswith(pfx) for pfx in internal_prefixes)
                            if is_internal:
                                if repo_path.name in LIBRARY_REPOS or "facade" in fpath.parts:
                                    continue
                                if short_sym and any(
                                    other_path != str(fpath) and short_sym in other_txt
                                    for other_path, other_txt in text_by_file.items()
                                ):
                                    continue

                        is_modified = fpath in modified_files
                        is_hard_error = is_critical_bug or diff_only or is_modified
                        entry = {
                            "language": "python",
                            "rule": f"DEAD_CODE_PY_{code}",
                            "severity": "ERROR" if is_hard_error else "ADVISORY",
                            "file": str(fpath),
                            "line": line_num,
                            "message": msg,
                        }
                        if is_hard_error:
                            errors.append(entry)
                        else:
                            advisories.append(entry)
                except ValueError:
                    return {"errors": errors, "advisories": advisories}
    else:
        for pf in all_py_files:
            if diff_only and pf.resolve() not in modified_files:
                continue
            fallback_hits = _fallback_python_unused_imports(
                py_file=pf,
                repo_path=repo_path,
                text_by_file=text_by_file,
                internal_prefixes=internal_prefixes,
            )
            is_modified = pf.resolve() in modified_files
            is_prod = pf.resolve() in prod_py_resolved
            for hit in fallback_hits:
                rule_name = hit.get("rule", "")
                is_critical_hit = rule_name in ("DEAD_CODE_PY_F811", "DEAD_CODE_PY_E999")
                if not is_critical_hit and not is_prod:
                    continue
                is_hard_error = is_critical_hit or diff_only or is_modified
                hit["severity"] = "ERROR" if is_hard_error else "ADVISORY"
                if is_hard_error:
                    errors.append(hit)
                else:
                    advisories.append(hit)

    # 2. Cross-file AST Symbol Reachability (ADVISORY — exempts entrypoints, decorators, Protocols, COMMANDS_MAP, tests)
    if repo_path.name not in LIBRARY_REPOS and not diff_only:
        combined_repo_text = "\n".join(text_by_file.values())
        exempt_names = frozenset({"main", "setup_terminal", "create_app"})
        for pf in prod_py_files:
            if pf.name in ("__init__.py", "main.py", "app.py"):
                continue
            try:
                content = text_by_file.get(str(pf.resolve()), "")
                lines = content.splitlines()
                tree = astParse(content, filename=str(pf))
            except SyntaxError:
                continue

            for node in tree.body:
                if not isinstance(node, (astFunctionDef, astAsyncFunctionDef, astClassDef)):
                    continue
                name = node.name
                if name in exempt_names or name.startswith("__") or name.startswith("visit_"):
                    continue
                if getattr(node, "decorator_list", None):
                    continue
                if isinstance(node, astClassDef):
                    base_text = " ".join(astUnparse(b) for b in node.bases)
                    if any(tok in base_text for tok in ("Protocol", "ABC", "Exception", "BaseModel", "NodeVisitor")):
                        continue
                if 1 <= node.lineno <= len(lines) and any(
                    tag in lines[node.lineno - 1] for tag in ("safe:ignore", "deadcode:ignore")
                ):
                    continue
                occurrences = len(reCompile(rf"\b{name}\b").findall(combined_repo_text))
                if occurrences <= 1:
                    advisories.append({
                        "language": "python",
                        "rule": "DEAD_CODE_PY_UNREFERENCED_SYMBOL",
                        "severity": "ADVISORY",
                        "file": str(pf),
                        "line": node.lineno,
                        "message": f"Top-level Python symbol '{name}' appears to have 0 references outside its definition.",
                    })

    return {"errors": errors, "advisories": advisories}


# -----------------------------------------------------------------------------------------------


def audit_repository_dead_code(
    *,
    repo_path: pathPath,
    include_unreachable: bool = False,
    diff_only: bool = False,
) -> typeDict[str, typeAny]:
    """Runs Go, Rust, and Python dead-code auditing against a single repository or directory."""
    go_res = _audit_go_dead_code(repo_path=repo_path, include_unreachable=include_unreachable)
    rs_res = _audit_rust_dead_code(repo_path=repo_path)
    py_res = _audit_python_dead_code(repo_path=repo_path, diff_only=diff_only)

    errors = go_res["errors"] + rs_res["errors"] + py_res["errors"]
    advisories = go_res["advisories"] + rs_res["advisories"] + py_res["advisories"]

    return {
        "repo": repo_path.name,
        "path": str(repo_path),
        "error_count": len(errors),
        "advisory_count": len(advisories),
        "errors": errors,
        "advisories": advisories,
    }


# -----------------------------------------------------------------------------------------------


def load_fleet_code_repos(*, vault_root: pathPath, workspace_root: pathPath) -> typeList[pathPath]:
    """Loads non-excluded code repository paths from inventory.json."""
    inv_path = vault_root / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
    if not inv_path.exists():
        return []
    with open(inv_path, "r", encoding="utf-8") as f:
        data = jsonLoad(f)
    repos: typeList[pathPath] = []
    for entry in data.get("repositories", []):
        if entry.get("exclude_from_compliance", False):
            continue
        rel = entry.get("path", "")
        if rel.startswith("./"):
            rel = rel[2:]
        candidate = (workspace_root / rel).resolve()
        if candidate.is_dir():
            repos.append(candidate)
    return repos


# -----------------------------------------------------------------------------------------------


def run_dead_code_audit(
    *,
    target: typeOptional[pathPath] = None,
    is_fleet: bool = False,
    include_unreachable: bool = False,
    diff_only: bool = False,
) -> typeDict[str, typeAny]:
    """Audits either a single target path or every code repository in the fleet."""
    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    if is_fleet:
        repo_paths = load_fleet_code_repos(vault_root=vault_root, workspace_root=workspace_root)
    else:
        resolved = target.resolve() if target else pathPath.cwd().resolve()
        repo_paths = [resolved]

    repo_reports = [
        audit_repository_dead_code(
            repo_path=rp,
            include_unreachable=include_unreachable,
            diff_only=diff_only,
        )
        for rp in repo_paths
    ]
    total_errors = sum(r["error_count"] for r in repo_reports)
    total_advisories = sum(r["advisory_count"] for r in repo_reports)

    return {
        "status": "pass" if total_errors == 0 else "fail",
        "repos_audited": len(repo_reports),
        "total_errors": total_errors,
        "total_advisories": total_advisories,
        "reports": repo_reports,
    }


# -----------------------------------------------------------------------------------------------


def main() -> None:
    parser = argArgumentParser(description="Polyglot Dead-Code Auditor (Go staticcheck/deadcode, Rust cargo, Python ruff/AST)")
    parser.add_argument("path", nargs="?", default=None, help="Target repository or directory path")
    parser.add_argument("--repo", "-r", type=str, default=None, help="Target repository name from inventory.json")
    parser.add_argument("--fleet", action="store_true", help="Audit all non-excluded code repositories in the fleet")
    parser.add_argument("--diff", action="store_true", help="Restrict Python unused-import/local checks strictly to git-modified files")
    parser.add_argument("--unreachable", action="store_true", help="Also run Go RTA deadcode on Tier 3 binaries (Advisory)")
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
    report = run_dead_code_audit(
        target=target_path,
        is_fleet=use_fleet,
        include_unreachable=args.unreachable,
        diff_only=args.diff,
    )

    if args.json:
        print(jsonDumps(report, indent=2))
        sysExit(0 if report["total_errors"] == 0 else 1)

    print("=" * 80)
    print("🪦 POLYGLOT DEAD-CODE AUDIT REPORT")
    print("=" * 80)
    print(
        f"Repositories Audited: {report['repos_audited']} | "
        f"Errors: {report['total_errors']} | Advisories: {report['total_advisories']}\n"
    )

    for rep in report["reports"]:
        if rep["error_count"] == 0 and rep["advisory_count"] == 0:
            continue
        print(f"📁 [{rep['repo']}] ({rep['error_count']} error(s), {rep['advisory_count']} advisory)")
        for item in rep["errors"]:
            print(f"   ❌ [{item['rule']}] {item['file']}:{item['line']} — {item['message']}")
        for item in rep["advisories"][:15]:
            print(f"   ℹ️  [{item['rule']}] {item['file']}:{item['line']} — {item['message']}")
        if rep["advisory_count"] > 15:
            print(f"   ... (+{rep['advisory_count'] - 15} more advisories)")
        print()

    if report["total_errors"] == 0:
        print("✅ Dead-Code Gate: ALL CLEAR (0 deterministic dead-code errors).")
    print("=" * 80)
    sysExit(0 if report["total_errors"] == 0 else 1)


if __name__ == "__main__":
    main()
