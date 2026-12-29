#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Polyglot build manifest compliance rules blocking local filesystem path pollution across
go.mod, Cargo.toml, pyproject.toml, requirements*.txt, and CMakeLists.txt, enforcing exact
Go subversion parity (CANONICAL_GO_VERSION), retired Python tool bans, and Python manifest
dependency completeness via AST import scanning, plus go.mod auto-fix.

DATA FLOW:
1. Scans dependency manifests for relative/absolute local path overrides and Go subversion drift.
2. Walks sibling Python sources via AST to detect required third-party imports missing from requirements.txt / pyproject.toml.
3. Emits structured compliance violations with remediation hints pointing to go.work / .cargo/config.toml / _bastien_workspace.pth.
4. Strips local filesystem replace directives and aligns Go subversion in go.mod when fix_go_mod_impl is invoked.

KEY PARAMETERS:
- file_path: Path to the manifest file being audited.
"""

from ast import Attribute as astAttribute, If as astIf, Import as astImport, ImportFrom as astImportFrom, Name as astName, Try as astTry, Tuple as astTuple, iter_child_nodes as astIterChildNodes, parse as astParse, walk as astWalk
from os import walk as osWalk
from pathlib import Path as pathlibPath
from re import IGNORECASE as reIgnoreCase, compile as reCompile, match as reMatch, search as reSearch, split as reSplit, sub as reSub
from sys import builtin_module_names as sysBuiltinModuleNames, stdlib_module_names as sysStdlibModuleNames
from tomllib import loads as tomlLoads
from typing import Any as typeAny, Dict as typeDict, List as typeList, Set as typeSet, Tuple as typeTuple

# -----------------------------------------------------------------------------------------------

CANONICAL_GO_VERSION = "1.26.12"

_RETIRED_PYTHON_PACKAGES: typeSet[str] = {"vulture"}

_MANIFEST_SKIP_DIRS: typeSet[str] = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "target",
    "build",
    "dist",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "archive",
    "examples",
    "fixtures",
}

_PLATFORM_STDLIB_EXTRAS: typeSet[str] = {
    "__future__",
    "fcntl",
    "grp",
    "msvcrt",
    "nt",
    "posix",
    "pwd",
    "resource",
    "termios",
    "winreg",
    "winsound",
}

_IMPORT_TO_PYPI_DISTS: typeDict[str, typeTuple[str, ...]] = {
    "yaml": ("pyyaml",),
    "pil": ("pillow",),
    "psycopg2": ("psycopg2-binary", "psycopg2"),
    "discord": ("discord-py",),
    "google.genai": ("google-genai",),
    "google.protobuf": ("protobuf",),
    "google.auth": ("google-auth",),
    "grpc": ("grpcio",),
    "nats": ("nats-py",),
    "dotenv": ("python-dotenv", "dotenv"),
    "sklearn": ("scikit-learn",),
    "bs4": ("beautifulsoup4",),
    "dateutil": ("python-dateutil",),
    "attr": ("attrs",),
    "jwt": ("pyjwt",),
    "cv2": ("opencv-python",),
    "tree_sitter": ("tree-sitter",),
    "tree_sitter_languages": ("tree-sitter-languages",),
    "sentence_transformers": ("sentence-transformers",),
    "pydantic_settings": ("pydantic-settings",),
    "microservice_toolbox": ("microservice-toolbox",),
    "safesocket": ("safe-socket",),
    "unilog": ("unilog",),
    "distconf": ("distconf",),
}

# -----------------------------------------------------------------------------------------------


def _normalize_dist_name(name: str) -> str:
    """Normalizes a PEP 503 Python distribution name for case- and separator-insensitive matching."""
    return reSub(r"[-_.]+", "-", name.strip()).lower()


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
    file_path: pathlibPath,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Audits a go.mod file for local filesystem replace directives and exact Go subversion drift."""
    violations: typeList[typeDict[str, typeAny]] = []
    in_replace_block = False
    check_version = "archive" not in file_path.parts

    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("//"):
            continue

        if check_version:
            go_ver_match = reMatch(r"^go\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)$", stripped)
            if go_ver_match:
                declared_ver = go_ver_match.group(1)
                if declared_ver != CANONICAL_GO_VERSION:
                    violations.append({
                        "file": str(file_path),
                        "line": idx,
                        "rule": "GO_VERSION_SUBVERSION_DRIFT",
                        "message": (
                            f"Go subversion drift in go.mod ('go {declared_ver}'). "
                            f"Ecosystem canonical Go version is 'go {CANONICAL_GO_VERSION}'. "
                            f"Align go.mod (or run ./fleet.sh sync-deps) so all modules and CI share the exact same subversion."
                        ),
                    })
                continue

            tc_match = reMatch(r"^toolchain\s+go([0-9]+\.[0-9]+(?:\.[0-9]+)?)$", stripped)
            if tc_match and tc_match.group(1) != CANONICAL_GO_VERSION:
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "GO_VERSION_SUBVERSION_DRIFT",
                    "message": (
                        f"Conflicting Go toolchain directive ('toolchain go{tc_match.group(1)}') in go.mod. "
                        f"Ecosystem canonical Go version is '{CANONICAL_GO_VERSION}'."
                    ),
                })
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


