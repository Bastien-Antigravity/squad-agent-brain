#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Python AST compliance rules enforcing Bastien Granular Functional Imports, camelCase aliasing,
and cross-OS platform-exclusive import restrictions.

DATA FLOW:
1. Parses target Python source into an AST.
2. Enforces single-line combined granular imports, camelCase external aliases, and unaliased local imports.
3. Flags top-level imports of OS-exclusive stdlib modules (winreg, fcntl, pwd, etc.).

KEY PARAMETERS:
- file_path: Path to the Python file being audited.
- content: Source text of the Python file.
"""

from ast import Import as astImport, ImportFrom as astImportFrom, parse as astParse
from pathlib import Path as pathPath
from sys import path as sysPath
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional

from .ports_ssot import PLATFORM_EXCLUSIVE_MODULES, PLATFORM_EXCLUSIVE_OS_SYMBOLS

# -----------------------------------------------------------------------------------------------


def audit_python_imports_impl(file_path: pathPath, content: typeOptional[str] = None) -> typeList[typeDict[str, typeAny]]:
    """
    Audits a Python source file for strict adherence to the Bastien Granular Functional Import
    and camelCase Aliasing rules.
    """
    violations: typeList[typeDict[str, typeAny]] = []
    if file_path.suffix.lower() != ".py":
        return violations

    if content is None:
        try:
            content = file_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return violations

    try:
        tree = astParse(content, filename=str(file_path))
    except SyntaxError:
        return violations

    squad_root = str(pathPath(__file__).resolve().parent.parent.parent.parent)
    if squad_root not in sysPath:
        sysPath.insert(0, squad_root)
    from src.lib.improved_transformer import CodeTransformer

    lines = content.splitlines()
    bootstrap_end_line = 0
    for idx, l in enumerate(lines, 1):
        if any(k in l for k in ("bootstrap_microservice(", "ensure_import_paths(", "import src.bootstrap as bootstrap")):
            bootstrap_end_line = idx

    seen_from_modules: typeDict[str, int] = {}

    for node in tree.body:
        if isinstance(node, astImport):
            if node.lineno <= bootstrap_end_line:
                continue
            for alias in node.names:
                if alias.name == "src.bootstrap" and alias.asname == "bootstrap":
                    continue
                suggested_prefix = CodeTransformer.make_camel_alias(alias.name, "func")
                violations.append({
                    "file": str(file_path),
                    "line": node.lineno,
                    "rule": "PYTHON_WHOLE_MODULE_IMPORT",
                    "message": (
                        f"Whole-module 'import {alias.name}' is prohibited outside bootstrap. "
                        f"Use granular functional import with camelCase alias (e.g., 'from {alias.name} import func as {suggested_prefix}')."
                    ),
                })
        elif isinstance(node, astImportFrom):
            if node.lineno <= bootstrap_end_line:
                continue
            mod_name = node.module or ""
            level = node.level or 0
            is_internal = CodeTransformer.is_internal_module(mod_name, level)

            full_mod_key = ("." * level) + mod_name
            if full_mod_key in seen_from_modules:
                violations.append({
                    "file": str(file_path),
                    "line": node.lineno,
                    "rule": "PYTHON_SEPARATE_MODULE_IMPORTS",
                    "message": (
                        f"Multiple 'from {full_mod_key} import ...' lines detected (previous on line {seen_from_modules[full_mod_key]}). "
                        f"Combine all symbols from '{full_mod_key}' onto a single line."
                    ),
                })
            else:
                seen_from_modules[full_mod_key] = node.lineno

            for alias in node.names:
                if alias.name == "*":
                    violations.append({
                        "file": str(file_path),
                        "line": node.lineno,
                        "rule": "PYTHON_WILDCARD_IMPORT",
                        "message": f"Wildcard import 'from {full_mod_key} import *' is prohibited.",
                    })
                    continue

                if is_internal:
                    if alias.asname is not None:
                        violations.append({
                            "file": str(file_path),
                            "line": node.lineno,
                            "rule": "PYTHON_LOCAL_IMPORT_ALIASED",
                            "message": (
                                f"Internal import 'from {full_mod_key} import {alias.name} as {alias.asname}' must NOT be aliased. "
                                f"The camelCase aliasing rule applies strictly to external and standard libraries."
                            ),
                        })
                else:
                    if alias.name in ("bootstrap_microservice", "init_microservice", "ensure_virtualenv", "prepend_venv_bin", "ensure_import_paths", "get_venv_python"):
                        continue
                    expected_alias = CodeTransformer.make_camel_alias(mod_name, alias.name)
                    if not alias.asname:
                        violations.append({
                            "file": str(file_path),
                            "line": node.lineno,
                            "rule": "PYTHON_UNALIASED_IMPORT",
                            "message": (
                                f"Unaliased import '{alias.name}' from '{mod_name}'. "
                                f"Use Bastien camelCase aliasing: 'from {mod_name} import {alias.name} as {expected_alias}'."
                            ),
                        })
                    elif "_" in alias.asname or not alias.asname[0].islower() or not any(ch.isupper() for ch in alias.asname):
                        violations.append({
                            "file": str(file_path),
                            "line": node.lineno,
                            "rule": "PYTHON_UNALIASED_IMPORT",
                            "message": (
                                f"Non-camelCase alias '{alias.asname}' for '{alias.name}' from '{mod_name}'. "
                                f"Use Bastien camelCase aliasing (e.g., 'as {expected_alias}')."
                            ),
                        })

    return violations


# -----------------------------------------------------------------------------------------------


def audit_cross_os_top_level_imports_impl(
    *,
    file_path: pathPath,
    content: str,
) -> typeList[typeDict[str, typeAny]]:
    """Bans platform-exclusive stdlib imports at module top-level (tree.body)."""
    violations: typeList[typeDict[str, typeAny]] = []
    try:
        tree = astParse(content, filename=str(file_path))
    except SyntaxError:
        return violations

    for node in tree.body:
        if isinstance(node, astImport):
            for alias in node.names:
                parts = alias.name.split(".")
                root_mod = parts[0]
                is_banned_mod = root_mod in PLATFORM_EXCLUSIVE_MODULES
                is_banned_os = root_mod == "os" and len(parts) > 1 and parts[1] in PLATFORM_EXCLUSIVE_OS_SYMBOLS
                if is_banned_mod or is_banned_os:
                    violations.append({
                        "file": str(file_path),
                        "line": node.lineno,
                        "rule": "CROSS_OS_TOP_LEVEL_IMPORT",
                        "message": (
                            f"Platform-exclusive top-level import '{alias.name}' breaks cross-OS compatibility. "
                            f"Defer import inside a platform guard (e.g., if sysPlatform == 'win32':) or function scope."
                        ),
                    })
        elif isinstance(node, astImportFrom):
            if (node.level or 0) > 0:
                continue
            mod_name = node.module or ""
            root_mod = mod_name.split(".")[0]
            if root_mod in PLATFORM_EXCLUSIVE_MODULES:
                violations.append({
                    "file": str(file_path),
                    "line": node.lineno,
                    "rule": "CROSS_OS_TOP_LEVEL_IMPORT",
                    "message": (
                        f"Platform-exclusive top-level import from '{mod_name}' breaks cross-OS compatibility. "
                        f"Defer import inside a platform guard (e.g., if sysPlatform == 'win32':) or function scope."
                    ),
                })
            elif mod_name == "os":
                for alias in node.names:
                    if alias.name in PLATFORM_EXCLUSIVE_OS_SYMBOLS:
                        violations.append({
                            "file": str(file_path),
                            "line": node.lineno,
                            "rule": "CROSS_OS_TOP_LEVEL_IMPORT",
                            "message": (
                                f"Platform-exclusive top-level import 'from os import {alias.name}' breaks cross-OS compatibility. "
                                f"Defer import inside a platform guard (e.g., if sysPlatform == 'win32':) or function scope."
                            ),
                        })

    return violations
