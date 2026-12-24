#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Infrastructure and test-isolation compliance rules auditing Dockerfiles, GitHub Actions
workflows, Zone 1 unit test isolation, prohibited literal /.dockerenv checks, and
microservice-toolbox bypass governance.

DATA FLOW:
1. Audits Dockerfiles for pinned runtimes, OCI labels, and lockfile-reproducible builds (no unpinned git clones or go work init).
2. Audits .github/workflows/*.yml for [FLEET-ARCHITECT] / Sync-ID headers and master workflow delegation.
3. Audits Zone 1 unit tests for sibling repo leaks and standalone.yaml symlink dependencies.
4. Flags literal '/.dockerenv' references outside comments and docstrings.
5. Flags Tier 3 microservice code bypassing microservice-toolbox messaging, spec/wiretap, or lifecycle.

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
    search as reSearch,
    split as reSplit,
    sub as reSub,
)
from typing import Any as typeAny, Dict as typeDict, List as typeList, Set as typeSet
from yaml import safe_load as yamlSafeLoad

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
            return violations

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
    """Audits a Dockerfile for baseline runtime pinning, OCI labels, and lockfile-reproducible builds."""
    violations: typeList[typeDict[str, typeAny]] = []
    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return violations

    lines = content.splitlines()
    has_oci_label = False
    is_helper_or_test_dockerfile = (
        file_path.name != "Dockerfile"
        or "scripts" in file_path.parts
        or "00-Environment" in file_path.parts
        or "sandbox-testing" in file_path.parts
    )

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

        if not is_helper_or_test_dockerfile:
            if reSearch(r"\bgit\s+clone\b.*(?:-b|--branch)\s+(?:develop|main|master)\b", stripped):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "DOCKERFILE_UNPINNED_GIT_CLONE",
                    "message": (
                        "Dockerfile clones a floating branch ('-b develop/main/master'), breaking build reproducibility. "
                        "Build from committed go.mod/go.sum (GOWORK=off go mod verify) or fetch exact 40-char SHAs from fleet-ffi.lock."
                    ),
                })

            if "go work init" in stripped:
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "DOCKERFILE_GOWORK_OVERRIDE",
                    "message": (
                        "Dockerfile runs 'go work init', which silently overrides locked go.mod/go.sum versions. "
                        "Build with GOWORK=off against committed go.mod/go.sum or exact SHAs in fleet-ffi.lock."
                    ),
                })

    if not has_oci_label and not is_helper_or_test_dockerfile:
        violations.append({
            "file": str(file_path),
            "line": 1,
            "rule": "DOCKERFILE_MISSING_OCI_LABEL",
            "message": "Dockerfile is missing 'LABEL org.opencontainers.image.source=\"https://github.com/Bastien-Antigravity/...\"' for GHCR package linkage.",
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


def audit_dependabot_impl(file_path: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Audits .github/dependabot.yml files for governance headers and coordinated gomod ignore rules."""
    violations: typeList[typeDict[str, typeAny]] = []
    if "archive" in file_path.parts:
        return violations

    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return violations

    if "[FLEET-ARCHITECT]" not in content or "Sync-ID:" not in content:
        violations.append({
            "file": str(file_path),
            "line": 1,
            "rule": "DEPENDABOT_HEADER_MISSING",
            "message": (
                f"Dependabot config '{file_path.name}' is missing mandatory '# [FLEET-ARCHITECT]' or '# Sync-ID:' governance headers."
            ),
        })

    try:
        parsed = yamlSafeLoad(content)
    except Exception as exc:
        violations.append({
            "file": str(file_path),
            "line": 1,
            "rule": "DEPENDABOT_INVALID_YAML",
            "message": f"Dependabot config '{file_path.name}' is not valid YAML: {exc}",
        })
        return violations

    updates = parsed.get("updates", []) if isinstance(parsed, dict) else []
    if not isinstance(updates, list):
        return violations

    for entry in updates:
        if not isinstance(entry, dict):
            continue
        ecosystem = str(entry.get("package-ecosystem", "")).strip().lower()
        if ecosystem != "gomod":
            continue
        raw_ignore = entry.get("ignore")
        ignored_names: typeSet[str] = set()
        if isinstance(raw_ignore, list):
            for item in raw_ignore:
                if isinstance(item, dict):
                    dep_name = str(item.get("dependency-name", "")).strip()
                    if dep_name:
                        ignored_names.add(dep_name)
        missing = [
            req for req in ("go", "github.com/Bastien-Antigravity/*")
            if req not in ignored_names
        ]
        if missing:
            violations.append({
                "file": str(file_path),
                "line": 1,
                "rule": "DEPENDABOT_UNCOORDINATED_GOMOD_POLICY",
                "message": (
                    f"Dependabot gomod updater must ignore {missing} so isolated PRs cannot drift Go subversion "
                    f"away from central master-ci.yml or bypass FleetCommander topological lockfile sync."
                ),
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
            ("DecryptSecret(" in content or "BuildSpecFromConfig(" in content or "PublishSync(" in content)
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
                            "Unit test calls LoadConfig(\"standalone\", ...) without a self-contained CONFIG_PATH temp fixture. "
                            "In GitHub Actions single-repo checkouts, the standalone.yaml symlink to ../docker-deployment is broken "
                            "and ~/.bastien/keys/private.pem is absent. Create a temp YAML via t.TempDir() + t.Setenv(\"CONFIG_PATH\", ...) "
                            "or move multi-repo scenario tests to sandbox-testing."
                        ),
                    })

    sibling_escape_re = reCompile(
        r"""(?:readFileSync|ReadFile|open)\s*\([^)]*(?:\.\./){2,}(?:config-server|watchdog-agent|notif-server|log-server|tele-remote|web-interface|docker-deployment|obsidian-brain)/"""
    )
    sibling_bin_re = reCompile(
        r"""(?:\.\./){2,}(?:distributed-config|safe-socket|universal-logger|flexible-logger|microservice-toolbox)/bin/"""
    )
    has_existence_guard = any(g in content for g in ("existsSync", "os.Stat", "osPathExists", ".exists()"))
    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith(("#", "//", "*")):
            continue
        if (not has_existence_guard and sibling_escape_re.search(line)) or sibling_bin_re.search(line):
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "UNIT_TEST_CROSS_REPO_LEAK",
                "message": (
                    "Unit test references files or binaries from a sibling repository ('../../<repo>/...'). "
                    "Single-repo GitHub Actions checkouts do not contain sibling repositories. "
                    "Use self-contained test fixtures or move cross-repository tests to sandbox-testing."
                ),
            })

    return violations


# -----------------------------------------------------------------------------------------------

_TOOLBOX_BYPASS_EXEMPT_PARTS = frozenset({
    "microservice-toolbox",
    "safe-socket",
    "distributed-config",
    "flexible-logger",
    "universal-logger",
    "docker-deployment",
    "sandbox-testing",
    "05-Fleet-Operation",
    "auditing",
    "tests",
    "test",
    "examples",
    "integration",
    "archive",
})

_NATS_RAW_RE = reCompile(r"\b(?:nats\.Connect|nats\.connect|natsConnect|async_nats::connect)\s*\(")
_SPEC_WIRE_RAW_RE = reCompile(r"""['"][^'"]*(?:/api/v1/register|/api/v1/telemetry/wiretap)[^'"]*['"]""")
_SIGNAL_RAW_RE = reCompile(r"\b(?:signal\.Notify|signal\.signal|signalSignal)\s*\(")


def _python_docstring_lines(content: str, file_path: pathPath) -> typeSet[int]:
    """Returns 1-based line numbers belonging exclusively to Python docstrings."""
    doc_lines: typeSet[int] = set()
    try:
        tree = astParse(content, filename=str(file_path))
    except SyntaxError:
        return doc_lines
    for parent in astWalk(tree):
        if isinstance(parent, (astModule, astClassDef, astFunctionDef, astAsyncFunctionDef)):
            if parent.body and isinstance(parent.body[0], astExpr):
                val = parent.body[0].value
                if isinstance(val, astConstant) and isinstance(val.value, str):
                    end_ln = getattr(val, "end_lineno", val.lineno) or val.lineno
                    for ln in range(val.lineno, end_ln + 1):
                        doc_lines.add(ln)
    return doc_lines


# -----------------------------------------------------------------------------------------------


def audit_toolbox_bypass_impl(
    *,
    file_path: pathPath,
    ext: str,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Detects Tier 3 microservices bypassing microservice-toolbox messaging, spec/wiretap, or lifecycle."""
    violations: typeList[typeDict[str, typeAny]] = []
    if ext not in (".go", ".py", ".rs"):
        return violations

    fn = file_path.name
    if fn.endswith(("_test.go", "_test.py")) or fn.startswith("test_"):
        return violations

    parts = set(file_path.parts)
    if parts & _TOOLBOX_BYPASS_EXEMPT_PARTS:
        return violations

    is_web_interface = "web-interface" in parts
    doc_lines = _python_docstring_lines(content, file_path) if ext == ".py" else set()
    in_block_comment = False

    for idx, line in enumerate(lines, 1):
        prev_line = lines[idx - 2] if idx >= 2 else ""
        if "safe:ignore" in line or "safe:ignore" in prev_line:
            continue

        if ext == ".py":
            if idx in doc_lines:
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            code_part = reSplit(r"(?:^|\s)#", line, maxsplit=1)[0]
        else:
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
            code_part = reSub(r"(?<!:)//.*$", "", work)

        if not code_part.strip():
            continue

        if reSearch(_NATS_RAW_RE, code_part):
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "TOOLBOX_BYPASS_NATS",
                "message": (
                    "Direct NATS client dialer bypasses microservice-toolbox messaging mTLS/ACL governance. "
                    "Use microservice-toolbox messaging (ResolveNatsConfig / ConnectNats / NatsClient)."
                ),
            })

        if not is_web_interface and reSearch(_SPEC_WIRE_RAW_RE, code_part):
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "TOOLBOX_BYPASS_SPEC_REGISTER",
                "message": (
                    "Hand-rolled HTTP call targeting /api/v1/register or /api/v1/telemetry/wiretap bypasses "
                    "microservice-toolbox. Use toolbox spec (PublishWithLifecycle / publish_spec / spec::publish) "
                    "or wiretap modules instead."
                ),
            })

        if reSearch(_SIGNAL_RAW_RE, code_part):
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "TOOLBOX_BYPASS_SIGNAL",
                "message": (
                    "Raw OS signal handler bypasses microservice-toolbox deterministic LIFO shutdown. "
                    "Register shutdown hooks via microservice-toolbox lifecycle.Manager."
                ),
            })

    return violations