def audit_cargo_toml_impl(file_path: pathlibPath) -> typeList[typeDict[str, typeAny]]:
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


def _parse_declared_python_dists(*, file_path: pathlibPath, content: str, is_pyproject: bool) -> typeSet[str]:
    """Extracts normalized PEP 503 distribution names declared in requirements*.txt or pyproject.toml."""
    declared: typeSet[str] = set()
    if is_pyproject:
        try:
            parsed = tomlLoads(content)
        except Exception:
            return declared
        project = parsed.get("project", {}) if isinstance(parsed, dict) else {}
        if isinstance(project, dict):
            proj_name = project.get("name")
            if isinstance(proj_name, str) and proj_name.strip():
                declared.add(_normalize_dist_name(proj_name))
            raw_deps: typeList[str] = []
            deps = project.get("dependencies")
            if isinstance(deps, list):
                raw_deps.extend(d for d in deps if isinstance(d, str))
            opt_deps = project.get("optional-dependencies")
            if isinstance(opt_deps, dict):
                for grp_list in opt_deps.values():
                    if isinstance(grp_list, list):
                        raw_deps.extend(d for d in grp_list if isinstance(d, str))
            for item in raw_deps:
                match = reMatch(r"^\s*([A-Za-z0-9_.-]+)", item)
                if match:
                    declared.add(_normalize_dist_name(match.group(1)))
        return declared

    for raw_line in content.splitlines():
        code_part = reSplit(r"(?:^|\s)#", raw_line.strip(), maxsplit=1)[0].strip()
        if not code_part:
            continue
        req_include = reMatch(r"^(?:-r|--requirement)\s+(.+)$", code_part)
        if req_include:
            included_path = (file_path.parent / req_include.group(1).strip()).resolve()
            if included_path != file_path.resolve():
                try:
                    inc_text = included_path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                declared.update(
                    _parse_declared_python_dists(
                        file_path=included_path,
                        content=inc_text,
                        is_pyproject=False,
                    )
                )
            continue
        if code_part.startswith("-"):
            continue
        match = reMatch(r"^\s*([A-Za-z0-9_.-]+)", code_part)
        if match:
            declared.add(_normalize_dist_name(match.group(1)))
    return declared


# -----------------------------------------------------------------------------------------------


def _is_optional_import_try(node: typeAny) -> bool:
    """Returns True if an AST Try block catches ImportError, ModuleNotFoundError, Exception, or bare except."""
    if not isinstance(node, astTry):
        return False
    for handler in node.handlers:
        if handler.type is None:
            return True
        caught_names: typeList[str] = []
        if isinstance(handler.type, astName):
            caught_names.append(handler.type.id)
        elif isinstance(handler.type, astTuple):
            caught_names.extend(elt.id for elt in handler.type.elts if isinstance(elt, astName))
        if any(name in ("ImportError", "ModuleNotFoundError", "Exception") for name in caught_names):
            return True
    return False


# -----------------------------------------------------------------------------------------------


def _collect_required_imports_from_ast(tree: typeAny) -> typeSet[str]:
    """Collects unconditional import module identifiers from a Python AST, skipping optional/TYPE_CHECKING blocks."""
    modules: typeSet[str] = set()

    def _visit(node: typeAny) -> None:
        if _is_optional_import_try(node):
            return
        if isinstance(node, astIf):
            for test_node in astWalk(node.test):
                if (isinstance(test_node, astName) and test_node.id == "TYPE_CHECKING") or (
                    isinstance(test_node, astAttribute) and test_node.attr == "TYPE_CHECKING"
                ):
                    return
        if isinstance(node, astImport):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "google" and len(parts) >= 2:
                    modules.add(f"google.{parts[1]}")
                else:
                    modules.add(parts[0])
        elif isinstance(node, astImportFrom):
            if node.level == 0 and node.module:
                parts = node.module.split(".")
                if parts[0] == "google":
                    if len(parts) >= 2:
                        modules.add(f"google.{parts[1]}")
                    else:
                        for alias in node.names:
                            if alias.name != "*":
                                modules.add(f"google.{alias.name}")
                else:
                    modules.add(parts[0])
        for child in astIterChildNodes(node):
            _visit(child)

    _visit(tree)
    return modules


# -----------------------------------------------------------------------------------------------


