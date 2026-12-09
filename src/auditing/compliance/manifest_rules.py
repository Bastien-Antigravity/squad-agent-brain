#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Polyglot build manifest compliance rules blocking local filesystem path pollution across
go.mod, Cargo.toml, pyproject.toml, requirements*.txt, and CMakeLists.txt, plus go.mod auto-fix.

DATA FLOW:
1. Scans dependency manifests for relative/absolute local path overrides.
2. Emits structured compliance violations with remediation hints pointing to go.work / .cargo/config.toml / _bastien_workspace.pth.
3. Strips local filesystem replace directives in go.mod when fix_go_mod_impl is invoked.

KEY PARAMETERS:
- file_path: Path to the manifest file being audited.
"""

from pathlib import Path as pathPath
from re import IGNORECASE as reIgnoreCase, compile as reCompile, match as reMatch, search as reSearch, split as reSplit
from typing import Any as typeAny, Dict as typeDict, List as typeList

# -----------------------------------------------------------------------------------------------


def is_external_local_path(dep_path: str) -> bool:
    """Returns True if a manifest path escapes the repository root or uses an absolute/Windows path."""
    cleaned = dep_path.strip()
    return (
        cleaned.startswith("..")
        or cleaned.startswith("/")
        or cleaned.startswith("~")
        or "\\" in cleaned
        or "/../" in cleaned
        or cleaned.startswith("./..")
    )


# -----------------------------------------------------------------------------------------------


def audit_go_mod_impl(
    *,
    file_path: pathPath,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Audits a go.mod file for local filesystem replace directives."""
    violations: typeList[typeDict[str, typeAny]] = []
    in_replace_block = False

    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("//"):
            continue
        if stripped.startswith("replace ("):
            in_replace_block = True
            continue
        if in_replace_block:
            if stripped == ")":
                in_replace_block = False
                continue
            if "=>" in stripped:
                parts = stripped.split("=>", 1)
                target = parts[0].strip()
                dest = parts[1].strip()
                if dest.startswith(".") or dest.startswith("/") or "\\" in dest:
                    violations.append({
                        "file": str(file_path),
                        "line": idx,
                        "rule": "GO_LOCAL_REPLACE_POLLUTION",
                        "message": (
                            f"Local filesystem replace directive detected in go.mod ('{target} => {dest}'). "
                            f"Pushing this to GitHub breaks standalone CI/Docker builds. "
                            f"Rely on root go.work for local resolution instead of committing replace directives."
                        ),
                    })
            continue

        if stripped.startswith("replace ") and "=>" in stripped:
            parts = stripped.split("=>", 1)
            target = parts[0].replace("replace", "").strip()
            dest = parts[1].strip()
            if dest.startswith(".") or dest.startswith("/") or "\\" in dest:
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "GO_LOCAL_REPLACE_POLLUTION",
                    "message": (
                        f"Local filesystem replace directive detected in go.mod ('{target} => {dest}'). "
                        f"Pushing this to GitHub breaks standalone CI/Docker builds. "
                        f"Rely on root go.work for local resolution instead of committing replace directives."
                    ),
                })

    return violations


# -----------------------------------------------------------------------------------------------


