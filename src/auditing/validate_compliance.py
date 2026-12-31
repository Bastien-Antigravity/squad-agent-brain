#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Mechanical Code Compliance and Architectural Invariant Auditor.
Scans source code files across the Bastien-Antigravity fleet to verify strict adherence to:
  1. Triple-Block Header Standard (ESSENTIAL PROCESS, DATA FLOW, KEY PARAMETERS)
  2. Section Divider Standard (// --------- or # ---------)
  3. Dynamic Port Invariant (No hardcoded canonical ports in production code)
  4. Production Cleanliness Invariant (No test mocks, EnsureSafeLogger, or nil fallbacks in bin source)
  5. Dynamic Host Invariant (No hardcoded 127.0.0.1 / localhost in capability connection logic)
  6. Ecosystem Tooling Invariant (Entrypoints must use BootstrapService / bootstrap_microservice)
  7. Observability Invariant (Zero bare print/println in production code)
  8. Path Sovereignty Invariant (Zero legacy manual sys.path climbing)
  9. SSoT Configuration Invariant (No direct parsing of standalone.yaml)
  10. Dynamic Versioning Invariant (No manual directory loops for VERSION.txt)
  11. Platform Schema SSoT Invariant (logger.capnp & notifier.capnp exclusively in microservice-toolbox; no legacy local schema imports)
  12. Polyglot Local-First Workspace Resolution (Zero local filesystem path overrides in go.mod, Cargo.toml, pyproject.toml, requirements*.txt, or CMakeLists.txt)
  13. Secret Invariant (Encrypted parameters, tokens, and passwords must never be logged in plaintext)

DATA FLOW:
1. Receives file path or directory path (or reads git staged files).
2. Identifies file language (Go, Python, Rust, C++) or manifest (go.mod, Cargo.toml, pyproject.toml, requirements*.txt, CMakeLists.txt).
3. Evaluates compliance checks based on file type and production vs test status.
4. Generates structured violation reports with line numbers and corrective guidance.
5. Returns exit status (0 = COMPLIANT, 1 = VIOLATIONS_DETECTED) and diagnostic report.

KEY PARAMETERS:
- target_path: Path to a file or directory in the workspace.
- strict_headers: If True, requires all 3 header sections in all non-test source files.
"""

from json import dumps as jsonDumps
from os import environ as osEnviron, walk as osWalk
from pathlib import Path
from re import (
    IGNORECASE as reIgnoreCase,
    MULTILINE as reMultiline,
    compile as reCompile,
    search as reSearch,
    split as reSplit,
    sub as reSub,
)
from shutil import which as shutilWhich
from subprocess import run as subprocessRun
from sys import exit as sysExit, path as sysPath
from typing import (
    Any as typeAny,
    Dict as typeDict,
    List as typeList,
    Optional as typeOptional,
)

_SQUAD_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _SQUAD_ROOT not in sysPath:
    sysPath.insert(0, _SQUAD_ROOT)

try:
    from src.auditing.compliance import (
        CANONICAL_PORTS,
        EXCLUDED_DIRS,
        PLATFORM_EXCLUSIVE_MODULES,
        PLATFORM_EXCLUSIVE_OS_SYMBOLS,
        _FALLBACK_BASE_PORTS,
        audit_cargo_toml_impl,
        audit_cmake_lists_impl,
        audit_cross_os_top_level_imports_impl,
        audit_dependabot_impl,
        audit_dockerfile_impl,
        audit_dockerenv_prohibited_impl,
        audit_github_workflow_impl,
        audit_go_mod_impl,
        audit_python_imports_impl,
        audit_python_manifest_impl,
        audit_relative_source_path_safety_impl,
        audit_tier0_pure_config_impl,
        audit_tier1_distconf_dynamism_impl,
        audit_tier2_flexible_logger_dynamism_impl,
        audit_tier2_toolbox_dynamism_impl,
        audit_tier2_universal_logger_dynamism_impl,
        audit_toolbox_bypass_impl,
        audit_top_level_sys_path_climbing_impl,
        audit_unit_test_isolation_impl,
        fix_go_mod_impl,
        is_external_local_path,
        load_canonical_ports_from_ssot,
    )
except ImportError:
    _AUDITING_DIR = str(Path(__file__).resolve().parent)
    if _AUDITING_DIR not in sysPath:
        sysPath.insert(0, _AUDITING_DIR)
    from compliance import (
        CANONICAL_PORTS,
        EXCLUDED_DIRS,
        PLATFORM_EXCLUSIVE_MODULES,
        PLATFORM_EXCLUSIVE_OS_SYMBOLS,
        _FALLBACK_BASE_PORTS,
        audit_cargo_toml_impl,
        audit_cmake_lists_impl,
        audit_cross_os_top_level_imports_impl,
        audit_dependabot_impl,
        audit_dockerfile_impl,
        audit_dockerenv_prohibited_impl,
        audit_github_workflow_impl,
        audit_go_mod_impl,
        audit_python_imports_impl,
        audit_python_manifest_impl,
        audit_relative_source_path_safety_impl,
        audit_tier0_pure_config_impl,
        audit_tier1_distconf_dynamism_impl,
        audit_tier2_flexible_logger_dynamism_impl,
        audit_tier2_toolbox_dynamism_impl,
        audit_tier2_universal_logger_dynamism_impl,
        audit_toolbox_bypass_impl,
        audit_top_level_sys_path_climbing_impl,
        audit_unit_test_isolation_impl,
        fix_go_mod_impl,
        is_external_local_path,
        load_canonical_ports_from_ssot,
    )

# -----------------------------------------------------------------------------

class ComplianceAuditor:
    """Mechanical compliance scanner for code files."""

    def __init__(self, workspace_root: typeOptional[Path] = None):
        if workspace_root:
            self.workspace_root = workspace_root
        else:
            resolved_here = Path(__file__).resolve()
            found_ws = None
            for parent in resolved_here.parents:
                if (parent / "AGENTS.md").is_file() and (parent / "docker-deployment").is_dir():
                    found_ws = parent
                    break
            if found_ws is not None:
                self.workspace_root = found_ws
            elif len(resolved_here.parents) > 4:
                self.workspace_root = resolved_here.parents[4]
            else:
                self.workspace_root = resolved_here.parents[-1]

    # -----------------------------------------------------------------------------------------------

    def audit_python_imports(self, file_path: Path, content: typeOptional[str] = None) -> typeList[typeDict[str, typeAny]]:
        """Audits a Python source file for Bastien Granular Functional Imports and camelCase aliasing."""
        return audit_python_imports_impl(file_path, content=content)

    # -----------------------------------------------------------------------------

    def _audit_dockerenv_prohibited(
        self,
        *,
        file_path: Path,
        ext: str,
        content: str,
        lines: typeList[str],
    ) -> typeList[typeDict[str, typeAny]]:
        """Flags literal '/.dockerenv' references outside comments and docstrings."""
        return audit_dockerenv_prohibited_impl(file_path=file_path, ext=ext, content=content, lines=lines)

    # -----------------------------------------------------------------------------------------------

    def _audit_cross_os_top_level_imports(
        self,
        *,
        file_path: Path,
        content: str,
    ) -> typeList[typeDict[str, typeAny]]:
        """Bans platform-exclusive stdlib imports at module top-level (tree.body)."""
        return audit_cross_os_top_level_imports_impl(file_path=file_path, content=content)

    # -----------------------------------------------------------------------------

    def _audit_go_mod(
        self,
        *,
        file_path: Path,
        content: str,
        lines: typeList[str],
    ) -> typeList[typeDict[str, typeAny]]:
        """Audits a go.mod file for local filesystem replace directives."""
        return audit_go_mod_impl(file_path=file_path, content=content, lines=lines)

    # -----------------------------------------------------------------------------------------------

    @staticmethod
    def _is_external_local_path(dep_path: str) -> bool:
        """Returns True if a manifest path escapes the repository root or uses an absolute/Windows path."""
        return is_external_local_path(dep_path)

    # -----------------------------------------------------------------------------------------------

    def audit_cargo_toml(self, file_path: Path) -> typeList[typeDict[str, typeAny]]:
        """Audits a Cargo.toml file for local filesystem path dependencies."""
        return audit_cargo_toml_impl(file_path)

    # -----------------------------------------------------------------------------------------------

    def audit_python_manifest(self, file_path: Path) -> typeList[typeDict[str, typeAny]]:
        """Audits pyproject.toml and requirements*.txt manifests for local filesystem dependency paths."""
        return audit_python_manifest_impl(file_path)

    # -----------------------------------------------------------------------------------------------

    def audit_cmake_lists(self, file_path: Path) -> typeList[typeDict[str, typeAny]]:
        """Audits a service CMakeLists.txt for local path pollution."""
        return audit_cmake_lists_impl(file_path)

    # -----------------------------------------------------------------------------------------------

    def audit_dockerfile(self, file_path: Path) -> typeList[typeDict[str, typeAny]]:
        """Audits a Dockerfile for runtime pinning, OCI labels, and go.work initialization."""
        return audit_dockerfile_impl(file_path)

    # -----------------------------------------------------------------------------------------------

    def audit_github_workflow(self, file_path: Path) -> typeList[typeDict[str, typeAny]]:
        """Audits .github/workflows/*.yml files for governance headers and master workflow delegation."""
        return audit_github_workflow_impl(file_path)

    # -----------------------------------------------------------------------------------------------

    def audit_dependabot(self, file_path: Path) -> typeList[typeDict[str, typeAny]]:
        """Audits .github/dependabot.yml files for governance headers and coordinated gomod ignore rules."""
        return audit_dependabot_impl(file_path)

    # -----------------------------------------------------------------------------------------------

    def _audit_unit_test_isolation(
        self,
        *,
        file_path: Path,
        ext: str,
        content: str,
        lines: typeList[str],
    ) -> typeList[typeDict[str, typeAny]]:
        """Audits unit test files outside sandbox-testing for single-repo CI self-containment."""
        return audit_unit_test_isolation_impl(file_path=file_path, ext=ext, content=content, lines=lines)

    # -----------------------------------------------------------------------------------------------

    def fix_go_mod(self, file_path: Path) -> bool:
        """Safely strips local filesystem replace directives from go.mod."""
        return fix_go_mod_impl(file_path)

    # -----------------------------------------------------------------------------

    def audit_file(self, file_path: Path, strict_imports: bool = False, strict_lean: bool = False) -> typeList[typeDict[str, typeAny]]:
        """Audits a single source file and returns a list of detected violations."""
        violations = []
        if not file_path.is_file():
            return violations

        ext = file_path.suffix.lower()
        filename = file_path.name
        is_python_manifest = filename == "pyproject.toml" or (filename.startswith("requirements") and filename.endswith(".txt"))
        is_dockerfile = filename == "Dockerfile" or filename.startswith("Dockerfile.")
        is_gh_workflow = ext in (".yml", ".yaml") and ".github" in file_path.parts and "workflows" in file_path.parts
        is_dependabot = (
            ext in (".yml", ".yaml")
            and filename in ("dependabot.yml", "dependabot.yaml")
            and (".github" in file_path.parts or "04-Templates" in file_path.parts)
        )
        if (
            ext not in (".go", ".py", ".rs", ".cpp", ".c", ".h", ".hpp", ".sh", ".capnp", ".js")
            and filename != "go.mod"
            and not filename.endswith(".mod")
            and filename != "Cargo.toml"
            and filename != "CMakeLists.txt"
            and not is_python_manifest
            and not is_dockerfile
            and not is_gh_workflow
            and not is_dependabot
        ):
            return violations

        if is_dockerfile:
            return self.audit_dockerfile(file_path)

        if is_gh_workflow:
            return self.audit_github_workflow(file_path)

        if is_dependabot:
            return self.audit_dependabot(file_path)

        # Rule PlatformSchemaSSoT: logger.capnp and notifier.capnp must live exclusively in microservice-toolbox
        if ext == ".capnp":
            if filename in ("logger.capnp", "notifier.capnp") and "microservice-toolbox" not in file_path.parts:
                violations.append({
                    "file": str(file_path),
                    "line": 1,
                    "rule": "DUPLICATE_PLATFORM_SCHEMA",
                    "message": (
                        f"Duplicate platform schema '{filename}' detected outside microservice-toolbox. "
                        f"Platform schemas (logger.capnp, notifier.capnp) must reside exclusively in "
                        f"microservice-toolbox (go/pkg/schemas/{{logger,notifier}} and schemas/platform/)."
                    ),
                })
            return violations

        is_test_file = (
            filename.endswith("_test.go") or
            filename.startswith("test_") or
            filename.endswith("_test.py") or
            filename.endswith(".test.js") or
            "tests" in file_path.parts or
            "test" in file_path.parts or
            "examples" in file_path.parts or
            "integration" in file_path.parts
        )
        is_generated = (
            filename.endswith(".pb.go") or
            filename.endswith(".capnp.go") or
            filename.endswith("_pb2.py") or
            filename.endswith("_pb2_grpc.py") or
            "_gen.go" in filename or
            filename in (
                "build.rs",
                "json.hpp",
                "libunilog.h",
                "libdistconf.h",
                "libnotif.h",
                "libsafesocket.h",
                "libsafe_socket.h",
                "safe_socket.h",
            ) or
            "schemas" in file_path.parts
        )

        is_compliance_rule_module = "auditing" in file_path.parts and "compliance" in file_path.parts
        if is_generated or filename == "validate_compliance.py" or is_compliance_rule_module:
            return violations

        is_library_repo = any(lib in file_path.parts for lib in ("microservice-toolbox", "distributed-config", "safe-socket", "universal-logger", "flexible-logger"))
        is_host_orchestrator_repo = "docker-deployment" in file_path.parts

        try:
            content = file_path.read_text(encoding="utf-8", errors="ignore")
        except Exception as e:
            violations.append({
                "file": str(file_path),
                "line": 0,
                "rule": "FILE_READ_ERROR",
                "message": f"Unable to read file: {e}"
            })
            return violations

        lines = content.splitlines()
        total_lines = len(lines)

        # Rule GoMod: Check for local replace directives in go.mod files
        if filename == "go.mod" or filename.endswith(".mod"):
            return self._audit_go_mod(file_path=file_path, content=content, lines=lines)

        # Rule CargoToml: Check for local path dependencies in Cargo.toml files
        if filename == "Cargo.toml":
            return self.audit_cargo_toml(file_path)

        # Rule PythonManifest: Check for local path dependencies in pyproject.toml / requirements*.txt
        if is_python_manifest:
            return self.audit_python_manifest(file_path)

        # Rule CMakeLists: Check for local path pollution in service CMakeLists.txt
        if filename == "CMakeLists.txt":
            return self.audit_cmake_lists(file_path)

        # Rule TestIsolation: Unit tests outside sandbox-testing must be self-contained in single-repo CI
        if is_test_file:
            violations.extend(
                self._audit_unit_test_isolation(
                    file_path=file_path,
                    ext=ext,
                    content=content,
                    lines=lines,
                )
            )
            if ext == ".js":
                return violations
        elif ext == ".js":
            return violations

        # Rule A: /.dockerenv is strictly prohibited in non-test source files
        if not is_test_file:
            violations.extend(
                self._audit_dockerenv_prohibited(
                    file_path=file_path,
                    ext=ext,
                    content=content,
                    lines=lines,
                )
            )

        if ext == ".sh":
            return violations

        # Rule B: Platform-exclusive stdlib imports banned at module top-level in Python
        if ext == ".py" and not is_test_file:
            violations.extend(
                self._audit_cross_os_top_level_imports(
                    file_path=file_path,
                    content=content,
                )
            )

        # 0. Shebang and Encoding Check (Non-test Python files excluding __init__.py and stdlib host orchestrator)
        if ext == ".py" and not is_test_file and not is_host_orchestrator_repo and filename != "__init__.py":
            has_shebang = len(lines) >= 1 and lines[0].strip().startswith("#!/usr/bin/env python")
            has_encoding = len(lines) >= 2 and "coding:" in lines[1].strip()
            if not (has_shebang and has_encoding):
                violations.append({
                    "file": str(file_path),
                    "line": 1,
                    "rule": "SHEBANG_AND_ENCODING_MISSING",
                    "message": "Python file must start with '#!/usr/bin/env python' on line 1 and '# coding:utf-8' on line 2."
                })

        # 0b. Unbootstrapped Entrypoint Check (Go and Python binaries)
        is_cgo_or_mock_entrypoint = (
            any(p.startswith("lib") for p in file_path.parts) or
            "04-Mock-Provider" in file_path.parts or
            'import "C"' in content
        )
        if not is_test_file and not is_library_repo and not is_host_orchestrator_repo and not is_cgo_or_mock_entrypoint:
            if filename == "main.go":
                has_bootstrap = any("BootstrapService" in l and not l.strip().startswith("//") for l in lines)
                if not has_bootstrap:
                    violations.append({
                        "file": str(file_path),
                        "line": 1,
                        "rule": "UNBOOTSTRAPPED_ENTRYPOINT",
                        "message": "Go entrypoint main.go must initialize via toolbox_bootstrap.BootstrapService(\"service-name\", ...)."
                    })
            elif filename in ("main.py", "app.py"):
                has_bootstrap = any(
                    (
                        "init_microservice" in l
                        or "toolboxInitMicroservice" in l
                        or "bootstrap_microservice" in l
                        or "src.bootstrap" in l
                    )
                    and not l.strip().startswith("#")
                    for l in lines
                ) or "src/bootstrap" in str(file_path)
                if not has_bootstrap:
                    violations.append({
                        "file": str(file_path),
                        "line": 1,
                        "rule": "UNBOOTSTRAPPED_ENTRYPOINT",
                        "message": "Python entrypoint must invoke init_microservice(...) / bootstrap_microservice(__file__, ...) from microservice_toolbox."
                    })
            elif filename == "main.rs":
                has_bootstrap = any("microservice_toolbox" in l and not l.strip().startswith("//") for l in lines)
                if not has_bootstrap:
                    violations.append({
                        "file": str(file_path),
                        "line": 1,
                        "rule": "UNBOOTSTRAPPED_ENTRYPOINT",
                        "message": "Rust entrypoint src/main.rs must initialize via microservice_toolbox::config::load_config(...)."
                    })
            elif filename == "main.cpp":
                has_bootstrap = any("microservice_toolbox" in l and not l.strip().startswith("//") for l in lines)
                if not has_bootstrap:
                    violations.append({
                        "file": str(file_path),
                        "line": 1,
                        "rule": "UNBOOTSTRAPPED_ENTRYPOINT",
                        "message": "C++ entrypoint src/main.cpp must initialize via microservice_toolbox::config::LoadConfig(...)."
                    })

        # 1. Triple-Block Header Check (Non-test files with > 15 lines)
        if not is_test_file and not is_host_orchestrator_repo and total_lines > 15 and filename not in ("__init__.py", "main.go"):
            header_sample = "\n".join(lines[:45])
            has_essential = "ESSENTIAL PROCESS" in header_sample
            has_data_flow = "DATA FLOW" in header_sample
            has_key_params = "KEY PARAMETERS" in header_sample

            missing_sections = []
            if not has_essential:
                missing_sections.append("ESSENTIAL PROCESS")
            if not has_data_flow:
                missing_sections.append("DATA FLOW")
            if not has_key_params:
                missing_sections.append("KEY PARAMETERS")

            if missing_sections:
                violations.append({
                    "file": str(file_path),
                    "line": 1,
                    "rule": "TRIPLE_BLOCK_HEADER_MISSING",
                    "message": f"Missing Triple-Block header sections: {', '.join(missing_sections)}"
                })

        # 2. Section Divider Check (Non-test files with > 50 lines)
        if not is_test_file and not is_host_orchestrator_repo and total_lines > 50 and filename != "__init__.py":
            divider_pattern = reCompile(r'(//|#)\s*[-=]{25,}')
            has_divider = any(divider_pattern.search(l) for l in lines)
            if not has_divider:
                violations.append({
                    "file": str(file_path),
                    "line": 1,
                    "rule": "SECTION_DIVIDERS_MISSING",
                    "message": "File lacks standard section dividers (// ----------------- or # -----------------)"
                })

        # Line-by-line checks
        in_rust_cfg_test = False
        for idx, line in enumerate(lines, 1):
            stripped = line.strip()
            if ext == ".rs" and stripped.startswith("#[cfg(test)]"):
                in_rust_cfg_test = True
            line_is_test = is_test_file or in_rust_cfg_test
            # Skip pure comment lines for code checks
            if stripped.startswith("//") or stripped.startswith("#") or stripped.startswith("*"):
                continue

            # 2b. Platform Schema SSoT Invariant: Ban legacy local schema imports/embeds in non-test code
            if not line_is_test and ext in (".go", ".rs", ".py"):
                if ext == ".py":
                    code_part = reSplit(r"(?:^|\s)#", line, maxsplit=1)[0]
                else:
                    code_part = reSub(r"(?<!:)//.*$", "", line)
                legacy_schema_patterns = (
                    "github.com/Bastien-Antigravity/flexible-logger/src/schemas/capnp",
                    "github.com/Bastien-Antigravity/notif-server/src/schemas/capnp",
                    'include_str!("../schema/capnp/logger.capnp")',
                    'include_str!("../schema/capnp/notifier.capnp")',
                )
                if any(pat in code_part for pat in legacy_schema_patterns):
                    violations.append({
                        "file": str(file_path),
                        "line": idx,
                        "rule": "LEGACY_LOCAL_SCHEMA_IMPORT",
                        "message": (
                            "Legacy local platform schema import/embed detected. "
                            "Import the canonical SSoT from microservice-toolbox/go/pkg/schemas/{logger,notifier} "
                            "or microservice_toolbox::contracts::{LOGGER_CAPNP_SCHEMA, NOTIFIER_CAPNP_SCHEMA}."
                        ),
                    })

            # 3. Dynamic Port Invariant: Flag hardcoded canonical ports in production code
            if not line_is_test and not is_host_orchestrator_repo:
                for port_num, port_desc in CANONICAL_PORTS.items():
                    # Look for :port", :port/, or "port" string literals in networking contexts
                    port_patterns = [
                        f':{port_num}"',
                        f":{port_num}'",
                        f":{port_num}/",
                        f'"{port_num}"',
                        f"'{port_num}'",
                    ]
                    for pat in port_patterns:
                        if pat in line:
                            # Avoid false positives in config loading keys or comments
                            if not any(k in line.lower() for k in ("getlistenaddr", "getgrpc", "getrest", "capability", "capabilities", "port_map", "defaultport", "default_port")):
                                violations.append({
                                    "file": str(file_path),
                                    "line": idx,
                                    "rule": "HARDCODED_PORT",
                                    "message": f"Hardcoded canonical port {port_num} ({port_desc}) detected. Use appConfig.Get*Addr dynamic accessor instead."
                                })
                                break

            # 4. Production Cleanliness Invariant: No test mocks or nil fallbacks in non-test microservice files
            if not line_is_test and not is_library_repo:
                if "EnsureSafeLogger" in line:
                    violations.append({
                        "file": str(file_path),
                        "line": idx,
                        "rule": "PRODUCTION_MOCK_POLLUTION",
                        "message": "EnsureSafeLogger is an anti-pattern in microservice production code. Standard runtime guarantees non-nil logger via bootstrapper."
                    })
                if "decrypt == nil" in line:
                    violations.append({
                        "file": str(file_path),
                        "line": idx,
                        "rule": "PRODUCTION_MOCK_POLLUTION",
                        "message": "Fallback 'decrypt == nil' detected in production code. Standard runtime guarantees non-nil decrypt function via appConfig."
                    })

            if not line_is_test:
                if ext == ".go" and (stripped == 'import "testing"' or stripped == '"testing"'):
                    violations.append({
                        "file": str(file_path),
                        "line": idx,
                        "rule": "TEST_IMPORT_IN_PRODUCTION",
                        "message": "Direct import of 'testing' framework in non-test Go file. Must be in *_test.go only."
                    })
                if ext == ".py" and (stripped.startswith("import pytest") or stripped.startswith("from pytest")):
                    violations.append({
                        "file": str(file_path),
                        "line": idx,
                        "rule": "TEST_IMPORT_IN_PRODUCTION",
                        "message": "Direct import of 'pytest' in non-test Python file. Must be in test_*.py only."
                    })

                # 5. Observability Invariant: No bare print/println in production code
                cli_presenters = {
                    "start_squad.py", "scaffold_microservice.py", "mission_help.py",
                    "switch_mode.py", "install_git_hooks.py", "fleet_commander.py",
                    "fleet_version.py", "preflight_check.py", "joint_audit_purger.py",
                    "audit_ports.py", "ensure_frontmatter.py", "hardening_yaml.py",
                    "improved_transformer.py", "debloat_audit.py", "audit_secret_leakage.py",
                    "archive.py", "terminal_ui.rs"
                }
                allow_print = (
                    is_library_repo or
                    filename in cli_presenters or
                    "docker-deployment" in file_path.parts or
                    "04-Mock-Provider" in file_path.parts or
                    any(marker in content[:1200] for marker in ("# cli:allow-print", "// cli:allow-print", "/* cli:allow-print */"))
                )
                if not allow_print:
                    if ext == ".go":
                        if any(p in stripped for p in ("fmt.Println(", "fmt.Printf(", "fmt.Print(", "log.Println(", "log.Printf(", "log.Print(")):
                            if not any(k in stripped for k in ("//", "/*")):
                                violations.append({
                                    "file": str(file_path),
                                    "line": idx,
                                    "rule": "BARE_PRINT_PRODUCTION",
                                    "message": "Bare fmt/log print detected in production Go code. Output must route via universal-logger / Logger.<Level>(...)."
                                })
                        if any(p in stripped for p in ("log.Fatal(", "log.Fatalf(", "log.Fatalln(", "log.Panic(", "log.Panicf(", "log.Panicln(")):
                            if not any(k in stripped for k in ("//", "/*")):
                                violations.append({
                                    "file": str(file_path),
                                    "line": idx,
                                    "rule": "NON_CANONICAL_LOG_CALL",
                                    "message": "Raw stdlib log.Fatal/log.Panic detected in production Go code. Log via Logger.Critical(...) and exit/return cleanly."
                                })
                    elif ext == ".rs":
                        if any(p in stripped for p in ("println!(", "eprintln!(")):
                            violations.append({
                                "file": str(file_path),
                                "line": idx,
                                "rule": "BARE_PRINT_PRODUCTION",
                                "message": "Bare println!/eprintln! detected in production Rust code. Output must route via universal-logger / tracing."
                            })
                    elif ext == ".py":
                        if reSearch(r'(?<![a-zA-Z0-9_])print\s*\(', stripped):
                            violations.append({
                                "file": str(file_path),
                                "line": idx,
                                "rule": "BARE_PRINT_PRODUCTION",
                                "message": "Bare print() detected in production Python code. Output must route via UniLog (from universal_logger / microservice_toolbox)."
                            })

                # 5b. Canonical Log Level Invariant: Ban non-canonical level strings (WARN, CRIT, TRACE, FATAL, PANIC, NOTICE, ALERT, EMERG)
                if ext in (".go", ".py", ".rs", ".cpp"):
                    non_canonical_match = reSearch(
                        r"""(?:SetLevel|ParseLevel|SendAlert|send_alert|send_alert_sync|initial_level|InitialLogLevel)\s*\(\s*["'](WARN|CRIT|TRACE|FATAL|PANIC|NOTICE|ALERT|EMERG)["']""",
                        line,
                    )
                    if non_canonical_match:
                        bad_lvl = non_canonical_match.group(1)
                        violations.append({
                            "file": str(file_path),
                            "line": idx,
                            "rule": "NON_CANONICAL_LOG_LEVEL",
                            "message": (
                                f"Non-canonical log level '{bad_lvl}' detected. "
                                f"Only the 12 flexible-logger levels exist (NOTSET, DEBUG, STREAM, INFO, LOGON, LOGOUT, TRADE, SCHEDULE, REPORT, WARNING, ERROR, CRITICAL)."
                            ),
                        })

                # 6. Legacy Path Climbing Invariant: No manual sys.path manipulation in service code
                if not is_library_repo and not is_host_orchestrator_repo and ext == ".py" and filename not in ("bootstrap.py", "validate_compliance.py"):
                    if any(p in line for p in ("sys.path.insert(0, str(_src_dir))", "sys.path.insert(0, str(_project_dir))", "_src_dir = _self_dir.parent", "_self_dir = Path(__file__).resolve().parent")):
                        violations.append({
                            "file": str(file_path),
                            "line": idx,
                            "rule": "LEGACY_PATH_CLIMBING",
                            "message": "Legacy manual path climbing detected. Use bootstrap_microservice(__file__, app_name=...) from microservice_toolbox instead."
                        })

                # 7. SSoT Configuration Invariant: No direct YAML parsing of standalone.yaml
                if not is_library_repo and not is_host_orchestrator_repo and ("standalone.yaml" in line or "native.yaml" in line):
                    if any(p in line for p in ("yaml.safe_load", "yaml.load", "yamlSafeLoad", "yamlLoad", "yaml.Unmarshal")):
                        violations.append({
                            "file": str(file_path),
                            "line": idx,
                            "rule": "DIRECT_YAML_PARSE",
                            "message": "Direct YAML parsing of standalone.yaml / native.yaml detected. Configuration must be loaded via microservice-toolbox / distributed-config."
                        })

                # 8. Dynamic Versioning Invariant: No ad-hoc directory crawling for VERSION.txt
                is_toolbox_version_ssot = "microservice-toolbox" in file_path.parts and "version" in file_path.parts
                if not is_toolbox_version_ssot and not is_host_orchestrator_repo and filename not in ("fleet_version.py", "preflight_check.py"):
                    if "VERSION.txt" in line and any(p in line for p in ("while ", "parents", "[]string", '.parent / "VERSION.txt"')):
                        violations.append({
                            "file": str(file_path),
                            "line": idx,
                            "rule": "HARDCODED_VERSION_TRAVERSAL",
                            "message": "Ad-hoc directory traversal searching for VERSION.txt detected. Call appConfig.GetVersion() / app_config.get_version() instead."
                        })

                # 8b. Secret Invariant: Plaintext logging of secret/encrypted configuration parameters is banned
                if ext in (".go", ".py", ".rs"):
                    if any(log_call in line for log_call in (".Info(", ".Debug(", ".Warn(", ".Warning(", ".Error(", ".Critical(", ".info(", ".debug(", ".warning(", ".error(", ".critical(")):
                        secret_param_patterns = (
                            r'\b(bot\.Cfg|cfg|config|appConfig)\.(ChatID|TelegramToken|Token|Password|AuthToken|Secret|APIKey|ApiKey)\b',
                            r'["\'](chat_id|chatID|token|password|auth_token|secret|api_key|apiKey)["\']\s*,\s*(bot\.Cfg|cfg|config|appConfig)\.',
                        )
                        for pattern in secret_param_patterns:
                            if reSearch(pattern, line, reIgnoreCase):
                                violations.append({
                                    "file": str(file_path),
                                    "line": idx,
                                    "rule": "PLAINTEXT_SECRET_LOGGING",
                                    "message": "Plaintext logging of encrypted/secret parameter detected. Sensitive credentials must never be logged in plaintext; redact or mask before logging.",
                                })
                                break

                # 8c. Explicit Failure Handling Invariant: Ban unbounded network calls in production Go code
                if ext == ".go" and "SourceCode:" not in line and not stripped.startswith('"'):
                    code_no_comment = reSub(r"(?<!:)//.*$", "", line)
                    if any(tok in code_no_comment for tok in ("http.Get(", "http.Post(", "http.Head(", "net.Dial(")):
                        violations.append({
                            "file": str(file_path),
                            "line": idx,
                            "rule": "UNBOUNDED_NETWORK_CALL",
                            "message": (
                                "Unbounded network call (http.Get/Post/Head or net.Dial without timeout) detected in production Go code. "
                                "Use an explicit http.Client{Timeout: ...}, context.WithTimeout, or net.DialTimeout."
                            ),
                        })

                # 8d. Atomic Persistence Invariant: Ban direct non-atomic overwrites of checkpoint/state files
                if ext in (".go", ".py"):
                    has_direct_write = ("os.WriteFile(" in line) if ext == ".go" else (".write_text(" in line or ".write_bytes(" in line)
                    if has_direct_write and any(tok in line.lower() for tok in ("offsets.json", "checkpoint_path", "state.json", "_state.yaml")):
                        has_atomic_rename = any(k in content for k in ("os.Rename(", "osReplace(", ".replace(", ".tmp", "ftruncate"))
                        if not has_atomic_rename:
                            violations.append({
                                "file": str(file_path),
                                "line": idx,
                                "rule": "NON_ATOMIC_STATE_WRITE",
                                "message": (
                                    "Direct non-atomic overwrite of persistent state/checkpoint file detected. "
                                    "Write to a '.tmp' file, fsync, and atomically rename (os.Rename / os.replace) to prevent partial-write corruption."
                                ),
                            })

        # 8e. Silent Error Degradation Invariant: Ban bare 'except: pass' in production Python code
        if ext == ".py" and not is_test_file:
            for match in reCompile(r"^\s*except\s*:\s*\n\s*pass\b", reMultiline).finditer(content):
                line_num = content[:match.start()].count("\n") + 1
                violations.append({
                    "file": str(file_path),
                    "line": line_num,
                    "rule": "BARE_EXCEPT_PASS",
                    "message": "Bare 'except: pass' swallows BaseException/errors silently without logging. Catch specific exceptions and log at WARNING/ERROR/CRITICAL.",
                })

        # 8f. Frame Allocation Security Invariant: Require MaxPayloadSize guard before 4-byte length frame allocation
        if ext in (".go", ".rs") and not is_test_file:
            decodes_u32_frame = "BigEndian.Uint32(" in content or "u32::from_be_bytes(" in content
            allocates_frame_buf = "make([]byte," in content or "vec![0u8;" in content
            if decodes_u32_frame and allocates_frame_buf:
                has_payload_bound = any(
                    k in content
                    for k in (
                        "MaxPayload",
                        "MAX_PAYLOAD",
                        "max_payload",
                        "MaxFrame",
                        "max_frame",
                        "maxSize",
                        "max_size",
                        "BufferDataSize",
                        "10 * 1024 * 1024",
                        "1024 * 1024",
                    )
                )
                if not has_payload_bound:
                    violations.append({
                        "file": str(file_path),
                        "line": 1,
                        "rule": "UNBOUNDED_FRAME_ALLOCATION",
                        "message": (
                            "4-byte length-prefixed frame reader allocates a buffer without enforcing MaxPayloadSize / MAX_PAYLOAD_SIZE. "
                            "Validate frame length against MaxPayloadSize before allocating memory."
                        ),
                    })

        # 8g. Microservice-Toolbox Bypass Enforcement (messaging, spec/wiretap, lifecycle)
        if ext in (".go", ".py", ".rs") and not is_test_file:
            violations.extend(
                audit_toolbox_bypass_impl(
                    file_path=file_path,
                    ext=ext,
                    content=content,
                    lines=lines,
                )
            )

        # 8h. Tier-0 Pure SocketConfig, Tier-1 Distributed-Config & Tier-2 Toolbox Dynamism Guards
        if ext in (".go", ".py", ".rs", ".cpp", ".hpp", ".h", ".c") and not is_test_file:
            violations.extend(
                audit_tier0_pure_config_impl(
                    file_path=file_path,
                    ext=ext,
                    content=content,
                    lines=lines,
                )
            )
            violations.extend(
                audit_tier2_toolbox_dynamism_impl(
                    file_path=file_path,
                    ext=ext,
                    content=content,
                    lines=lines,
                )
            )
            violations.extend(
                audit_tier2_universal_logger_dynamism_impl(
                    file_path=file_path,
                    ext=ext,
                    filename=filename,
                    is_test_file=is_test_file,
                    lines=lines,
                )
            )
        if ext == ".go" and not is_test_file:
            violations.extend(
                audit_tier1_distconf_dynamism_impl(
                    file_path=file_path,
                    ext=ext,
                    content=content,
                    lines=lines,
                )
            )
            violations.extend(
                audit_tier2_flexible_logger_dynamism_impl(
                    file_path=file_path,
                    ext=ext,
                    content=content,
                    lines=lines,
                )
            )
        if ext == ".py" and not is_test_file:
            violations.extend(
                audit_relative_source_path_safety_impl(
                    file_path=file_path,
                    ext=ext,
                    content=content,
                    lines=lines,
                )
            )
            is_bootstrap_facade = (
                filename in ("bootstrap.py", "validate_compliance.py")
                or (filename == "__init__.py" and "bootstrap" in file_path.parts)
                or (filename == "main.py" and "08-Squad-Agent" in file_path.parts)
            )
            is_zone2_scenario = "sandbox-testing" in file_path.parts and "02-Scenarios" in file_path.parts
            if not is_library_repo and not is_host_orchestrator_repo and not is_bootstrap_facade and not is_zone2_scenario:
                violations.extend(
                    audit_top_level_sys_path_climbing_impl(
                        file_path=file_path,
                        content=content,
                        lines=lines,
                    )
                )

        # 9. Python Granular Functional Import & camelCase Aliasing Check
        if ext == ".py" and not is_test_file and ((strict_imports and not is_host_orchestrator_repo) or "# strict:imports" in content[:500]):
            violations.extend(self.audit_python_imports(file_path, content=content))

        # 10. Anti-Defensive & Safe-By-Design Lean Code Check (Debloat Sentinel Integration)
        if not is_test_file and (strict_lean or "# strict:lean" in content[:500] or "// strict:lean" in content[:500]):
            try:
                from src.auditing.debloat_audit import audit_single_file_bloat
                bloat_findings = audit_single_file_bloat(file_path)
                category_to_rule = {
                    "Over-Defensive Config Paranoia": "DEBLOAT_CONFIG_PARANOIA",
                    "Multi-Fallback Config Chain": "DEBLOAT_MULTI_FALLBACK_CHAIN",
                    "Silent Exception Swallowing": "DEBLOAT_SILENT_EXCEPT_PASS",
                    "Defensive TOCTOU": "DEBLOAT_DEFENSIVE_TOCTOU",
                    "Concurrency Bloat": "DEBLOAT_CONCURRENCY_BLOAT",
                    "Architectural Duplication": "DEBLOAT_ARCHITECTURAL_DUPLICATION",
                    "Redundant Retry Loop": "DEBLOAT_REDUNDANT_RETRY_LOOP",
                    "Fail-Fast Violation": "DEBLOAT_FAIL_FAST_VIOLATION",
                }
                for bf in bloat_findings:
                    if bf.get("severity") == "Advisory":
                        continue
                    rule_code = category_to_rule.get(bf.get("category", ""), "DEBLOAT_VIOLATION")
                    violations.append({
                        "file": str(file_path),
                        "line": bf.get("line", 1),
                        "rule": rule_code,
                        "message": f"{bf.get('title', '')} — {bf.get('recommendation', '')}",
                    })
            except (SyntaxError, OSError):
                return violations

        return violations

    # -----------------------------------------------------------------------------

    def _audit_gofmt(self, *, go_files: typeList[Path]) -> typeList[typeDict[str, typeAny]]:
        """Runs a single batched gofmt -l check matching master-ci.yml formatting enforcement."""
        violations: typeList[typeDict[str, typeAny]] = []
        if not go_files or not shutilWhich("gofmt"):
            return violations

        filtered = [
            str(fp)
            for fp in go_files
            if "archive" not in fp.parts
            and "integration" not in fp.parts
            and not fp.name.endswith((".pb.go", ".capnp.go"))
            and "_gen.go" not in fp.name
        ]
        if not filtered:
            return violations

        # Batch in chunks of 200 to stay safely below OS ARG_MAX limits
        for idx in range(0, len(filtered), 200):
            chunk = filtered[idx : idx + 200]
            try:
                res = subprocessRun(["gofmt", "-l", *chunk], capture_output=True, text=True, check=False)
            except OSError:
                return violations
            if res.returncode == 0 and res.stdout.strip():
                for raw in res.stdout.splitlines():
                    unfmt_path = raw.strip()
                    if unfmt_path:
                        violations.append({
                            "file": unfmt_path,
                            "line": 1,
                            "rule": "GOFMT_UNFORMATTED",
                            "message": "Go file is not formatted according to gofmt (run 'gofmt -w <file>').",
                        })
        return violations

    # -----------------------------------------------------------------------------

    def audit_path(self, target_path: Path, strict_imports: bool = False, strict_lean: bool = False) -> typeList[typeDict[str, typeAny]]:
        """Audits a path (file or recursive directory)."""
        all_violations = []
        if target_path.is_file():
            all_violations.extend(self.audit_file(target_path, strict_imports=strict_imports, strict_lean=strict_lean))
            if target_path.suffix.lower() == ".go":
                all_violations.extend(self._audit_gofmt(go_files=[target_path]))
            return all_violations

        go_files: typeList[Path] = []
        for root, dirs, files in osWalk(target_path):
            dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and (not d.startswith(".") or d == ".github")]
            for f in sorted(files):
                file_path = Path(root) / f
                all_violations.extend(self.audit_file(file_path, strict_imports=strict_imports, strict_lean=strict_lean))
                if file_path.suffix.lower() == ".go":
                    go_files.append(file_path)

        all_violations.extend(self._audit_gofmt(go_files=go_files))
        return all_violations

    # -----------------------------------------------------------------------------------------------

    def format_report(self, violations: typeList[typeDict[str, typeAny]]) -> str:
        """Formats violations list into human and agent readable report."""
        if not violations:
            return "✅ Code Compliance Audit: ALL CLEAR (100% compliant with ecosystem standards)."

        output = [
            f"❌ Code Compliance Audit: {len(violations)} violation(s) detected across target files:\n"
        ]
        # Group by file
        by_file: typeDict[str, typeList[typeDict[str, typeAny]]] = {}
        for v in violations:
            by_file.setdefault(v["file"], []).append(v)

        for file_str, v_list in by_file.items():
            file_path_obj = Path(file_str)
            rel_file = (
                str(file_path_obj.relative_to(self.workspace_root))
                if file_path_obj.is_relative_to(self.workspace_root)
                else file_str
            )
            output.append(f"📁 [{rel_file}] ({len(v_list)} violations):")
            for item in v_list:
                line_str = f"Line {item['line']}" if item['line'] > 0 else "File header"
                output.append(f"   - [{item['rule']}] {line_str}: {item['message']}")
            output.append("")

        output.append("💡 Corrective Guidelines:")
        output.append("  1. Add standard Triple-Block headers (ESSENTIAL PROCESS, DATA FLOW, KEY PARAMETERS) to all non-test files.")
        output.append("  2. Place section dividers (// ----------------- or # -----------------) between exported functions.")
        output.append("  3. Replace literal port strings with appConfig.GetListenAddr('capability_name').")
        output.append("  4. Never place test loggers or decrypt fallback nil checks in production constructors.")
        output.append("  5. Entrypoints must initialize via BootstrapService / bootstrap_microservice.")
        output.append("  6. Output must route through universal-logger / UniLog (no bare print / println in production).")
        output.append("  7. Use bootstrap_microservice instead of legacy manual sys.path climbing.")
        output.append("  8. Load configuration via microservice-toolbox / distributed-config instead of direct YAML parsing.")
        output.append("  9. Resolve dynamic version via the dedicated AppConfig method (appConfig.GetVersion() / app_config.get_version()).")
        output.append("  10. Use polyglot local-first workspace resolution instead of committing local path overrides: Go (root go.work, never replace => ../ in go.mod), Rust (root .cargo/config.toml paths, never path = '../' in Cargo.toml), Python (bootstrap_microservice / _bastien_workspace.pth, never -e ../ or file:// in manifests), C/C++ (FETCHCONTENT_SOURCE_DIR_* + GitHub FetchContent fallback, never unconditional add_subdirectory(../) or /Users/).")
        output.append("  11. Centralize platform Cap'n Proto schemas (logger.capnp, notifier.capnp) in microservice-toolbox (go/pkg/schemas/{logger,notifier} & schemas/platform/); never duplicate locally or import legacy local schema paths.")
        return "\n".join(output)

    # -----------------------------------------------------------------------------------------------

    def audit_staged(
        self,
        strict_imports: bool = False,
        strict_lean: bool = False,
        repo_root: typeOptional[Path] = None,
    ) -> typeList[typeDict[str, typeAny]]:
        """Audits git staged files resolved strictly against the target repository worktree root."""
        all_violations = []
        try:
            caller_cwd = osEnviron.get("BASTIEN_CALLER_CWD")
            base_dir = (repo_root if repo_root is not None else Path(caller_cwd or ".")).resolve()
            git_env = {k: v for k, v in osEnviron.items() if k not in ("GIT_DIR", "GIT_WORK_TREE")}
            top_res = subprocessRun(
                ["git", "rev-parse", "--show-toplevel"],
                cwd=str(base_dir),
                env=git_env,
                capture_output=True,
                text=True,
                check=True,
            )
            worktree_root = Path(top_res.stdout.strip()).resolve()
            res = subprocessRun(
                ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
                cwd=str(worktree_root),
                env=git_env,
                capture_output=True,
                text=True,
                check=True,
            )
            staged_files = [f.strip() for f in res.stdout.splitlines() if f.strip()]
            for sf in staged_files:
                p = (worktree_root / sf).resolve()
                if p.is_file():
                    all_violations.extend(self.audit_file(p, strict_imports=strict_imports, strict_lean=strict_lean))
        except Exception as e:
            all_violations.append({
                "file": "git",
                "line": 0,
                "rule": "GIT_STAGED_AUDIT_ERROR",
                "message": f"Failed to inspect git staged files: {e}"
            })
        return all_violations

