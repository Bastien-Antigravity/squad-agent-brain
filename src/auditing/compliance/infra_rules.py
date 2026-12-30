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
    Add as astAdd,
    AnnAssign as astAnnAssign,
    Assign as astAssign,
    AsyncFunctionDef as astAsyncFunctionDef,
    Attribute as astAttribute,
    BinOp as astBinOp,
    Call as astCall,
    ClassDef as astClassDef,
    Constant as astConstant,
    Dict as astDict,
    Expr as astExpr,
    For as astFor,
    FormattedValue as astFormattedValue,
    FunctionDef as astFunctionDef,
    JoinedStr as astJoinedStr,
    Module as astModule,
    Name as astName,
    Try as astTry,
    parse as astParse,
    walk as astWalk,
)
from pathlib import Path as pathPath, PureWindowsPath as pathPureWindowsPath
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
            if image_ref.startswith("golang:") and not image_ref.startswith("golang:1.26"):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "DOCKERFILE_RUNTIME_PIN_DRIFT",
                    "message": f"Go image '{image_ref}' violates Fixed Version Rule (must pin to golang:1.26*).",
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
    """Audits test files for single-repo CI self-containment and ecosystem testdb database isolation."""
    violations: typeList[typeDict[str, typeAny]] = []

    # Ecosystem testdb Isolation Rule (applies across Zone 1 unit tests AND Zone 2 sandbox-testing)
    if ext in (".py", ".go", ".rs", ".sql"):
        uses_mock_pool = any(
            tok in content
            for tok in ("mock_pool", "fake_pool", "MagicMock", "unittestMagicMock", "Mock(")
        )
        targets_testdb = any(
            tok in content
            for tok in ("testdb", "test_db_name", "get_test_db_name", "resolve_test_db_name", "TEST_DBNAME")
        )
        has_live_pg_store = any(
            tok in content
            for tok in (
                "PostgresParentStore(",
                "PostgresLexicalStore(",
                "PostgresAlignmentService(",
                "PostgresCodebaseDB(",
                "PostgresGraphDB(",
                "PgVectorStore(",
                "PostgresMemoryStore(",
            )
        )
        test_schema_lit_re = reCompile(
            r"""['"](?:test_[A-Za-z0-9_-]+|test-[A-Za-z0-9_-]+|mock-[A-Za-z0-9_-]+|mock_[A-Za-z0-9_-]+|clean-dest-[A-Za-z0-9_-]+)['"]"""
        )
        prod_dsn_re = reCompile(r"""postgres(?:ql)?://[^'"\s]+/(?:obsidiandb|maindb)\b""", reIgnoreCase)
        has_create_schema = "CREATE SCHEMA" in content.upper()

        if not uses_mock_pool and not targets_testdb:
            if has_live_pg_store and test_schema_lit_re.search(content):
                for idx, line in enumerate(lines, 1):
                    stripped = line.strip()
                    if stripped.startswith(("#", "//", "*")) or "safe:ignore" in line:
                        continue
                    prev_line = lines[idx - 2] if idx >= 2 else ""
                    if "safe:ignore" in prev_line:
                        continue
                    if test_schema_lit_re.search(line):
                        violations.append({
                            "file": str(file_path),
                            "line": idx,
                            "rule": "TEST_DB_ISOLATION_VIOLATION",
                            "message": (
                                "Database test instantiates live PostgreSQL store with test/mock schema without targeting "
                                "'testdb' (capabilities.timescale_db.test_db_name / get_test_db_name). "
                                "All test schemas (test_domain_brain, test_rag_engine, test_rag_kms_ext, clean-dest-brain, "
                                "mock-vault, test_*, mock-*) must execute exclusively inside 'testdb', never 'obsidiandb' or 'maindb'."
                            ),
                        })
                        break
            elif has_create_schema and prod_dsn_re.search(content):
                for idx, line in enumerate(lines, 1):
                    stripped = line.strip()
                    if stripped.startswith(("#", "//", "*")) or "safe:ignore" in line:
                        continue
                    if prod_dsn_re.search(line):
                        violations.append({
                            "file": str(file_path),
                            "line": idx,
                            "rule": "TEST_DB_ISOLATION_VIOLATION",
                            "message": (
                                "Test executes CREATE SCHEMA against production database DSN (obsidiandb/maindb). "
                                "Route all database test schemas strictly into 'testdb'."
                            ),
                        })
                        break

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


