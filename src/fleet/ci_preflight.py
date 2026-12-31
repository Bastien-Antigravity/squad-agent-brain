#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
CI-Aligned Polyglot Pre-Commit and Pre-Push Unit Test Preflight Engine.
Executes the exact unit test, vet, and lint verification commands enforced by
05-Fleet-Operation/.github/workflows/master-ci.yml locally before commits or pushes
(Go GOWORK=off go vet + go test -race, Python ruff F811/F821 + pytest with exit-5 guard
or scripts/tests unittest, Rust cargo test --locked, and C/C++ CTest / Makefile test).

DATA FLOW:
1. Discovers Go, Python, Rust, and C/C++ project roots inside the target repository.
2. Resolves isolated project virtualenvs and canonical host toolchains with recursion guards.
3. Executes bounded test subprocesses matching master-ci.yml semantics and returns structured results.

KEY PARAMETERS:
- repo_path: Local filesystem path of the repository to verify.
- repo_name: Canonical repository name (defaults to repo_path.name).
- workspace_root: Optional workspace root path for toolchain resolution.
- step_cb: Optional progress callback(repo_name, action_label).
"""

from os import environ as osEnviron, name as osName, pathsep as osPathsep
from pathlib import Path as pathlibPath
from re import MULTILINE as reMultiline, search as reSearch
from shutil import which as shutilWhich
from subprocess import TimeoutExpired as subprocessTimeoutExpired, run as subprocessRun
from sys import base_prefix as sysBasePrefix, executable as sysExecutable
from typing import (
    Any as typeAny,
    Callable as typeCallable,
    Dict as typeDict,
    List as typeList,
    Optional as typeOptional,
    Set as typeSet,
    Tuple as typeTuple,
)

from lib.orchestration_lib import resolve_host_toolchain_path
from src.fleet.dependency_sync import find_repo_manifests

# -----------------------------------------------------------------------------------------------

_SKIP_DIR_NAMES = frozenset({
    ".git",
    ".venv",
    "venv",
    "target",
    "build",
    "node_modules",
    "archive",
    "integration",
    "__pycache__",
})

_DEFAULT_TIMEOUT_SEC = 300

_REPO_HERMETIC_SANDBOX_SCENARIOS: typeDict[str, typeTuple[str, str]] = {
    "safe-socket": ("go", "^(TestAutoHello|TestSafeSocket)"),
    "distributed-config": (
        "go",
        "^(TestDistributedConfig|TestEcosystemConnectionAndSupervisionStrategies|TestScenario_DynamicPortShiftingAndZeroHardcodedFallbacks)",
    ),
    "config-server": (
        "go",
        "^(TestDistributedConfigProtocolCompatibility|TestEcosystemConnectionAndSupervisionStrategies)",
    ),
    "flexible-logger": ("go", "^(TestSafeSocketLoggerDropIn|TestDistributedConfigLoggerDropIn|TestFlexibleLoggerDropIn)"),
    "universal-logger": ("go", "^(TestSafeSocketLoggerDropIn|TestDistributedConfigLoggerDropIn|TestUniversalLoggerDropIn)"),
    "microservice-toolbox": (
        "go",
        "^(TestScenario_PolyglotToolingParity|TestCrossRepoOpenMFELifecycleParity|TestSafeSocketRCHardening|TestDistributedConfigLoggerDropIn|TestMicroserviceToolboxLoggerDropIn|TestEcosystemConnectionAndSupervisionStrategies)",
    ),
    "notif-server": ("go", "^(TestCrossRepoOpenMFELifecycleParity|TestPhase1Hardening)"),
    "tele-remote": ("go", "^(TestCrossRepoOpenMFELifecycleParity)"),
    "watchdog-agent": ("go", "^(TestEcosystemConnectionAndSupervisionStrategies|TestCrossRepoOpenMFELifecycleParity)"),
    "sandbox-testing": (
        "go",
        "^(TestScenario_PolyglotToolingParity|TestScenario_DynamicPortShiftingAndZeroHardcodedFallbacks|TestCrossRepoOpenMFELifecycleParity|TestPhase5HybridSecurity$|TestPhase1Hardening|TestDistributedConfigProtocolCompatibility|TestSafeSocketRCHardening|TestSafeSocketLoggerDropIn|TestDistributedConfigLoggerDropIn|TestFlexibleLoggerDropIn|TestUniversalLoggerDropIn|TestMicroserviceToolboxLoggerDropIn)",
    ),
    "web-interface": (
        "private-go",
        "^(TestPhase5WebInterfaceSecurity|TestVolatileSecretCipherParity|TestPhase1WebInterfaceReverseProxyHardening)",
    ),
}


# -----------------------------------------------------------------------------------------------


def _tail_output(*, stdout: str, stderr: str, limit: int = 1200) -> str:
    """Returns a compact tail snippet combining stderr and stdout for failure diagnostics."""
    combined = "\n".join(part.strip() for part in (stderr, stdout) if part and part.strip())
    if len(combined) <= limit:
        return combined
    return "...\n" + combined[-limit:]


# -----------------------------------------------------------------------------------------------


def _run_preflight_cmd(
    *,
    cmd: typeList[str],
    cwd: pathlibPath,
    env: typeDict[str, str],
    timeout_sec: int = _DEFAULT_TIMEOUT_SEC,
) -> typeTuple[int, str, str]:
    """Runs a preflight verification subprocess with shell=False and explicit timeout."""
    try:
        proc = subprocessRun(
            cmd,
            cwd=str(cwd),
            env=env,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocessTimeoutExpired:
        return 124, "", f"Command timed out after {timeout_sec}s: {' '.join(cmd)}"
    except OSError as exc:
        return 127, "", f"Failed executing {' '.join(cmd)}: {exc}"


# -----------------------------------------------------------------------------------------------


def _resolve_python_and_ruff(*, mod_dir: pathlibPath, repo_path: pathlibPath, path_env: str) -> typeTuple[typeOptional[str], typeOptional[str]]:
    """Resolves the project virtualenv Python interpreter and ruff executable when available."""
    py_candidates = (
        (("Scripts", "python.exe"),)
        if osName == "nt"
        else (("bin", "python"), ("bin", "python3"))
    )
    ruff_rel = ("Scripts", "ruff.exe") if osName == "nt" else ("bin", "ruff")

    py_bin: typeOptional[str] = None
    ruff_bin: typeOptional[str] = None
    for base in (mod_dir, repo_path):
        for rel_parts in py_candidates:
            cand_py = base / ".venv" / rel_parts[0] / rel_parts[1]
            if cand_py.is_file():
                py_bin = str(cand_py)
                cand_ruff = base / ".venv" / ruff_rel[0] / ruff_rel[1]
                if cand_ruff.is_file():
                    ruff_bin = str(cand_ruff)
                break
        if py_bin is not None:
            break

    if ruff_bin is None:
        ruff_bin = shutilWhich("ruff", path=path_env)
    if ruff_bin is None:
        base_ruff = pathlibPath(sysBasePrefix) / ruff_rel[0] / ruff_rel[1]
        if base_ruff.is_file():
            ruff_bin = str(base_ruff)

    return py_bin, ruff_bin


# -----------------------------------------------------------------------------------------------


def _has_python_test_files(mod_dir: pathlibPath) -> bool:
    """Returns True if mod_dir contains a tests/ directory or any test_*.py / *_test.py files."""
    if (mod_dir / "tests").is_dir():
        return True
    for pat in ("test_*.py", "*_test.py"):
        for cand in mod_dir.rglob(pat):
            rel = cand.relative_to(mod_dir)
            if len(rel.parts) > 4:
                continue
            if any(part in _SKIP_DIR_NAMES for part in rel.parts[:-1]):
                continue
            return True
    return False


# -----------------------------------------------------------------------------------------------


def _discover_python_dirs(repo_path: pathlibPath) -> typeList[pathlibPath]:
    """Discovers unique Python manifest directories matching master-ci.yml discovery."""
    dirs: typeSet[pathlibPath] = set()
    for pat in ("requirements-ci.txt", "requirements.txt", "pyproject.toml", "setup.py"):
        for manifest in find_repo_manifests(repo_path=repo_path, filename=pat):
            dirs.add(manifest.parent.resolve())
    if (repo_path / "scripts" / "tests").is_dir():
        dirs.add(repo_path.resolve())
    return sorted(dirs)


# -----------------------------------------------------------------------------------------------


def _discover_cpp_dirs(repo_path: pathlibPath) -> typeList[pathlibPath]:
    """Discovers testable C/C++ project directories matching master-ci.yml CPP discovery."""
    dirs: typeSet[pathlibPath] = set()
    for cmake_file in find_repo_manifests(repo_path=repo_path, filename="CMakeLists.txt"):
        dirs.add(cmake_file.parent.resolve())

    for mk in find_repo_manifests(repo_path=repo_path, filename="Makefile"):
        mk_dir = mk.parent.resolve()
        if mk_dir == repo_path.resolve() or mk_dir in dirs:
            continue
        try:
            mk_text = mk.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if not reSearch(r"^test:", mk_text, flags=reMultiline):
            continue
        has_cpp_src = any(
            cand.is_file()
            for ext in ("*.cpp", "*.cc", "*.c")
            for cand in mk_dir.glob(ext)
        ) or any(
            cand.is_file()
            for ext in ("*.cpp", "*.cc", "*.c")
            for cand in mk_dir.glob(f"*/{ext}")
        )
        if has_cpp_src:
            dirs.add(mk_dir)

    return sorted(dirs)


# -----------------------------------------------------------------------------------------------


def _run_go_preflight(
    *,
    repo_path: pathlibPath,
    repo_name: str,
    base_env: typeDict[str, str],
    step_cb: typeOptional[typeCallable[[str, str], None]],
) -> typeTuple[int, typeList[typeDict[str, typeAny]]]:
    """Runs GOWORK=off go vet and go test -race across discovered Go modules."""
    errors: typeList[typeDict[str, typeAny]] = []
    suites = 0
    go_mods = find_repo_manifests(repo_path=repo_path, filename="go.mod")
    if not go_mods:
        return suites, errors

    go_env = dict(base_env)
    go_env["GOWORK"] = "off"
    go_env["GOTOOLCHAIN"] = "local"
    go_env.setdefault("GOPRIVATE", "github.com/Bastien-Antigravity/*")

    for go_mod in go_mods:
        mod_dir = go_mod.parent
        rel_dir = str(mod_dir.relative_to(repo_path)) if mod_dir != repo_path else "."
        suites += 1

        if repo_name == "sandbox-testing":
            if step_cb:
                step_cb(repo_name, f"Pre-push Go scenario compile ({rel_dir})")
            rc, out, err = _run_preflight_cmd(cmd=["go", "build", "./..."], cwd=mod_dir, env=go_env)
            if rc != 0:
                errors.append({
                    "rule": "PREFLIGHT_GO_BUILD_FAILED",
                    "file": str(go_mod),
                    "line": 1,
                    "message": f"GOWORK=off go build ./... failed in {rel_dir}: {_tail_output(stdout=out, stderr=err)}",
                })
                continue
            if mod_dir.name in ("go", "private-go"):
                rc_tc, out_tc, err_tc = _run_preflight_cmd(
                    cmd=["go", "test", "-c", "-o", "/dev/null", "."],
                    cwd=mod_dir,
                    env=go_env,
                )
                if rc_tc != 0:
                    errors.append({
                        "rule": "PREFLIGHT_GO_TESTS_FAILED",
                        "file": str(go_mod),
                        "line": 1,
                        "message": f"GOWORK=off go test -c failed in {rel_dir}: {_tail_output(stdout=out_tc, stderr=err_tc)}",
                    })
            continue

        pkg_target = "./go/..." if (repo_name == "microservice-toolbox" and mod_dir == repo_path) else "./..."
        if step_cb:
            step_cb(repo_name, f"Pre-push Go vet & race tests ({rel_dir})")

        rc_vet, out_vet, err_vet = _run_preflight_cmd(cmd=["go", "vet", pkg_target], cwd=mod_dir, env=go_env)
        if rc_vet != 0:
            errors.append({
                "rule": "PREFLIGHT_GO_VET_FAILED",
                "file": str(go_mod),
                "line": 1,
                "message": f"GOWORK=off go vet {pkg_target} failed in {rel_dir}: {_tail_output(stdout=out_vet, stderr=err_vet)}",
            })
            continue

        rc_test, out_test, err_test = _run_preflight_cmd(
            cmd=["go", "test", "-race", "-count=1", pkg_target],
            cwd=mod_dir,
            env=go_env,
        )
        if rc_test != 0:
            errors.append({
                "rule": "PREFLIGHT_GO_TESTS_FAILED",
                "file": str(go_mod),
                "line": 1,
                "message": f"GOWORK=off go test -race {pkg_target} failed in {rel_dir}: {_tail_output(stdout=out_test, stderr=err_test)}",
            })

    return suites, errors


# -----------------------------------------------------------------------------------------------


def _run_python_preflight(
    *,
    repo_path: pathlibPath,
    repo_name: str,
    base_env: typeDict[str, str],
    step_cb: typeOptional[typeCallable[[str, str], None]],
) -> typeTuple[int, typeList[typeDict[str, typeAny]], typeList[typeDict[str, typeAny]]]:
    """Runs ruff F811/F821 and pytest (with exit-5 collection guard) or unittest discovery."""
    errors: typeList[typeDict[str, typeAny]] = []
    advisories: typeList[typeDict[str, typeAny]] = []
    suites = 0
    py_dirs = _discover_python_dirs(repo_path)
    if not py_dirs:
        return suites, errors, advisories

    for mod_dir in py_dirs:
        rel_dir = str(mod_dir.relative_to(repo_path)) if mod_dir != repo_path.resolve() else "."
        py_bin, ruff_bin = _resolve_python_and_ruff(
            mod_dir=mod_dir,
            repo_path=repo_path,
            path_env=base_env.get("PATH", ""),
        )
        suites += 1

        if py_bin is None:
            mk_path = mod_dir / "Makefile"
            has_setup_target = (
                mk_path.is_file()
                and bool(reSearch(r"^setup:", mk_path.read_text(encoding="utf-8", errors="ignore"), flags=reMultiline))
            )
            is_exec_app = (mod_dir / "main.py").is_file() or has_setup_target
            if is_exec_app:
                errors.append({
                    "rule": "PREFLIGHT_PYTHON_VENV_MISSING",
                    "file": str(mod_dir),
                    "line": 1,
                    "message": f"Missing local .venv in {rel_dir}. Run 'make setup' in {mod_dir} first.",
                })
                continue
            py_bin = sysExecutable

        if ruff_bin:
            rc_ruff, out_ruff, err_ruff = _run_preflight_cmd(
                cmd=[ruff_bin, "check", "--select", "F811,F821", "."],
                cwd=mod_dir,
                env=base_env,
            )
            if rc_ruff != 0:
                errors.append({
                    "rule": "PREFLIGHT_PYTHON_RUFF_FAILED",
                    "file": str(mod_dir),
                    "line": 1,
                    "message": f"ruff F811/F821 failed in {rel_dir}: {_tail_output(stdout=out_ruff, stderr=err_ruff)}",
                })
                continue

        if repo_name == "sandbox-testing":
            scen_dir = repo_path / "02-Scenarios" / "python"
            py_files = sorted(str(p) for p in scen_dir.glob("*.py")) if scen_dir.is_dir() else []
            if py_files:
                if step_cb:
                    step_cb(repo_name, "Pre-push Python scenario syntax check")
                rc_syn, out_syn, err_syn = _run_preflight_cmd(
                    cmd=[py_bin, "-m", "py_compile", *py_files],
                    cwd=repo_path,
                    env=base_env,
                )
                if rc_syn != 0:
                    errors.append({
                        "rule": "PREFLIGHT_PYTHON_TESTS_FAILED",
                        "file": str(scen_dir),
                        "line": 1,
                        "message": f"py_compile failed: {_tail_output(stdout=out_syn, stderr=err_syn)}",
                    })
            continue

        if (mod_dir / "scripts" / "tests").is_dir() and not (mod_dir / "tests").is_dir():
            if step_cb:
                step_cb(repo_name, f"Pre-push Python unittest ({rel_dir}/scripts/tests)")
            rc_ut, out_ut, err_ut = _run_preflight_cmd(
                cmd=[py_bin, "-m", "unittest", "discover", "-s", "scripts/tests"],
                cwd=mod_dir,
                env=base_env,
            )
            if rc_ut != 0:
                errors.append({
                    "rule": "PREFLIGHT_PYTHON_TESTS_FAILED",
                    "file": str(mod_dir / "scripts" / "tests"),
                    "line": 1,
                    "message": f"unittest discover failed in {rel_dir}: {_tail_output(stdout=out_ut, stderr=err_ut)}",
                })
            continue

        has_tests = _has_python_test_files(mod_dir)
        if step_cb:
            step_cb(repo_name, f"Pre-push Python pytest ({rel_dir})")
        rc_pt, out_pt, err_pt = _run_preflight_cmd(
            cmd=[py_bin, "-m", "pytest", "-q"],
            cwd=mod_dir,
            env=base_env,
        )
        if rc_pt == 5:
            if has_tests:
                errors.append({
                    "rule": "PYTEST_NO_TESTS_COLLECTED",
                    "file": str(mod_dir),
                    "line": 1,
                    "message": (
                        f"pytest exited with code 5 (no tests collected) in {rel_dir} despite test files/directory existing."
                    ),
                })
            else:
                advisories.append({
                    "rule": "PYTEST_NO_TESTS_FOUND",
                    "file": str(mod_dir),
                    "line": 1,
                    "message": f"No Python tests found in package-only directory {rel_dir} (pytest exit 5).",
                })
        elif rc_pt != 0:
            errors.append({
                "rule": "PREFLIGHT_PYTHON_TESTS_FAILED",
                "file": str(mod_dir),
                "line": 1,
                "message": f"pytest failed in {rel_dir} (exit {rc_pt}): {_tail_output(stdout=out_pt, stderr=err_pt)}",
            })

    return suites, errors, advisories


# -----------------------------------------------------------------------------------------------


def _run_rust_preflight(
    *,
    repo_path: pathlibPath,
    repo_name: str,
    base_env: typeDict[str, str],
    step_cb: typeOptional[typeCallable[[str, str], None]],
) -> typeTuple[int, typeList[typeDict[str, typeAny]]]:
    """Runs cargo test (--locked when Cargo.lock exists) across discovered Rust crates."""
    errors: typeList[typeDict[str, typeAny]] = []
    suites = 0
    cargo_tomls = find_repo_manifests(repo_path=repo_path, filename="Cargo.toml")
    if not cargo_tomls:
        return suites, errors

    for cargo_toml in cargo_tomls:
        crate_dir = cargo_toml.parent
        rel_dir = str(crate_dir.relative_to(repo_path)) if crate_dir != repo_path else "."
        suites += 1
        cmd = ["cargo", "test", "--locked"] if (crate_dir / "Cargo.lock").is_file() else ["cargo", "test"]
        if step_cb:
            step_cb(repo_name, f"Pre-push Rust tests ({rel_dir})")
        rc, out, err = _run_preflight_cmd(cmd=cmd, cwd=crate_dir, env=base_env)
        if rc != 0:
            errors.append({
                "rule": "PREFLIGHT_RUST_TESTS_FAILED",
                "file": str(cargo_toml),
                "line": 1,
                "message": f"{' '.join(cmd)} failed in {rel_dir}: {_tail_output(stdout=out, stderr=err)}",
            })

    return suites, errors


# -----------------------------------------------------------------------------------------------


def _run_cpp_preflight(
    *,
    repo_path: pathlibPath,
    repo_name: str,
    base_env: typeDict[str, str],
    step_cb: typeOptional[typeCallable[[str, str], None]],
) -> typeTuple[int, typeList[typeDict[str, typeAny]]]:
    """Runs CMake + CTest or Makefile test across discovered C/C++ project directories."""
    errors: typeList[typeDict[str, typeAny]] = []
    suites = 0
    cpp_dirs = _discover_cpp_dirs(repo_path)
    if not cpp_dirs:
        return suites, errors

    for cpp_dir in cpp_dirs:
        rel_dir = str(cpp_dir.relative_to(repo_path)) if cpp_dir != repo_path.resolve() else "."
        suites += 1
        if (cpp_dir / "CMakeLists.txt").is_file():
            if step_cb:
                step_cb(repo_name, f"Pre-push C++ CMake/CTest ({rel_dir})")
            rc_cfg, out_cfg, err_cfg = _run_preflight_cmd(
                cmd=["cmake", "-B", "build", "-DCMAKE_BUILD_TYPE=Release"],
                cwd=cpp_dir,
                env=base_env,
            )
            if rc_cfg != 0:
                errors.append({
                    "rule": "PREFLIGHT_CPP_TESTS_FAILED",
                    "file": str(cpp_dir / "CMakeLists.txt"),
                    "line": 1,
                    "message": f"cmake configure failed in {rel_dir}: {_tail_output(stdout=out_cfg, stderr=err_cfg)}",
                })
                continue
            rc_bld, out_bld, err_bld = _run_preflight_cmd(
                cmd=["cmake", "--build", "build", "--parallel"],
                cwd=cpp_dir,
                env=base_env,
            )
            if rc_bld != 0:
                errors.append({
                    "rule": "PREFLIGHT_CPP_TESTS_FAILED",
                    "file": str(cpp_dir / "CMakeLists.txt"),
                    "line": 1,
                    "message": f"cmake build failed in {rel_dir}: {_tail_output(stdout=out_bld, stderr=err_bld)}",
                })
                continue
            if (cpp_dir / "build" / "CTestTestfile.cmake").is_file():
                rc_ct, out_ct, err_ct = _run_preflight_cmd(
                    cmd=["ctest", "--test-dir", "build", "--output-on-failure"],
                    cwd=cpp_dir,
                    env=base_env,
                )
                if rc_ct != 0:
                    errors.append({
                        "rule": "PREFLIGHT_CPP_TESTS_FAILED",
                        "file": str(cpp_dir / "CMakeLists.txt"),
                        "line": 1,
                        "message": f"ctest failed in {rel_dir}: {_tail_output(stdout=out_ct, stderr=err_ct)}",
                    })
        else:
            if step_cb:
                step_cb(repo_name, f"Pre-push C++ Makefile test ({rel_dir})")
            rc_mk, out_mk, err_mk = _run_preflight_cmd(cmd=["make", "test"], cwd=cpp_dir, env=base_env)
            if rc_mk != 0:
                errors.append({
                    "rule": "PREFLIGHT_CPP_TESTS_FAILED",
                    "file": str(cpp_dir / "Makefile"),
                    "line": 1,
                    "message": f"make test failed in {rel_dir}: {_tail_output(stdout=out_mk, stderr=err_mk)}",
                })

    return suites, errors


# -----------------------------------------------------------------------------------------------


def _discover_local_ffi_dirs(*, repo_path: pathlibPath) -> typeList[str]:
    """Discovers directories inside repo_path (depth <= 3) containing compiled CGO shared libraries."""
    found: typeSet[str] = set()
    for pat in ("lib*.dylib", "lib*.so", "lib*.dll"):
        for cand in repo_path.rglob(pat):
            rel = cand.relative_to(repo_path)
            if len(rel.parts) > 4:
                continue
            if any(part in _SKIP_DIR_NAMES for part in rel.parts[:-1]):
                continue
            found.add(str(cand.parent.resolve()))
    return sorted(found)


# -----------------------------------------------------------------------------------------------


def _build_clean_preflight_env(
    *,
    repo_path: pathlibPath,
    workspace_root: typeOptional[pathlibPath],
) -> typeDict[str, str]:
    """Builds a CI-aligned subprocess environment without leaked parent FFI/config overrides."""
    base_env = dict(osEnviron)
    for leaked_key in (
        "LIBDISTCONF_PATH",
        "LIBUNILOG_PATH",
        "CONFIG_PATH",
        "SHARED_CONFIG_PATH",
        "DYLD_LIBRARY_PATH",
        "HOST_IP",
        "DOCKER_ENV",
        "BASTIEN_TLS_DIR",
        "BASTIEN_TLS_CA",
        "BASTIEN_TLS_CERT",
        "BASTIEN_TLS_KEY",
        "BASTIEN_TLS_MODE",
        "EXTRA_WORKSPACES_HOST",
        "EXTRA_WORKSPACES_DIR",
    ):
        base_env.pop(leaked_key, None)
    base_env["PATH"] = resolve_host_toolchain_path(base_env.get("PATH", ""))
    base_env["FLEET_PREFLIGHT_ACTIVE"] = "1"
    if workspace_root is not None:
        base_env.setdefault("BASTIEN_CORE_ROOT", str(pathlibPath(workspace_root).resolve()))

    local_ffi_dirs = _discover_local_ffi_dirs(repo_path=repo_path)
    if local_ffi_dirs:
        prefix = osPathsep.join(local_ffi_dirs)
        existing_ld = base_env.get("LD_LIBRARY_PATH", "")
        base_env["LD_LIBRARY_PATH"] = f"{prefix}{osPathsep}{existing_ld}" if existing_ld else prefix
        existing_dyld = base_env.get("DYLD_FALLBACK_LIBRARY_PATH", "")
        base_env["DYLD_FALLBACK_LIBRARY_PATH"] = (
            f"{prefix}{osPathsep}{existing_dyld}"
            if existing_dyld
            else f"{prefix}{osPathsep}/usr/local/lib{osPathsep}/usr/lib"
        )
        if osName == "nt":
            base_env["PATH"] = f"{prefix}{osPathsep}{base_env['PATH']}"

    return base_env


# -----------------------------------------------------------------------------------------------


def _resolve_workspace_root_for_sandbox(
    *,
    repo_path: pathlibPath,
    workspace_root: typeOptional[pathlibPath],
) -> typeOptional[pathlibPath]:
    """Resolves the multi-repo workspace root containing go.work without leaking outside temp sandboxes."""
    candidates: typeList[pathlibPath] = []
    if workspace_root is not None:
        candidates.append(pathlibPath(workspace_root).resolve())
    candidates.append(repo_path.resolve().parent)

    for cand in candidates:
        if (cand / "go.work").is_file() and (cand / "sandbox-testing").is_dir():
            return cand
    return None


# -----------------------------------------------------------------------------------------------


def _run_workspace_sandbox_preflight(
    *,
    repo_path: pathlibPath,
    repo_name: str,
    workspace_root: typeOptional[pathlibPath],
    base_env: typeDict[str, str],
    step_cb: typeOptional[typeCallable[[str, str], None]],
) -> typeTuple[int, typeList[typeDict[str, typeAny]]]:
    """Runs targeted hermetic Zone-2 sandbox-testing Go scenarios locally via workspace go.work before push."""
    spec = _REPO_HERMETIC_SANDBOX_SCENARIOS.get(repo_name)
    if spec is None:
        return 0, []

    ws_root = _resolve_workspace_root_for_sandbox(repo_path=repo_path, workspace_root=workspace_root)
    if ws_root is None:
        return 0, []

    subdir, test_regex = spec
    scen_dir = ws_root / "sandbox-testing" / "02-Scenarios" / subdir
    if not (scen_dir / "go.mod").is_file():
        return 0, []

    sb_env = dict(base_env)
    sb_env.pop("GOWORK", None)
    sb_env["GOTOOLCHAIN"] = "local"
    sb_env.setdefault("GOPRIVATE", "github.com/Bastien-Antigravity/*")

    ffi_dirs: typeList[str] = []
    for ffi_repo in ("safe-socket", "distributed-config", "universal-logger"):
        ffi_root = ws_root / ffi_repo
        if ffi_root.is_dir():
            ffi_dirs.extend(_discover_local_ffi_dirs(repo_path=ffi_root))
    if ffi_dirs:
        prefix = osPathsep.join(sorted(set(ffi_dirs)))
        existing_ld = sb_env.get("LD_LIBRARY_PATH", "")
        sb_env["LD_LIBRARY_PATH"] = f"{prefix}{osPathsep}{existing_ld}" if existing_ld else prefix
        existing_dyld = sb_env.get("DYLD_FALLBACK_LIBRARY_PATH", "")
        sb_env["DYLD_FALLBACK_LIBRARY_PATH"] = (
            f"{prefix}{osPathsep}{existing_dyld}"
            if existing_dyld
            else f"{prefix}{osPathsep}/usr/local/lib{osPathsep}/usr/lib"
        )

    if step_cb:
        step_cb(repo_name, f"Pre-push Zone-2 sandbox scenarios ({subdir})")

    rc, out, err = _run_preflight_cmd(
        cmd=["go", "test", "-count=1", "-run", test_regex, "."],
        cwd=scen_dir,
        env=sb_env,
    )
    if rc != 0:
        return 1, [{
            "rule": "PREFLIGHT_SANDBOX_SCENARIO_FAILED",
            "file": str(scen_dir / "go.mod"),
            "line": 1,
            "message": f"Zone-2 sandbox-testing ({subdir} -run {test_regex}) failed: {_tail_output(stdout=out, stderr=err)}",
        }]
    return 1, []


# -----------------------------------------------------------------------------------------------


def run_repo_ci_preflight(
    *,
    repo_path: pathlibPath,
    repo_name: str = "",
    workspace_root: typeOptional[pathlibPath] = None,
    step_cb: typeOptional[typeCallable[[str, str], None]] = None,
) -> typeDict[str, typeAny]:
    """
    Executes CI-aligned polyglot unit tests for repo_path matching master-ci.yml semantics.
    Returns structured summary with passed flag, suites_run, errors, and advisories.
    """
    resolved_repo = pathlibPath(repo_path).resolve()
    r_name = repo_name or resolved_repo.name

    if osEnviron.get("FLEET_PREFLIGHT_ACTIVE") == "1":
        return {
            "passed": True,
            "skipped_recursive": True,
            "repo": r_name,
            "suites_run": 0,
            "errors": [],
            "advisories": [],
        }

    base_env = _build_clean_preflight_env(repo_path=resolved_repo, workspace_root=workspace_root)

    all_errors: typeList[typeDict[str, typeAny]] = []
    all_advisories: typeList[typeDict[str, typeAny]] = []
    total_suites = 0

    go_suites, go_errs = _run_go_preflight(
        repo_path=resolved_repo,
        repo_name=r_name,
        base_env=base_env,
        step_cb=step_cb,
    )
    total_suites += go_suites
    all_errors.extend(go_errs)

    py_suites, py_errs, py_advs = _run_python_preflight(
        repo_path=resolved_repo,
        repo_name=r_name,
        base_env=base_env,
        step_cb=step_cb,
    )
    total_suites += py_suites
    all_errors.extend(py_errs)
    all_advisories.extend(py_advs)

    rs_suites, rs_errs = _run_rust_preflight(
        repo_path=resolved_repo,
        repo_name=r_name,
        base_env=base_env,
        step_cb=step_cb,
    )
    total_suites += rs_suites
    all_errors.extend(rs_errs)

    cpp_suites, cpp_errs = _run_cpp_preflight(
        repo_path=resolved_repo,
        repo_name=r_name,
        base_env=base_env,
        step_cb=step_cb,
    )
    total_suites += cpp_suites
    all_errors.extend(cpp_errs)

    if len(all_errors) == 0:
        sb_suites, sb_errs = _run_workspace_sandbox_preflight(
            repo_path=resolved_repo,
            repo_name=r_name,
            workspace_root=workspace_root,
            base_env=base_env,
            step_cb=step_cb,
        )
        total_suites += sb_suites
        all_errors.extend(sb_errs)

    return {
        "passed": len(all_errors) == 0,
        "skipped_recursive": False,
        "repo": r_name,
        "suites_run": total_suites,
        "errors": all_errors,
        "advisories": all_advisories,
    }
