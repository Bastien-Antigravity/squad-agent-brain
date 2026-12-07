#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Infrastructure and test-isolation compliance rules auditing Dockerfiles, GitHub Actions
workflows, Zone 1 unit test isolation, and prohibited literal /.dockerenv checks.

DATA FLOW:
1. Audits Dockerfiles for pinned runtimes, OCI labels, and go.work initialization.
2. Audits .github/workflows/*.yml for [FLEET-ARCHITECT] / Sync-ID headers and master workflow delegation.
3. Audits Zone 1 unit tests for sibling repo leaks and standalone.yaml symlink dependencies.
4. Flags literal '/.dockerenv' references outside comments and docstrings.

KEY PARAMETERS:
- file_path: Path to the Dockerfile, workflow, or source/test file being audited.
"""

from ast import (
    AsyncFunctionDef as astAsyncFunctionDef,
    ClassDef as astClassDef,
    Constant as astConstant,
    Expr as astExpr,
    FunctionDef as astFunctionDef,
    Module as astModule,
    parse as astParse,
    walk as astWalk,
)
from pathlib import Path as pathPath
from re import (
    IGNORECASE as reIgnoreCase,
    compile as reCompile,
    match as reMatch,
    split as reSplit,
    sub as reSub,
)
from typing import Any as typeAny, Dict as typeDict, List as typeList

# -----------------------------------------------------------------------------------------------


def audit_dockerenv_prohibited_impl(
    *,
    file_path: pathPath,
    ext: str,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Flags literal '/.dockerenv' references outside comments and docstrings."""
    violations: typeList[typeDict[str, typeAny]] = []
    target_literal = "/." + "dockerenv"
    rule_msg = (
        "Literal reference to '/.dockerenv' is prohibited. "
        "Check environment variable DOCKER_ENV == \"true\" instead."
    )

    if target_literal not in content:
        return violations

    if ext == ".py":
        try:
            tree = astParse(content, filename=str(file_path))
            docstring_node_ids = set()
            for parent in astWalk(tree):
                if isinstance(parent, (astModule, astClassDef, astFunctionDef, astAsyncFunctionDef)):
                    if parent.body and isinstance(parent.body[0], astExpr):
                        val = parent.body[0].value
                        if isinstance(val, astConstant) and isinstance(val.value, str):
                            docstring_node_ids.add(id(val))

            for node in astWalk(tree):
                if (
                    isinstance(node, astConstant)
                    and isinstance(node.value, str)
                    and id(node) not in docstring_node_ids
                    and target_literal in node.value
                ):
                    violations.append({
                        "file": str(file_path),
                        "line": node.lineno,
                        "rule": "DOCKERENV_PROHIBITED",
                        "message": rule_msg,
                    })
            return violations
        except SyntaxError:
            pass

    in_block_comment = False
    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if ext in (".py", ".sh"):
            if stripped.startswith("#"):
                continue
            code_part = reSplit(r"(?:^|\s)#", line, maxsplit=1)[0]
            if target_literal in code_part:
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "DOCKERENV_PROHIBITED",
                    "message": rule_msg,
                })
            continue

        work = line
        if in_block_comment:
            if "*/" in work:
                work = work.split("*/", 1)[1]
                in_block_comment = False
            else:
                continue
        work = reSub(r"/\*.*?\*/", "", work)
        if "/*" in work:
            work = work.split("/*", 1)[0]
            in_block_comment = True
        work = reSub(r"(?<!:)//.*$", "", work)
        if target_literal in work:
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "DOCKERENV_PROHIBITED",
                "message": rule_msg,
            })

    return violations


# -----------------------------------------------------------------------------------------------