# -----------------------------------------------------------------------------------------------

_TIER0_FORBIDDEN_ENV_RE = reCompile(
    r"""(?:\bBASTIEN_TLS_[A-Z0-9_]+\b|\bSTRICT_LOGGER\b|(?:Getenv|getenv|osGetenv|env::var)\s*\(\s*["']CONTAINER["']\s*\)|/etc/bastien/tls)"""
)


def audit_tier0_pure_config_impl(
    *,
    file_path: pathPath,
    ext: str,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Enforces pure SocketConfig dynamism inside Tier-0 safe-socket (zero hidden TLS/logger/CONTAINER env fallbacks)."""
    violations: typeList[typeDict[str, typeAny]] = []
    if "safe-socket" not in file_path.parts:
        return violations
    if ext not in (".go", ".py", ".rs", ".cpp", ".hpp", ".h", ".c"):
        return violations

    fn = file_path.name
    if fn.endswith(("_test.go", "_test.py")) or fn.startswith("test_") or "tests" in file_path.parts:
        return violations

    doc_lines = _python_docstring_lines(content, file_path) if ext == ".py" else set()
    in_block_comment = False
    in_rust_cfg_test = False

    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if ext == ".rs" and stripped.startswith("#[cfg(test)]"):
            in_rust_cfg_test = True
        if in_rust_cfg_test:
            continue

        prev_line = lines[idx - 2] if idx >= 2 else ""
        if "safe:ignore" in line or "safe:ignore" in prev_line:
            continue

        if ext == ".py":
            if idx in doc_lines or not stripped or stripped.startswith("#"):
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

        m = reSearch(_TIER0_FORBIDDEN_ENV_RE, code_part)
        if m:
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "SAFE_SOCKET_ENV_LEAK",
                "message": (
                    f"Prohibited out-of-AppConfig env/path fallback ({m.group(0)}) inside Tier-0 safe-socket. "
                    "Pass TLS paths, TLSMode, Logger, and IsDocker explicitly via SocketConfig / SafeSocket_CreateWithTLS."
                ),
            })

    return violations


# -----------------------------------------------------------------------------------------------

_DISTCONF_STRICT_LOGGER_RE = reCompile(r"""["']STRICT_LOGGER["']""")
_DISTCONF_ENV_CALL_RE = reCompile(r"""\bos\.(?:Getenv|LookupEnv)\s*\(\s*["']([^"']+)["']\s*\)""")
_DISTCONF_FALLBACK_LITERAL_RE = reCompile(r"""["'](?:127\.0\.0\.1|/etc/bastien[^"']*)["']""")
_DISTCONF_CLOUD_ALLOWED_ENVS = frozenset({"DOCKER_ENV", "CONFIG_PATH", "NAME", "CHECK_TEST_IPS"})
_DISTCONF_PURE_SUBDIRS = frozenset({"core", "facade", "factory", "network", "strategies"})


def audit_tier1_distconf_dynamism_impl(
    *,
    file_path: pathPath,
    ext: str,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Enforces pure dynamism inside Tier-1 distributed-config (zero STRICT_LOGGER, zero env/IP fallbacks in non-loader packages)."""
    violations: typeList[typeDict[str, typeAny]] = []
    if "distributed-config" not in file_path.parts or ext != ".go":
        return violations

    fn = file_path.name
    if fn.endswith("_test.go"):
        return violations

    parts = file_path.parts
    dc_idx = parts.index("distributed-config")
    rel_parts = parts[dc_idx + 1 :]
    in_pure_pkg = len(rel_parts) >= 2 and rel_parts[0] == "src" and rel_parts[1] in _DISTCONF_PURE_SUBDIRS
    is_cloud_strategy = len(rel_parts) >= 3 and rel_parts[0] == "src" and rel_parts[1] == "strategies" and rel_parts[2] == "cloud.go"

    in_block_comment = False
    for idx, line in enumerate(lines, 1):
        prev_line = lines[idx - 2] if idx >= 2 else ""
        if "safe:ignore" in line or "safe:ignore" in prev_line:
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
        code_part = reSub(r"(?<!:)//.*$", "", work)
        if not code_part.strip():
            continue

        if reSearch(_DISTCONF_STRICT_LOGGER_RE, code_part):
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "DISTCONF_ENV_OR_FALLBACK_LEAK",
                "message": "Prohibited STRICT_LOGGER environment override inside distributed-config.",
            })
            continue

        if not in_pure_pkg:
            continue

        env_match = reSearch(_DISTCONF_ENV_CALL_RE, code_part)
        if env_match:
            env_name = env_match.group(1)
            if not (is_cloud_strategy and env_name in _DISTCONF_CLOUD_ALLOWED_ENVS):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "DISTCONF_ENV_OR_FALLBACK_LEAK",
                    "message": (
                        f"Prohibited os.Getenv/LookupEnv({env_name!r}) inside distributed-config/src/{rel_parts[1]}. "
                        "Keep environment bootstrap strictly in src/loader or src/secret."
                    ),
                })

        lit_match = reSearch(_DISTCONF_FALLBACK_LITERAL_RE, code_part)
        if lit_match:
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "DISTCONF_ENV_OR_FALLBACK_LEAK",
                "message": (
                    f"Prohibited hardcoded IP/path fallback ({lit_match.group(0)}) inside distributed-config/src/{rel_parts[1]}. "
                    "Consume validated CommonConfig / Capabilities verbatim."
                ),
            })

    return violations


# -----------------------------------------------------------------------------------------------

_TOOLBOX_FORBIDDEN_ENV_OR_FALLBACK_RE = reCompile(
    r"""(?:\bSTRICT_LOGGER\b|\bBASTIEN_TLS_[A-Z0-9_]+\b|(?:Getenv|getenv|osGetenv|environ\.get|osEnviron\.get|env::var)\s*\(\s*["']CONTAINER["']\s*\)|["']unknown-service["'])"""
)


def audit_tier2_toolbox_dynamism_impl(
    *,
    file_path: pathPath,
    ext: str,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Enforces pure AppConfig dynamism inside Tier-2 microservice-toolbox (zero STRICT_LOGGER, BASTIEN_TLS_*, CONTAINER, or unknown-service fallbacks)."""
    violations: typeList[typeDict[str, typeAny]] = []
    if "microservice-toolbox" not in file_path.parts:
        return violations
    if ext not in (".go", ".py", ".rs", ".cpp", ".hpp", ".h", ".c"):
        return violations

    fn = file_path.name
    if (
        fn.endswith(("_test.go", "_test.py"))
        or fn.startswith("test_")
        or "tests" in file_path.parts
        or "examples" in file_path.parts
        or "integration" in file_path.parts
    ):
        return violations

    doc_lines = _python_docstring_lines(content, file_path) if ext == ".py" else set()
    in_block_comment = False
    in_rust_cfg_test = False

    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if ext == ".rs" and stripped.startswith("#[cfg(test)]"):
            in_rust_cfg_test = True
        if in_rust_cfg_test:
            continue

        prev_line = lines[idx - 2] if idx >= 2 else ""
        if "safe:ignore" in line or "safe:ignore" in prev_line:
            continue

        if ext == ".py":
            if idx in doc_lines or not stripped or stripped.startswith("#"):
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

        m = reSearch(_TOOLBOX_FORBIDDEN_ENV_OR_FALLBACK_RE, code_part)
        if m:
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "TOOLBOX_ENV_OR_FALLBACK_LEAK",
                "message": (
                    f"Prohibited out-of-AppConfig env/fallback ({m.group(0)}) inside Tier-2 microservice-toolbox. "
                    "Consume validated AppConfig values directly with zero silent fallbacks."
                ),
            })

    return violations


# -----------------------------------------------------------------------------------------------

_FLEX_LOGGER_ENV_CALL_RE = reCompile(r"""\bos\.(?:Getenv|LookupEnv)\s*\(\s*["']([^"']+)["']\s*\)""")
_FLEX_LOGGER_FORBIDDEN_LITERAL_RE = reCompile(
    r"""(?:\bSTRICT_LOGGER\b|\bDOCKER_ENV\b|\bBASTIEN_TLS_[A-Z0-9_]+\b|\bLOG_SERVER_PORT\b|\bNOTIF_SERVER_PORT\b|/var/log/fleet|["'](?:unknown-service|127\.0\.0\.1|127\.0\.0\.2|0\.0\.0\.0|0\.0\.1)["']|effectiveName\s*=\s*["']application["'])"""
)
_FLEX_LOGGER_PATHS_ALLOWED_ENVS = frozenset({"LOG_DIR"})


def audit_tier2_flexible_logger_dynamism_impl(
    *,
    file_path: pathPath,
    ext: str,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Enforces pure AppConfig dynamism inside Tier-2 flexible-logger (zero out-of-scope env vars or hardcoded fallbacks)."""
    violations: typeList[typeDict[str, typeAny]] = []
    if "flexible-logger" not in file_path.parts or ext != ".go":
        return violations

    fn = file_path.name
    if fn.endswith("_test.go") or "tests" in file_path.parts or "examples" in file_path.parts:
        return violations

    parts = file_path.parts
    fl_idx = parts.index("flexible-logger")
    rel_parts = parts[fl_idx + 1 :]
    is_paths_file = len(rel_parts) >= 3 and rel_parts[0] == "src" and rel_parts[1] == "helpers" and rel_parts[2] == "paths.go"

    in_block_comment = False
    for idx, line in enumerate(lines, 1):
        prev_line = lines[idx - 2] if idx >= 2 else ""
        if "safe:ignore" in line or "safe:ignore" in prev_line:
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
        code_part = reSub(r"(?<!:)//.*$", "", work)
        if not code_part.strip():
            continue

        env_match = reSearch(_FLEX_LOGGER_ENV_CALL_RE, code_part)
        if env_match:
            env_name = env_match.group(1)
            if not (is_paths_file and env_name in _FLEX_LOGGER_PATHS_ALLOWED_ENVS):
                violations.append({
                    "file": str(file_path),
                    "line": idx,
                    "rule": "FLEXIBLE_LOGGER_ENV_OR_FALLBACK_LEAK",
                    "message": (
                        f"Prohibited os.Getenv/LookupEnv({env_name!r}) inside Tier-2 flexible-logger. "
                        "Consume AppConfig/ProfileSpec directly (only LOG_DIR is permitted in src/helpers/paths.go)."
                    ),
                })
                continue

        lit_match = reSearch(_FLEX_LOGGER_FORBIDDEN_LITERAL_RE, code_part)
        if lit_match:
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "FLEXIBLE_LOGGER_ENV_OR_FALLBACK_LEAK",
                "message": (
                    f"Prohibited out-of-AppConfig env/fallback ({lit_match.group(0)}) inside Tier-2 flexible-logger. "
                    "Resolve paths, TLS, and endpoints dynamically through AppConfig/ProfileSpec."
                ),
            })

    return violations


# -----------------------------------------------------------------------------------------------

_UNILOG_GO_ENV_CALL_RE = reCompile(r"""\bos\.(?:Getenv|LookupEnv)\s*\(""")
_UNILOG_FORBIDDEN_FALLBACK_RE = reCompile(
    r"""(?:app_name\s*(?::\s*str\s*)?=\s*["'](?:python-app|cpp-app)["']|getattr\s*\(\s*cls\s*,\s*s\.upper\(\)\s*,\s*cls\.INFO\s*\)|\bUniLog_Config_Get_Safe\b)"""
)


def audit_tier2_universal_logger_dynamism_impl(
    *,
    file_path: pathPath,
    ext: str,
    filename: str,
    is_test_file: bool,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Enforces pure AppConfig dynamism and zero silent fallbacks inside Tier-2 universal-logger."""
    violations: typeList[typeDict[str, typeAny]] = []
    if is_test_file or "universal-logger" not in file_path.parts:
        return violations
    if ext not in (".go", ".py", ".rs", ".cpp", ".hpp", ".h", ".c"):
        return violations
    if filename == "parity-audit.py" or "scripts" in file_path.parts:
        return violations

    parts = file_path.parts
    ul_idx = parts.index("universal-logger")
    rel_parts = parts[ul_idx + 1 :]
    is_cgo_bridge = len(rel_parts) >= 2 and rel_parts[0] == "src" and rel_parts[1] == "cgo_bridge"
    is_sdk_prod = (
        (len(rel_parts) >= 1 and rel_parts[0] == "src")
        or (len(rel_parts) >= 3 and rel_parts[0] == "unilog" and rel_parts[1] == "python" and rel_parts[2] == "unilog")
        or (len(rel_parts) >= 3 and rel_parts[0] == "unilog" and rel_parts[1] == "rust" and rel_parts[2] == "src")
        or (len(rel_parts) >= 2 and rel_parts[0] == "unilog" and rel_parts[1] == "cpp")
    )
    if not is_sdk_prod:
        return violations

    in_block_comment = False
    for idx, line in enumerate(lines, 1):
        prev_line = lines[idx - 2] if idx >= 2 else ""
        if "safe:ignore" in line or "safe:ignore" in prev_line:
            continue

        work = line
        if ext != ".py":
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
        else:
            code_part = work.split("#", 1)[0]

        if not code_part.strip():
            continue

        if ext == ".go" and not is_cgo_bridge and reSearch(_UNILOG_GO_ENV_CALL_RE, code_part):
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "UNILOG_ENV_OR_FALLBACK_LEAK",
                "message": (
                    "Prohibited os.Getenv/LookupEnv outside src/cgo_bridge/ in Tier-2 universal-logger. "
                    "Consume validated AppConfig/BootstrapOptions instead of ad-hoc runtime env reads."
                ),
            })
            continue

        fb_match = reSearch(_UNILOG_FORBIDDEN_FALLBACK_RE, code_part)
        if fb_match:
            violations.append({
                "file": str(file_path),
                "line": idx,
                "rule": "UNILOG_ENV_OR_FALLBACK_LEAK",
                "message": (
                    f"Prohibited hardcoded fallback or removed unsafe export ({fb_match.group(0)}) in Tier-2 universal-logger. "
                    "Require explicit non-empty app_name, fail-fast canonical log levels, and UniLog_Config_GetInto."
                ),
            })

    return violations


# -----------------------------------------------------------------------------------------------

_ABS_PATH_VAR_PREFIXES = ("abs_", "full_", "resolved", "file_path", "target_file", "target_path")
_ABS_PATH_EXACT_NAMES = frozenset({"path", "p", "f", "abs_path", "full_path", "resolved"})


def _is_abs_path_name(name: str) -> bool:
    """Returns True when an identifier represents an absolute or unvalidated filesystem path."""
    lower = name.lower()
    return lower in _ABS_PATH_EXACT_NAMES or lower.startswith(_ABS_PATH_VAR_PREFIXES)


def _expr_looks_like_unvalidated_abs_path(expr: typeAny) -> bool:
    """Detects AST expressions that carry raw/absolute filesystem paths into relative path fields."""
    if isinstance(expr, astName):
        return _is_abs_path_name(expr.id)
    if isinstance(expr, astCall):
        if isinstance(expr.func, astName) and expr.func.id in ("str", "abspath", "realpath", "osPathAbspath", "osPathRealpath"):
            if expr.func.id != "str":
                return True
            return bool(expr.args) and _expr_looks_like_unvalidated_abs_path(expr.args[0])
        if isinstance(expr.func, astAttribute):
            if expr.func.attr in ("resolve", "abspath", "realpath"):
                return True
            if expr.func.attr in ("strip", "lstrip", "replace", "as_posix"):
                return _expr_looks_like_unvalidated_abs_path(expr.func.value)
    return False


def _expr_looks_like_chunk_abs_source_path(expr: typeAny) -> bool:
    """Detects explicit absolute paths, URLs, or .resolve()/abspath() calls assigned to ChunkMetadata.source_path."""
    if isinstance(expr, astConstant) and isinstance(expr.value, str):
        val = expr.value.strip()
        if not val:
            return False
        pw = pathPureWindowsPath(val)
        return (
            bool(pw.anchor)
            or "://" in val
            or ".." in pw.parts
        )
    if isinstance(expr, astName):
        lower = expr.id.lower()
        return lower.startswith(("abs_", "full_"))
    if isinstance(expr, astCall):
        if isinstance(expr.func, astName) and expr.func.id in ("abspath", "realpath", "osPathAbspath", "osPathRealpath"):
            return True
        if isinstance(expr.func, astName) and expr.func.id == "str" and expr.args:
            return _expr_looks_like_chunk_abs_source_path(expr.args[0])
        if isinstance(expr.func, astAttribute) and expr.func.attr in ("resolve", "abspath", "realpath"):
            return True
    return False


def _line_has_safe_ignore(*, lines: typeList[str], line_num: int) -> bool:
    """Checks whether line_num or the immediately preceding line carries a 'safe:ignore' annotation."""
    cur = lines[line_num - 1] if 1 <= line_num <= len(lines) else ""
    prev = lines[line_num - 2] if 2 <= line_num <= len(lines) else ""
    return "safe:ignore" in cur or "safe:ignore" in prev


def _is_os_sep_expr(expr: typeAny) -> bool:
    """Returns True when AST expr references os.sep, os.path.sep, or aliased osSep."""
    if isinstance(expr, astName):
        return expr.id in ("osSep", "osPathSep")
    if isinstance(expr, astAttribute) and expr.attr == "sep":
        if isinstance(expr.value, astName) and expr.value.id in ("os", "osPath"):
            return True
        if isinstance(expr.value, astAttribute) and expr.value.attr == "path":
            return True
    return False


def _is_local_path_expr(expr: typeAny) -> bool:
    """Returns True when AST expr explicitly constructs or transforms a local filesystem Path."""
    if isinstance(expr, astCall):
        if isinstance(expr.func, astName) and expr.func.id in (
            "Path",
            "pathPath",
            "pathlibPath",
            "osPathJoin",
            "osPathAbspath",
            "osPathDirname",
            "osPathRelpath",
            "osPathRealpath",
        ):
            return True
        if isinstance(expr.func, astAttribute) and expr.func.attr in (
            "resolve",
            "relative_to",
            "join",
            "abspath",
            "dirname",
            "relpath",
            "realpath",
        ):
            return True
    if isinstance(expr, astAttribute) and expr.attr == "parent":
        return True
    return False


def _is_str_of_local_path_expr(expr: typeAny) -> bool:
    """Returns True for str(<Path/os.path expr>) calls used to coerce a Path into string manipulation."""
    return (
        isinstance(expr, astCall)
        and isinstance(expr.func, astName)
        and expr.func.id == "str"
        and bool(expr.args)
        and _is_local_path_expr(expr.args[0])
    )


def _is_sys_path_mutation_call(node: typeAny) -> bool:
    """Returns True when node calls sys.path.insert/append or aliased sysPath.insert/append."""
    if not isinstance(node, astCall) or not isinstance(node.func, astAttribute):
        return False
    if node.func.attr not in ("insert", "append"):
        return False
    target = node.func.value
    if isinstance(target, astName) and target.id == "sysPath":
        return True
    if isinstance(target, astAttribute) and target.attr == "path" and isinstance(target.value, astName) and target.value.id == "sys":
        return True
    return False


def audit_top_level_sys_path_climbing_impl(
    *,
    file_path: pathPath,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Detects unconditional top-level sys.path mutations and upward .parents climbing loops."""
    violations: typeList[typeDict[str, typeAny]] = []
    try:
        tree = astParse(content)
    except SyntaxError:
        return violations

    for stmt in tree.body:
        if isinstance(stmt, astTry):
            continue
        if isinstance(stmt, astFor):
            iter_has_parents = any(
                isinstance(sub, astAttribute) and sub.attr == "parents"
                for sub in astWalk(stmt.iter)
            )
            if iter_has_parents:
                for sub in astWalk(stmt):
                    if _is_sys_path_mutation_call(sub):
                        ln = getattr(sub, "lineno", getattr(stmt, "lineno", 1))
                        if not _line_has_safe_ignore(lines=lines, line_num=ln):
                            violations.append({
                                "file": str(file_path),
                                "line": ln,
                                "rule": "LEGACY_PATH_CLIMBING",
                                "message": (
                                    "Unconditional upward .parents directory walk mutating sys.path detected. "
                                    "Rely on installed .venv dependencies and bootstrap_microservice(__file__, app_name=...)."
                                ),
                            })
                        break
            continue

        for sub in astWalk(stmt):
            if _is_sys_path_mutation_call(sub):
                ln = getattr(sub, "lineno", getattr(stmt, "lineno", 1))
                if not _line_has_safe_ignore(lines=lines, line_num=ln):
                    violations.append({
                        "file": str(file_path),
                        "line": ln,
                        "rule": "LEGACY_PATH_CLIMBING",
                        "message": (
                            "Top-level manual sys.path mutation detected. "
                            "Rely on installed .venv dependencies and bootstrap_microservice(__file__, app_name=...)."
                        ),
                    })
                break

    return violations


def audit_relative_source_path_safety_impl(
    *,
    file_path: pathPath,
    ext: str,
    content: str,
    lines: typeList[str],
) -> typeList[typeDict[str, typeAny]]:
    """Blocks silent relative_to() fallbacks, absolute ChunkMetadata.source_path leaks, and manual path separator normalization."""
    violations: typeList[typeDict[str, typeAny]] = []
    if ext != ".py":
        return violations

    try:
        tree = astParse(content)
    except SyntaxError:
        return violations

    for node in astWalk(tree):
        if isinstance(node, astTry):
            has_relative_to = any(
                isinstance(sub, astCall)
                and isinstance(sub.func, astAttribute)
                and sub.func.attr == "relative_to"
                for stmt in node.body
                for sub in astWalk(stmt)
            )
            if has_relative_to:
                for handler in node.handlers:
                    for h_stmt in handler.body:
                        if isinstance(h_stmt, astTry):
                            continue
                        targets: typeList[typeAny] = []
                        value_expr = None
                        if isinstance(h_stmt, astAssign):
                            targets = list(h_stmt.targets)
                            value_expr = h_stmt.value
                        elif isinstance(h_stmt, astAnnAssign):
                            targets = [h_stmt.target]
                            value_expr = h_stmt.value
                        if value_expr is None:
                            continue
                        for tgt in targets:
                            if isinstance(tgt, astName):
                                t_low = tgt.id.lower()
                                if (t_low.startswith("rel") or t_low == "source_path") and _expr_looks_like_unvalidated_abs_path(value_expr):
                                    ln = getattr(h_stmt, "lineno", 1)
                                    if not _line_has_safe_ignore(lines=lines, line_num=ln):
                                        violations.append({
                                            "file": str(file_path),
                                            "line": ln,
                                            "rule": "SILENT_ABSOLUTE_PATH_FALLBACK",
                                            "message": (
                                                f"Silent fallback assigns unvalidated/absolute path to '{tgt.id}' after relative_to() ValueError. "
                                                "Use case-canonical inode-verified relative resolution (resolve_relative_to_root) and reject or skip paths outside workspace root."
                                            ),
                                        })

        if isinstance(node, astCall):
            callee = node.func.id if isinstance(node.func, astName) else (
                node.func.attr if isinstance(node.func, astAttribute) else ""
            )
            if callee in ("ChunkMetadata", "MChunkMetadata"):
                for kw in node.keywords:
                    if kw.arg == "source_path" and _expr_looks_like_chunk_abs_source_path(kw.value):
                        ln = getattr(kw, "lineno", getattr(node, "lineno", 1))
                        if not _line_has_safe_ignore(lines=lines, line_num=ln):
                            violations.append({
                                "file": str(file_path),
                                "line": ln,
                                "rule": "ABSOLUTE_CHUNK_SOURCE_PATH",
                                "message": (
                                    f"{callee}(source_path=...) receives an absolute path, URL, or unrelative resolved path. "
                                    "ChunkMetadata.source_path MUST be strictly workspace-relative."
                                ),
                            })

            if isinstance(node.func, astAttribute):
                attr_name = node.func.attr
                ln = getattr(node, "lineno", 1)
                if attr_name == "replace" and len(node.args) >= 2:
                    arg0, arg1 = node.args[0], node.args[1]
                    is_slash_swap = (
                        isinstance(arg0, astConstant)
                        and isinstance(arg1, astConstant)
                        and isinstance(arg0.value, str)
                        and isinstance(arg1.value, str)
                        and ((arg0.value == "\\" and arg1.value == "/") or (arg0.value == "/" and arg1.value == "\\"))
                    )
                    is_sep_replace = _is_os_sep_expr(arg0) or _is_os_sep_expr(arg1)
                    if (is_slash_swap or is_sep_replace) and not _line_has_safe_ignore(lines=lines, line_num=ln):
                        violations.append({
                            "file": str(file_path),
                            "line": ln,
                            "rule": "PYTHON_MANUAL_PATH_SEPARATOR_NORMALIZATION",
                            "message": (
                                "Manual filesystem path separator replacement detected (.replace('\\\\', '/') or os.sep). "
                                "Use pathlib.Path.as_posix() for local paths or pathlib.PureWindowsPath(...).as_posix() for cross-OS strings."
                            ),
                        })
                elif attr_name in ("split", "rsplit") and len(node.args) >= 1:
                    arg0 = node.args[0]
                    is_backslash_split = isinstance(arg0, astConstant) and arg0.value == "\\"
                    is_sep_split = _is_os_sep_expr(arg0)
                    is_path_str_slash_split = (
                        isinstance(arg0, astConstant)
                        and arg0.value == "/"
                        and _is_str_of_local_path_expr(node.func.value)
                    )
                    if (is_backslash_split or is_sep_split or is_path_str_slash_split) and not _line_has_safe_ignore(lines=lines, line_num=ln):
                        violations.append({
                            "file": str(file_path),
                            "line": ln,
                            "rule": "PYTHON_MANUAL_PATH_SEPARATOR_NORMALIZATION",
                            "message": (
                                "Manual filesystem path splitting on separator detected. "
                                "Use pathlib.Path.parts or pathlib.PureWindowsPath.parts instead."
                            ),
                        })

        if isinstance(node, astBinOp) and isinstance(node.op, astAdd):
            ln = getattr(node, "lineno", 1)
            is_sep_concat = _is_os_sep_expr(node.left) or _is_os_sep_expr(node.right)
            is_path_str_concat = (
                _is_str_of_local_path_expr(node.left)
                and isinstance(node.right, astConstant)
                and isinstance(node.right.value, str)
                and node.right.value.startswith(("/", "\\"))
                and "://" not in node.right.value
            )
            if (is_sep_concat or is_path_str_concat) and not _line_has_safe_ignore(lines=lines, line_num=ln):
                violations.append({
                    "file": str(file_path),
                    "line": ln,
                    "rule": "PYTHON_MANUAL_PATH_SEPARATOR_NORMALIZATION",
                    "message": (
                        "Manual filesystem path string concatenation with os.sep or slash literal detected. "
                        "Use pathlib.Path / operator instead."
                    ),
                })

        if isinstance(node, astJoinedStr):
            for part in node.values:
                if isinstance(part, astFormattedValue) and _is_os_sep_expr(part.value):
                    ln = getattr(part, "lineno", getattr(node, "lineno", 1))
                    if not _line_has_safe_ignore(lines=lines, line_num=ln):
                        violations.append({
                            "file": str(file_path),
                            "line": ln,
                            "rule": "PYTHON_MANUAL_PATH_SEPARATOR_NORMALIZATION",
                            "message": (
                                "Manual f-string path joining with os.sep detected. "
                                "Use pathlib.Path / operator instead."
                            ),
                        })
                    break

        if isinstance(node, astDict):
            for k_node, v_node in zip(node.keys, node.values):
                if isinstance(k_node, astConstant) and k_node.value == "source_path":
                    if _expr_looks_like_chunk_abs_source_path(v_node):
                        ln = getattr(k_node, "lineno", getattr(node, "lineno", 1))
                        if not _line_has_safe_ignore(lines=lines, line_num=ln):
                            violations.append({
                                "file": str(file_path),
                                "line": ln,
                                "rule": "ABSOLUTE_CHUNK_SOURCE_PATH",
                                "message": (
                                    "Metadata dict key 'source_path' receives an absolute path, URL, or unrelative resolved path. "
                                    "Always normalize via workspace-relative resolution."
                                ),
                            })

    return violations
