#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Self-contained Zone-1 unit tests verifying Dependabot gomod governance compliance rules,
CI-aligned preflight pytest exit-code-5 guards, FleetCommander pre-push unit test blocking,
and fleet-audit --with-tests gate integration.

DATA FLOW:
1. Provisions isolated temporary directories and local bare Git remotes without external repo access.
2. Exercises ComplianceAuditor.audit_file, run_repo_ci_preflight, FleetCommander.execute_fleet_push,
   and run_fleet_audit across pass and fail scenarios.
3. Asserts blocking behavior on uncoordinated Dependabot configs, empty pytest collections, and failing tests.

KEY PARAMETERS:
- SQUAD_DIR: Root directory of 08-Squad-Agent.
"""

from os import environ as osEnviron
from pathlib import Path as pathPath
from subprocess import run as subprocessRun
from sys import path as sysPath
from tempfile import TemporaryDirectory as tempfileTemporaryDirectory
from unittest import TestCase as unittestTestCase, main as unittestMain
from unittest.mock import patch as mockPatch

SQUAD_DIR = pathPath(__file__).resolve().parent.parent
TOOLBOX_PY_DIR = SQUAD_DIR.parent.parent / "microservice-toolbox" / "python"
for _candidate in (str(TOOLBOX_PY_DIR), str(SQUAD_DIR)):
    if _candidate not in sysPath:
        sysPath.insert(0, _candidate)

import src.bootstrap as _bootstrap  # noqa: F401
from src.auditing.fleet_audit import run_fleet_audit
from src.auditing.validate_compliance import ComplianceAuditor
from src.fleet.ci_preflight import _build_clean_preflight_env, run_repo_ci_preflight
from src.fleet.fleet_commander import FleetCommander

# -----------------------------------------------------------------------------------------------


class TestCIPreflightAndDependabot(unittestTestCase):
    """Zone-1 tests for Dependabot compliance rules and CI-aligned pre-push preflight gates."""

    def test_dependabot_compliance_rule_flags_unignored_gomod_and_passes_hardened(self) -> None:
        """ComplianceAuditor flags gomod Dependabot configs missing central go/org ignores and accepts hardened configs."""
        with tempfileTemporaryDirectory() as tmpdir:
            root = pathPath(tmpdir).resolve()
            dep_path = root / ".github" / "dependabot.yml"
            dep_path.parent.mkdir(parents=True)

            # 1. Missing headers and missing ignore block
            dep_path.write_text(
                "version: 2\n"
                "updates:\n"
                '  - package-ecosystem: "gomod"\n'
                '    directory: "/"\n'
                "    schedule:\n"
                '      interval: "weekly"\n',
                encoding="utf-8",
            )
            auditor = ComplianceAuditor(workspace_root=root)
            bad_violations = auditor.audit_file(dep_path)
            bad_rules = {v["rule"] for v in bad_violations}
            self.assertIn("DEPENDABOT_HEADER_MISSING", bad_rules)
            self.assertIn("DEPENDABOT_UNCOORDINATED_GOMOD_POLICY", bad_rules)

            # 2. Hardened config with headers and central go + Bastien-Antigravity ignores passes cleanly
            dep_path.write_text(
                "# [FLEET-ARCHITECT] Standardized Dependabot\n"
                "# Sync-ID: 2026-12-24-GLOBAL-002\n"
                "version: 2\n"
                "updates:\n"
                '  - package-ecosystem: "gomod"\n'
                '    directory: "/"\n'
                "    schedule:\n"
                '      interval: "weekly"\n'
                "    ignore:\n"
                '      - dependency-name: "go"\n'
                '      - dependency-name: "toolchain"\n'
                '      - dependency-name: "github.com/Bastien-Antigravity/*"\n',
                encoding="utf-8",
            )
            ok_violations = auditor.audit_file(dep_path)
            self.assertEqual(ok_violations, [])

    # -------------------------------------------------------------------------------------------

    def test_ci_preflight_pytest_exit_code_5_fails_when_tests_exist_and_tolerates_package_only(self) -> None:
        """Exit code 5 fails fast when tests/ or test_*.py exists, passes with collected tests, and warns if package-only."""
        with tempfileTemporaryDirectory() as tmpdir, mockPatch.dict(
            osEnviron, {"FLEET_PREFLIGHT_ACTIVE": ""}, clear=False
        ):
            root = pathPath(tmpdir).resolve()

            # 1. Repo with tests/test_empty.py collecting 0 tests -> pytest exit 5 MUST FAIL
            empty_test_repo = root / "broken-collection-repo"
            (empty_test_repo / "tests").mkdir(parents=True)
            (empty_test_repo / "requirements.txt").write_text("# empty\n", encoding="utf-8")
            (empty_test_repo / "tests" / "test_empty.py").write_text("# intentionally defines zero test_* functions\n", encoding="utf-8")

            res_empty = run_repo_ci_preflight(repo_path=empty_test_repo, repo_name="broken-collection-repo")
            self.assertFalse(res_empty["passed"])
            self.assertTrue(any(e["rule"] == "PYTEST_NO_TESTS_COLLECTED" for e in res_empty["errors"]))

            # 2. Adding a passing test makes preflight pass
            (empty_test_repo / "tests" / "test_empty.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
            res_ok = run_repo_ci_preflight(repo_path=empty_test_repo, repo_name="broken-collection-repo")
            self.assertTrue(res_ok["passed"], res_ok["errors"])
            self.assertEqual(res_ok["errors"], [])

            # 3. Package-only dir with zero tests/ or test_*.py tolerates exit 5 with advisory
            pkg_only_repo = root / "pkg-only-repo"
            pkg_only_repo.mkdir(parents=True)
            (pkg_only_repo / "requirements.txt").write_text("# package only\n", encoding="utf-8")
            (pkg_only_repo / "helper.py").write_text("VALUE = 42\n", encoding="utf-8")

            res_pkg = run_repo_ci_preflight(repo_path=pkg_only_repo, repo_name="pkg-only-repo")
            self.assertTrue(res_pkg["passed"], res_pkg["errors"])
            self.assertTrue(any(a["rule"] == "PYTEST_NO_TESTS_FOUND" for a in res_pkg["advisories"]))

    # -------------------------------------------------------------------------------------------

    def test_fleet_commander_push_blocks_commit_when_pre_push_unit_tests_fail(self) -> None:
        """FleetCommander.execute_fleet_push must block git commit & push when CI preflight unit tests fail."""
        with tempfileTemporaryDirectory() as tmpdir, mockPatch.dict(
            osEnviron, {"FLEET_PREFLIGHT_ACTIVE": ""}, clear=False
        ):
            root = pathPath(tmpdir).resolve()
            remote_dir = root / "remote.git"
            repo_dir = root / "failing-py-svc"

            subprocessRun(["git", "init", "--bare", "-b", "develop", str(remote_dir)], check=True, capture_output=True)
            subprocessRun(["git", "init", "-b", "develop", str(repo_dir)], check=True, capture_output=True)
            subprocessRun(["git", "config", "user.email", "ci@bastien.local"], cwd=str(repo_dir), check=True)
            subprocessRun(["git", "config", "user.name", "Bastien CI"], cwd=str(repo_dir), check=True)
            subprocessRun(["git", "remote", "add", "origin", str(remote_dir)], cwd=str(repo_dir), check=True)

            (repo_dir / "requirements.txt").write_text("# base\n", encoding="utf-8")
            (repo_dir / "tests").mkdir(parents=True)
            (repo_dir / "tests" / "test_sample.py").write_text("def test_pass():\n    assert True\n", encoding="utf-8")
            subprocessRun(["git", "add", "."], cwd=str(repo_dir), check=True)
            subprocessRun(["git", "commit", "-m", "initial"], cwd=str(repo_dir), check=True, capture_output=True)
            subprocessRun(["git", "push", "-u", "origin", "develop"], cwd=str(repo_dir), check=True, capture_output=True)

            pre_head = subprocessRun(
                ["git", "rev-parse", "HEAD"], cwd=str(repo_dir), check=True, capture_output=True, text=True
            ).stdout.strip()

            # Break the unit test
            (repo_dir / "tests" / "test_sample.py").write_text("def test_pass():\n    assert False\n", encoding="utf-8")

            cmdr = FleetCommander(
                str(root),
                dry_run=False,
                target_repo="failing-py-svc",
                commit_msg="test: should be blocked",
                skip_dep_sync=True,
                skip_tests=False,
            )
            with mockPatch.object(cmdr, "audit_docs", return_value=True), \
                 mockPatch.object(cmdr, "validate_architecture", return_value=True), \
                 mockPatch.object(cmdr, "audit_isolation_zone", return_value=True), \
                 mockPatch.object(cmdr, "audit_code_and_tests", return_value=True):
                failures = cmdr.execute_fleet_push()

            self.assertEqual(failures, 1)
            post_head = subprocessRun(
                ["git", "rev-parse", "HEAD"], cwd=str(repo_dir), check=True, capture_output=True, text=True
            ).stdout.strip()
            self.assertEqual(post_head, pre_head, "Failed pre-push tests must block commit creation")

    # -------------------------------------------------------------------------------------------

    def test_fleet_audit_with_tests_gate_integration(self) -> None:
        """run_fleet_audit preserves the 6-gate schema by default and adds Gate 7 ('unit_tests') when with_tests=True."""
        with tempfileTemporaryDirectory() as tmpdir, mockPatch.dict(
            osEnviron, {"FLEET_PREFLIGHT_ACTIVE": ""}, clear=False
        ):
            repo_dir = pathPath(tmpdir).resolve() / "mini-py-repo"
            (repo_dir / "tests").mkdir(parents=True)
            (repo_dir / "requirements.txt").write_text("# mini\n", encoding="utf-8")
            (repo_dir / "tests" / "test_mini.py").write_text("def test_mini():\n    assert 2 * 2 == 4\n", encoding="utf-8")

            base_report = run_fleet_audit(target=repo_dir, is_fleet=False, with_tests=False)
            self.assertNotIn("unit_tests", base_report["gates"])

            full_report = run_fleet_audit(target=repo_dir, is_fleet=False, with_tests=True)
            self.assertIn("unit_tests", full_report["gates"])
            self.assertEqual(full_report["gates"]["unit_tests"]["status"], "pass")
            self.assertEqual(full_report["gates"]["unit_tests"]["total_errors"], 0)
            self.assertGreaterEqual(full_report["gates"]["unit_tests"]["suites_run"], 1)

    # -------------------------------------------------------------------------------------------

    def test_build_clean_preflight_env_strips_leaked_ffi_paths_and_prepends_local_libs(self) -> None:
        """_build_clean_preflight_env removes parent FFI overrides and prepends local shared-lib dirs."""
        with tempfileTemporaryDirectory() as tmpdir, mockPatch.dict(
            osEnviron,
            {
                "LIBDISTCONF_PATH": "/leaked/libunilog.dylib",
                "LIBUNILOG_PATH": "/leaked/libunilog.dylib",
                "CONFIG_PATH": "/leaked/standalone.yaml",
            },
            clear=False,
        ):
            repo_dir = pathPath(tmpdir).resolve() / "distributed-config"
            lib_dir = repo_dir / "distconf" / "libdistconf"
            lib_dir.mkdir(parents=True)
            (lib_dir / "libdistconf.dylib").write_bytes(b"stub")

            env = _build_clean_preflight_env(repo_path=repo_dir, workspace_root=pathPath(tmpdir).resolve())
            self.assertNotIn("LIBDISTCONF_PATH", env)
            self.assertNotIn("LIBUNILOG_PATH", env)
            self.assertNotIn("CONFIG_PATH", env)
            self.assertNotIn("DYLD_LIBRARY_PATH", env)
            self.assertIn(str(lib_dir.resolve()), env.get("LD_LIBRARY_PATH", ""))
            self.assertIn(str(lib_dir.resolve()), env.get("DYLD_FALLBACK_LIBRARY_PATH", ""))


if __name__ == "__main__":
    unittestMain()