def audit_cargo_toml_impl(file_path: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Audits a Cargo.toml file for local filesystem path dependencies in dependency or [patch] sections."""
    violations: typeList[typeDict[str, typeAny]] = []
    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return violations

    current_section = ""
    in_dep_section = False

    for idx, line in enumerate(content.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        section_match = reMatch(r"^(\[\[?)\s*(.+?)\s*(\]\]?)\s*(?:#.*)?$", stripped)
        if section_match:
            brackets = section_match.group(1)
            current_section = section_match.group(2).strip()
            sec_lower = current_section.lower()
            if brackets == "[[":
                in_dep_section = False
            else:
                in_dep_section = (
                    sec_lower in ("dependencies", "dev-dependencies", "build-dependencies", "workspace.dependencies", "patch")
                    or sec_lower.startswith(("patch.", "dependencies.", "dev-dependencies.", "build-dependencies.", "workspace.dependencies."))
                    or sec_lower.endswith((".dependencies", ".dev-dependencies", ".build-dependencies"))
                    or any(tok in sec_lower for tok in (".dependencies.", ".dev-dependencies.", ".build-dependencies."))
                )
            continue

        if not in_dep_section:
            continue

        path_match = reSearch(r"""(?<![a-zA-Z0-9_])path\s*=\s*(["'])([^"']+)\1""", stripped)
        if path_match:
            dep_path = path_match.group(2).strip()
            if is_external_local_path(dep_path):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "RUST_LOCAL_PATH_POLLUTION",
                    "message": (
                        f"Local filesystem path dependency detected in Cargo.toml ('{dep_path}' in [{current_section}]). "
                        f"Pushing this to GitHub breaks standalone CI/Docker builds. "
                        f"Use canonical git = 'https://github.com/Bastien-Antigravity/...' in Cargo.toml and rely on workspace root .cargo/config.toml paths override for local resolution."
                    ),
                })

    return violations


# -----------------------------------------------------------------------------------------------


_BASTIEN_GIT_URL_RE = reCompile(
    r"""git\+https://github\.com/Bastien-Antigravity/[A-Za-z0-9._-]+(?:\.git)?(?:@([^#"'\s]+))?"""
)
_HEX_SHA40_RE = reCompile(r"^[0-9a-f]{40}$")


def audit_python_manifest_impl(file_path: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Audits pyproject.toml and requirements*.txt manifests for local paths and unpinned Bastien git refs."""
    violations: typeList[typeDict[str, typeAny]] = []
    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return violations

    filename = file_path.name
    is_requirements = filename.startswith("requirements") and filename.endswith(".txt")
    is_pyproject = filename == "pyproject.toml"
    if not (is_requirements or is_pyproject):
        return violations

    current_section = ""
    for idx, line in enumerate(content.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if is_requirements:
            code_part = reSplit(r"(?:^|\s)#", stripped, maxsplit=1)[0].strip()
            if not code_part:
                continue
            has_local_editable = bool(reSearch(r"(?:^|\s)(?:-e|--editable)(?:\s*=|\s+)(?:\.\.(?:[/\\]|$)|[/~]|file://)", code_part))
            has_file_uri = "file://" in code_part
            has_local_at_ref = bool(reSearch(r"@\s*(?:\.\.(?:[/\\]|$)|[/~]|file://)", code_part))
            starts_with_local_path = code_part.startswith(("../", "..\\", "/Users/", "/", "~/", "~\\"))
            if has_local_editable or has_file_uri or has_local_at_ref or starts_with_local_path:
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "PYTHON_LOCAL_PATH_POLLUTION",
                    "message": (
                        f"Local filesystem dependency path detected in Python manifest ('{code_part}'). "
                        f"Pushing this to GitHub breaks standalone CI/Docker builds. "
                        f"Use canonical 'git+https://github.com/Bastien-Antigravity/...' URLs and rely on bootstrap_microservice / _bastien_workspace.pth for local workspace resolution."
                    ),
                })
                continue

            for git_match in _BASTIEN_GIT_URL_RE.finditer(code_part):
                git_ref = git_match.group(1) or ""
                if not _HEX_SHA40_RE.match(git_ref):
                    violations.append({
                        "file": str(file_path),
                        "line": idx,
                        "rule": "PYTHON_UNPINNED_GIT_REF",
                        "message": (
                            f"Unpinned Bastien-Antigravity git dependency ('{git_match.group(0)}') in {filename}. "
                            f"Pin an exact 40-char commit SHA via '@<sha>' (auto-synced by FleetCommander sync-deps)."
                        ),
                    })
            continue

        section_match = reMatch(r"^(\[\[?)\s*(.+?)\s*(\]\]?)\s*(?:#.*)?$", stripped)
        if section_match:
            current_section = section_match.group(2).strip().lower()
            continue

        code_part = reSplit(r"(?:^|\s)#", stripped, maxsplit=1)[0].strip()
        has_file_uri = "file://" in code_part
        has_local_at_ref = bool(reSearch(r"@\s*(?:\.\.(?:[/\\]|$)|[/~])", code_part))
        path_match = reSearch(r"""(?<![a-zA-Z0-9_])path\s*=\s*(["'])([^"']+)\1""", code_part)
        has_external_path = bool(path_match and is_external_local_path(path_match.group(2)))
        if has_file_uri or has_local_at_ref or has_external_path:
            detail = path_match.group(2).strip() if has_external_path else code_part
            section_note = f" in [{current_section}]" if current_section else ""
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "PYTHON_LOCAL_PATH_POLLUTION",
                "message": (
                    f"Local filesystem dependency path detected in Python manifest ('{detail}'{section_note}). "
                    f"Pushing this to GitHub breaks standalone CI/Docker builds. "
                    f"Use canonical 'git+https://github.com/Bastien-Antigravity/...' URLs and rely on bootstrap_microservice / _bastien_workspace.pth for local workspace resolution."
                ),
            })
            continue

        for git_match in _BASTIEN_GIT_URL_RE.finditer(code_part):
            git_ref = git_match.group(1) or ""
            if not _HEX_SHA40_RE.match(git_ref):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "PYTHON_UNPINNED_GIT_REF",
                    "message": (
                        f"Unpinned Bastien-Antigravity git dependency ('{git_match.group(0)}') in {filename}. "
                        f"Pin an exact 40-char commit SHA via '@<sha>' (auto-synced by FleetCommander sync-deps)."
                    ),
                })

    return violations