def _audit_python_manifest_completeness(
    *,
    file_path: pathlibPath,
    content: str,
    is_pyproject: bool,
) -> typeList[typeDict[str, typeAny]]:
    """Verifies every unconditional third-party Python import in the manifest scope is declared."""
    violations: typeList[typeDict[str, typeAny]] = []
    if "archive" in file_path.parts:
        return violations
    if file_path.name != "requirements.txt" and not is_pyproject:
        return violations
    if file_path.name == "requirements-ci.txt" and (file_path.parent / "requirements.txt").is_file():
        return violations

    manifest_dir = file_path.parent
    py_files: typeList[pathlibPath] = []
    local_modules: typeSet[str] = set()

    for dirpath, dirnames, filenames in osWalk(manifest_dir):
        dp = pathlibPath(dirpath)
        kept_dirs: typeList[str] = []
        for dirname in dirnames:
            if dirname in _MANIFEST_SKIP_DIRS or dirname.endswith(".egg-info"):
                continue
            sub = dp / dirname
            if sub != manifest_dir and (
                (sub / ".git").exists()
                or (sub / "requirements.txt").is_file()
                or (sub / "pyproject.toml").is_file()
                or (sub / "setup.py").is_file()
            ):
                continue
            kept_dirs.append(dirname)
            local_modules.add(dirname)
        dirnames[:] = kept_dirs

        for fname in filenames:
            if fname.endswith(".py"):
                fp = dp / fname
                py_files.append(fp)
                local_modules.add(fp.stem)

    if not py_files:
        return violations

    declared_dists = _parse_declared_python_dists(
        file_path=file_path,
        content=content,
        is_pyproject=is_pyproject,
    )
    stdlib_names = set(sysStdlibModuleNames) | set(sysBuiltinModuleNames) | _PLATFORM_STDLIB_EXTRAS
    missing_sources: typeDict[str, str] = {}

    for py_file in sorted(py_files):
        try:
            tree = astParse(py_file.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for mod in _collect_required_imports_from_ast(tree):
            top = mod.split(".")[0]
            if mod in stdlib_names or top in stdlib_names or mod in local_modules or top in local_modules:
                continue
            candidate_dists = _IMPORT_TO_PYPI_DISTS.get(
                mod.lower(),
                _IMPORT_TO_PYPI_DISTS.get(top.lower(), (_normalize_dist_name(mod),)),
            )
            if any(dist in declared_dists for dist in candidate_dists):
                continue
            canonical_pkg = candidate_dists[0]
            if canonical_pkg not in missing_sources:
                missing_sources[canonical_pkg] = str(py_file.relative_to(manifest_dir))

    for missing_pkg, sample_file in sorted(missing_sources.items()):
        violations.append({
            "file": str(file_path),
            "line": 1,
            "rule": "PYTHON_MISSING_MANIFEST_DEPENDENCY",
            "message": (
                f"Required Python package '{missing_pkg}' (imported in '{sample_file}') is missing from {file_path.name}. "
                f"Add a pinned entry to {file_path.name} so fresh Windows/Linux/CI installs succeed."
            ),
        })
    return violations


# -----------------------------------------------------------------------------------------------


def audit_python_manifest_impl(file_path: pathlibPath) -> typeList[typeDict[str, typeAny]]:
    """Audits pyproject.toml and requirements*.txt manifests for local paths, unpinned refs, retired tools, and missing deps."""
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
            pkg_match = reMatch(r"^\s*([A-Za-z0-9_.-]+)", code_part)
            if pkg_match and _normalize_dist_name(pkg_match.group(1)) in _RETIRED_PYTHON_PACKAGES:
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "PYTHON_RETIRED_DEPENDENCY",
                    "message": (
                        f"Retired dependency '{pkg_match.group(1)}' found in {filename}. "
                        f"Remove it (vulture is permanently retired in favor of ruff + AST dead-code auditing)."
                    ),
                })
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
        if current_section.startswith(("project", "tool.uv", "tool.poetry")):
            dep_str_match = reSearch(r"""["']([A-Za-z0-9_.-]+)(?:\s*[=<>!~@;\[]|["'])""", code_part)
            if dep_str_match and _normalize_dist_name(dep_str_match.group(1)) in _RETIRED_PYTHON_PACKAGES:
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "PYTHON_RETIRED_DEPENDENCY",
                    "message": (
                        f"Retired dependency '{dep_str_match.group(1)}' found in {filename}. "
                        f"Remove it (vulture is permanently retired in favor of ruff + AST dead-code auditing)."
                    ),
                })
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

    violations.extend(
        _audit_python_manifest_completeness(
            file_path=file_path,
            content=content,
            is_pyproject=is_pyproject,
        )
    )
    return violations


# -----------------------------------------------------------------------------------------------


def audit_cmake_lists_impl(file_path: pathlibPath) -> typeList[typeDict[str, typeAny]]:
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


def fix_go_mod_impl(file_path: pathlibPath) -> bool:
    """Safely strips local filesystem replace directives and aligns go.mod to CANONICAL_GO_VERSION."""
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
        go_ver_match = reMatch(r"^go\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)$", stripped)
        if go_ver_match:
            if go_ver_match.group(1) != CANONICAL_GO_VERSION:
                new_lines.append(f"go {CANONICAL_GO_VERSION}")
                modified = True
            else:
                new_lines.append(line)
            continue

        tc_match = reMatch(r"^toolchain\s+go([0-9]+\.[0-9]+(?:\.[0-9]+)?)$", stripped)
        if tc_match and tc_match.group(1) != CANONICAL_GO_VERSION:
            modified = True
            continue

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