def audit_dockerfile_impl(file_path: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Audits a Dockerfile for baseline runtime pinning, OCI labels, and go.work initialization."""
    violations: typeList[typeDict[str, typeAny]] = []
    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return violations

    lines = content.splitlines()
    has_oci_label = False
    clones_toolbox = "/workspace/microservice-toolbox" in content
    has_gowork_init = "go work init" in content

    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if "org.opencontainers.image.source" in stripped:
            has_oci_label = True

        from_match = reMatch(r"^FROM\s+([^\s]+)", stripped, flags=reIgnoreCase)
        if from_match:
            image_ref = from_match.group(1)
            if image_ref.startswith("golang:") and not image_ref.startswith("golang:1.25"):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "DOCKERFILE_RUNTIME_PIN_DRIFT",
                    "message": f"Go image '{image_ref}' violates Fixed Version Rule (must pin to golang:1.25*).",
                })
            elif image_ref.startswith("python:") and not image_ref.startswith("python:3.12"):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "DOCKERFILE_RUNTIME_PIN_DRIFT",
                    "message": f"Python image '{image_ref}' violates Fixed Version Rule (must pin to python:3.12*).",
                })
            elif image_ref.startswith("rust:") and not image_ref.startswith("rust:1.91"):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "DOCKERFILE_RUNTIME_PIN_DRIFT",
                    "message": f"Rust image '{image_ref}' violates Fixed Version Rule (must pin to rust:1.91*).",
                })
            elif image_ref.startswith("alpine:") and not image_ref.startswith("alpine:3.20"):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "DOCKERFILE_RUNTIME_PIN_DRIFT",
                    "message": f"Alpine base '{image_ref}' violates Fixed Version Rule (must pin to alpine:3.20).",
                })

        if clones_toolbox and "GOWORK=off" in stripped:
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "DOCKERFILE_GOWORK_DISABLED",
                "message": (
                    "Dockerfile clones sibling Go modules into /workspace/* but disables go.work via GOWORK=off. "
                    "Initialize go.work with 'go work init' so cloned develop modules are used."
                ),
            })

    is_helper_or_test_dockerfile = (
        file_path.name != "Dockerfile"
        or "scripts" in file_path.parts
        or "00-Environment" in file_path.parts
        or "sandbox-testing" in file_path.parts
    )
    if not has_oci_label and not is_helper_or_test_dockerfile:
        violations.append({
            "file": str(file_path),
            "line": 1,
            "rule": "DOCKERFILE_MISSING_OCI_LABEL",
            "message": "Dockerfile is missing 'LABEL org.opencontainers.image.source=\"https://github.com/Bastien-Antigravity/...\"' for GHCR package linkage.",
        })

    if clones_toolbox and not has_gowork_init:
        violations.append({
            "file": str(file_path),
            "line": 1,
            "rule": "DOCKERFILE_MISSING_GOWORK",
            "message": (
                "Dockerfile clones sibling Go repositories into /workspace/* without running 'go work init'. "
                "Because go.mod has no local replace directives, 'go work init' is required to resolve cloned /workspace modules."
            ),
        })

    return violations


# -----------------------------------------------------------------------------------------------


def audit_github_workflow_impl(file_path: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Audits .github/workflows/*.yml files for governance headers and centralized workflow delegation."""
    violations: typeList[typeDict[str, typeAny]] = []
    parts = file_path.parts
    if "05-Fleet-Operation" in parts or "04-Templates" in parts:
        return violations

    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return violations

    filename = file_path.name
    if "[FLEET-ARCHITECT]" not in content or "Sync-ID:" not in content:
        violations.append({
            "file": str(file_path),
            "line": 1,
            "rule": "WORKFLOW_HEADER_MISSING",
            "message": (
                f"GitHub workflow '{filename}' is missing mandatory '# [FLEET-ARCHITECT]' or '# Sync-ID:' governance headers."
            ),
        })

    if filename == "ci.yml":
        if "Bastien-Antigravity/fleet-operation-brain/.github/workflows/master-ci.yml" not in content:
            violations.append({
                "file": str(file_path),
                "line": 1,
                "rule": "WORKFLOW_NOT_DELEGATED",
                "message": "ci.yml must delegate exclusively to 'Bastien-Antigravity/fleet-operation-brain/.github/workflows/master-ci.yml@develop'.",
            })
    elif filename == "docker-publish.yml":
        if "Bastien-Antigravity/fleet-operation-brain/.github/workflows/master-docker-publish.yml" not in content:
            violations.append({
                "file": str(file_path),
                "line": 1,
                "rule": "WORKFLOW_NOT_DELEGATED",
                "message": "docker-publish.yml must delegate to centralized 'Bastien-Antigravity/fleet-operation-brain/.github/workflows/master-docker-publish.yml@develop'.",
            })

    return violations


# -----------------------------------------------------------------------------------------------


def audit_unit_test_isolation_impl(
    *,
    file_path: pathPath,
    ext: str,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Audits Zone 1 unit tests outside sandbox-testing for single-repo CI self-containment."""
    violations: typeList[typeDict[str, typeAny]] = []
    if "sandbox-testing" in file_path.parts:
        return violations

    if ext == ".go" and 'LoadConfig("standalone"' in content:
        expects_disk_secrets_or_local = (
            "DecryptSecret(" in content
            and "CONFIG_PATH" not in content
            and "TempDir" not in content
        )
        if expects_disk_secrets_or_local:
            for idx, line in enumerate(lines, 1):
                if 'LoadConfig("standalone"' in line and not line.strip().startswith("//"):
                    violations.append({
                        "file": str(file_path),
                        "line": idx,
                        "rule": "UNIT_TEST_STANDALONE_SYMLINK_DEPENDENCY",
                        "message": (
                            "Unit test calls LoadConfig(\"standalone\", ...) and DecryptSecret(...) without a self-contained CONFIG_PATH temp fixture. "
                            "In GitHub Actions single-repo checkouts, the standalone.yaml symlink to ../docker-deployment is broken "
                            "and ~/.bastien/keys/private.pem is absent. Create a temp YAML via t.TempDir() + t.Setenv(\"CONFIG_PATH\", ...) "
                            "or move multi-repo scenario tests to sandbox-testing."
                        ),
                    })

    sibling_escape_re = reCompile(
        r"""(?:readFileSync|ReadFile|open)\s*\([^)]*(?:\.\./){2,}(?:config-server|watchdog-agent|notif-server|log-server|tele-remote|web-interface|docker-deployment|obsidian-brain)/"""
    )
    has_existence_guard = any(g in content for g in ("existsSync", "os.Stat", "osPathExists", ".exists()"))
    if not has_existence_guard:
        for idx, line in enumerate(lines, 1):
            if sibling_escape_re.search(line):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "UNIT_TEST_CROSS_REPO_LEAK",
                    "message": (
                        "Unit test directly reads files from a sibling repository ('../../<repo>/...') without an existence guard. "
                        "Single-repo GitHub Actions checkouts do not contain sibling repositories. "
                        "Move cross-repository tests to sandbox-testing or guard with an existence check."
                    ),
                })

    return violations