# -----------------------------------------------------------------------------------------------


def audit_cmake_lists_impl(file_path: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Audits a service CMakeLists.txt for local path pollution that breaks standalone CI/Docker builds."""
    violations: typeList[typeDict[str, typeAny]] = []
    parts = file_path.parts
    if len(parts) >= 3 and parts[-3:] == ("microservice-toolbox", "cpp", "CMakeLists.txt"):
        return violations

    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return violations

    has_fetchcontent = "FetchContent_Declare" in content and "GIT_REPOSITORY" in content
    if_depth = 0

    for idx, line in enumerate(content.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        code_part = reSplit(r"(?:^|\s)#", line, maxsplit=1)[0].strip()
        if not code_part:
            continue

        if reMatch(r"^\s*if\s*\(", code_part, flags=reIgnoreCase):
            if_depth += 1
            continue
        if reMatch(r"^\s*endif\s*\(", code_part, flags=reIgnoreCase):
            if_depth = max(0, if_depth - 1)
            continue

        has_local_subdir = bool(reSearch(r"\badd_subdirectory\s*\(\s*[\"']?(?:\.\.[/\\]|/)", code_part, flags=reIgnoreCase))
        if has_local_subdir and (if_depth == 0 or not has_fetchcontent):
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "CPP_LOCAL_PATH_POLLUTION",
                "message": (
                    f"Unconditional local add_subdirectory detected in CMakeLists.txt ('{code_part}'). "
                    f"Pushing this to GitHub breaks standalone CI/Docker builds. "
                    f"Use local-first FETCHCONTENT_SOURCE_DIR_* discovery with FetchContent_Declare GitHub fallback."
                ),
            })
            continue

        if "/Users/" in code_part:
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "CPP_LOCAL_PATH_POLLUTION",
                "message": (
                    f"Hardcoded machine-specific '/Users/' path detected in CMakeLists.txt ('{code_part}'). "
                    f"Use local-first FETCHCONTENT_SOURCE_DIR_* discovery and HINTS with FetchContent_Declare GitHub fallback."
                ),
            })

    return violations


# -----------------------------------------------------------------------------------------------


def fix_go_mod_impl(file_path: pathPath) -> bool:
    """Safely strips local filesystem replace directives from go.mod while preserving version replaces."""
    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception:
        return False

    lines = content.splitlines()
    new_lines: typeList[str] = []
    modified = False
    in_replace_block = False
    replace_block_lines: typeList[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("replace ("):
            in_replace_block = True
            replace_block_lines = []
            continue

        if in_replace_block:
            if stripped == ")":
                in_replace_block = False
                kept = []
                for r_line in replace_block_lines:
                    r_stripped = r_line.strip()
                    if "=>" in r_stripped and not r_stripped.startswith("//"):
                        parts = r_stripped.split("=>", 1)
                        dest = parts[1].strip()
                        if dest.startswith(".") or dest.startswith("/") or "\\" in dest:
                            modified = True
                            continue
                    kept.append(r_line)
                if kept:
                    new_lines.append("replace (")
                    new_lines.extend(kept)
                    new_lines.append(")")
                else:
                    modified = True
                    if new_lines and new_lines[-1] == "":
                        new_lines.pop()
                continue
            else:
                replace_block_lines.append(line)
                continue

        if stripped.startswith("replace ") and "=>" in stripped and not stripped.startswith("//"):
            parts = stripped.split("=>", 1)
            dest = parts[1].strip()
            if dest.startswith(".") or dest.startswith("/") or "\\" in dest:
                modified = True
                continue

        new_lines.append(line)

    if modified:
        result = "\n".join(new_lines).rstrip() + "\n"
        file_path.write_text(result, encoding="utf-8")
    return modified