# -----------------------------------------------------------------------------------------------

def main():
    """CLI runner for standalone audit execution."""
    from argparse import ArgumentParser as argparseArgumentParser
    parser = argparseArgumentParser(description="Mechanical Code Compliance Auditor")
    parser.add_argument("path", nargs="?", default=".", help="Target file or directory path to audit (defaults to current dir)")
    parser.add_argument("--staged", action="store_true", help="Audit only Git staged files (pre-commit mode)")
    parser.add_argument("--strict-imports", action="store_true", help="Enforce strict Python granular imports and camelCase aliasing")
    parser.add_argument("--strict-lean", action="store_true", help="Enforce anti-defensive & Safe-by-Design lean code rules")
    parser.add_argument("--json", action="store_true", help="Output raw JSON format")
    parser.add_argument("--fix", action="store_true", help="Auto-repair detected formatting & header violations in Python files")
    args = parser.parse_args()

    auditor = ComplianceAuditor()
    caller_cwd = Path(osEnviron.get("BASTIEN_CALLER_CWD") or ".")
    raw_target = Path(args.path)
    target = (raw_target if raw_target.is_absolute() else (caller_cwd / raw_target)).resolve()

    if args.fix:
        if target.is_dir() or (target.is_file() and target.suffix.lower() == ".py"):
            squad_agent_root = str(Path(__file__).resolve().parent.parent.parent)
            if squad_agent_root not in sysPath:
                sysPath.insert(0, squad_agent_root)
            from src.lib.improved_transformer import CodeTransformer
            transformer = CodeTransformer()
            repaired = transformer.transform_path(target)
            print(f"🔧 CodeTransformer auto-repaired {repaired} Python file(s).\n")

        # Also auto-repair local relative replace directives in go.mod files
        fixed_go_mods = 0
        if target.is_file() and target.name == "go.mod":
            if auditor.fix_go_mod(target):
                fixed_go_mods += 1
        elif target.is_dir():
            for gm in target.glob("**/go.mod"):
                if any(p in gm.parts for p in EXCLUDED_DIRS):
                    continue
                if auditor.fix_go_mod(gm):
                    fixed_go_mods += 1
        if fixed_go_mods > 0:
            print(f"🔧 Cleaned local replace directives from {fixed_go_mods} go.mod file(s).\n")

    if args.staged:
        staged_root = target if target.is_dir() else target.parent
        violations = auditor.audit_staged(
            strict_imports=args.strict_imports,
            strict_lean=args.strict_lean,
            repo_root=staged_root,
        )
    else:
        violations = auditor.audit_path(target, strict_imports=args.strict_imports, strict_lean=args.strict_lean)

    if args.json:
        print(jsonDumps(violations, indent=2))
    else:
        print(auditor.format_report(violations))

    sysExit(0 if len(violations) == 0 else 1)

if __name__ == "__main__":
    main()
