#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Acceptance tests verifying strict local .venv enforcement across entrypoints, Makefiles,
and Git hooks, alongside AST path-portability compliance (PYTHON_MANUAL_PATH_SEPARATOR_NORMALIZATION)
and cross-OS Windows/POSIX path handling.

DATA FLOW:
1. Generates temporary Python service scaffolds, temporary .venv environments, and temp Git repos.
2. Executes subprocesses to verify missing-.venv failure, present-.venv re-execution, Makefile
   local-interpreter enforcement, and Git hook .venv enforcement.
3. Exercises ComplianceAuditor AST rules on positive violations and non-filesystem false-positive cases.
4. Verifies PureWindowsPath and Sovereignty path handling across Windows and POSIX inputs.

KEY PARAMETERS:
- None (self-contained Zone-1 unit tests using tempfile directories).
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import patch as mock_patch

SQUAD_AGENT_DIR = Path(__file__).resolve().parent.parent
if str(SQUAD_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(SQUAD_AGENT_DIR))

from src.auditing.audit_toolbox import audit_microservice_startup_contract, discover_fleet_microservices
from src.auditing.debloat_audit import normalize_debloat_file_path
from src.auditing.validate_compliance import ComplianceAuditor
from src.fleet.ci_preflight import run_repo_ci_preflight
from src.lib.sovereignty import Sovereignty
from src.lifecycle.install_git_hooks import build_hooks_map
from src.lifecycle.scaffold_microservice import (
    generate_common_files,
    generate_cpp_scaffold,
    generate_go_scaffold,
    generate_python_scaffold,
    generate_rust_scaffold,
)


class TestVenvAndPathCompliance(unittest.TestCase):
    """Acceptance suite covering Priorities 1–5."""

    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="venv_path_accept_"))
        self.auditor = ComplianceAuditor(workspace_root=self.tmp_dir)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # -----------------------------------------------------------------------------------------------

    def test_start_scaffolded_python_and_makefile_without_venv_fails_clearly(self):
        """Acceptance #1 & #3: Starting generated main.py or Makefile test/verify without .venv fails with setup guidance."""
        svc_dir = self.tmp_dir / "no-venv-svc"
        generate_python_scaffold(svc_dir, "no-venv-svc", 18401, "Test no-venv", dry_run=False)
        generate_common_files(svc_dir, "no-venv-svc", "python", 18401, "Test no-venv", dry_run=False)

        # Launch with base system Python (no .venv present)
        base_py = Path(sys.base_prefix) / ("Scripts/python.exe" if os.name == "nt" else "bin/python3")
        py_exec = str(base_py) if base_py.is_file() else sys.executable
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV", "_BASTIEN_VENV_REEXEC")}

        res_main = subprocess.run(
            [py_exec, str(svc_dir / "main.py")],
            cwd=str(svc_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(res_main.returncode, 0)
        self.assertIn("make setup", res_main.stderr)

        res_make = subprocess.run(
            ["make", "test"],
            cwd=str(svc_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(res_make.returncode, 0)
        self.assertIn("make setup", res_make.stderr)

    # -----------------------------------------------------------------------------------------------

    def test_start_with_real_venv_reexecs_and_selects_local_interpreter(self):
        """Acceptance #2: Launching a bootstrapped entrypoint from outside .venv re-execs into local .venv."""
        app_dir = self.tmp_dir / "real-venv-svc"
        app_dir.mkdir(parents=True)
        (app_dir / "requirements.txt").write_text("# empty\n", encoding="utf-8")

        # Create a real lightweight local .venv without pip for speed and offline determinism
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(app_dir / ".venv")],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )

        # Install a tiny stub microservice_toolbox.utils.bootstrap inside the temp .venv site-packages
        # so the entrypoint exercises the exact scaffolded try/except re-exec handoff without external deps.
        venv_dir = app_dir / ".venv"
        if os.name == "nt":
            sp_dir = venv_dir / "Lib" / "site-packages"
        else:
            sp_dir = next((venv_dir / "lib").glob("python*/site-packages"))
        stub_pkg = sp_dir / "microservice_toolbox" / "utils"
        stub_pkg.mkdir(parents=True, exist_ok=True)
        (sp_dir / "microservice_toolbox" / "__init__.py").write_text("", encoding="utf-8")
        (stub_pkg / "__init__.py").write_text("", encoding="utf-8")
        (stub_pkg / "bootstrap.py").write_text(
            "import pathlib, sys\n"
            "def bootstrap_microservice(file_path, app_name='app'):\n"
            "    print(f'ACTIVE_PREFIX={pathlib.Path(sys.prefix).resolve()}')\n",
            encoding="utf-8",
        )

        probe_entry = app_dir / "main.py"
        probe_entry.write_text(
            "from os import environ as osEnviron, execl as osExecl, name as osName\n"
            "from pathlib import Path as pathPath\n"
            "from sys import argv as sysArgv, base_prefix as sysBasePrefix, exit as sysExit, prefix as sysPrefix, stderr as sysStderr\n"
            "_venv_dir = pathPath(__file__).resolve().parent / '.venv'\n"
            "if pathPath(sysPrefix).resolve() != _venv_dir.resolve():\n"
            "    _venv_py = (_venv_dir / 'Scripts' / 'python.exe') if osName == 'nt' else (_venv_dir / 'bin' / 'python')\n"
            "    if _venv_py.is_file() and osEnviron.get('_BASTIEN_VENV_REEXEC') != str(_venv_dir.resolve()):\n"
            "        osEnviron['_BASTIEN_VENV_REEXEC'] = str(_venv_dir.resolve())\n"
            "        osEnviron.pop('PYTHONPATH', None)\n"
            "        osExecl(str(_venv_py), str(_venv_py), *sysArgv)\n"
            "    if not (pathPath(sysPrefix) != pathPath(sysBasePrefix) and (_venv_dir / 'pyvenv.cfg').is_file()):\n"
            "        sysStderr.write('ERROR: missing .venv. Run make setup\\n')\n"
            "        sysExit(1)\n"
            "from microservice_toolbox.utils.bootstrap import bootstrap_microservice\n"
            "bootstrap_microservice(__file__, app_name='real-venv-svc')\n",
            encoding="utf-8",
        )

        base_py = Path(sys.base_prefix) / ("Scripts/python.exe" if os.name == "nt" else "bin/python3")
        py_exec = str(base_py) if base_py.is_file() else sys.executable
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV", "_BASTIEN_VENV_REEXEC")}

        res = subprocess.run(
            [py_exec, str(probe_entry)],
            cwd=str(app_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, f"Expected re-exec success, got stderr: {res.stderr}")
        self.assertIn(f"ACTIVE_PREFIX={venv_dir.resolve()}", res.stdout)

    # -----------------------------------------------------------------------------------------------

    def test_git_hooks_enforce_local_venv_and_standalone_squad_layout(self):
        """Acceptance #4: Git hooks never fall back to global python3 and support standalone squad-agent-brain."""
        hooks_map = build_hooks_map(is_vault_repo=False)
        pre_commit = hooks_map["pre-commit"]
        self.assertNotIn('PY_BIN="python3"', pre_commit)
        self.assertIn("make -C", pre_commit)

        # Simulate a standalone squad-agent-brain repo WITHOUT .venv
        repo_dir = self.tmp_dir / "squad-agent-brain"
        (repo_dir / "src" / "auditing").mkdir(parents=True)
        (repo_dir / "main.py").write_text("print('stub')\n", encoding="utf-8")
        (repo_dir / "src" / "auditing" / "validate_compliance.py").write_text("# stub\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=str(repo_dir), check=True)

        hook_path = repo_dir / ".git" / "hooks" / "pre-commit"
        hook_path.write_text(pre_commit, encoding="utf-8")
        os.chmod(hook_path, os.stat(hook_path).st_mode | stat.S_IEXEC)

        # 1. Without .venv -> hook must fail clearly and NOT invoke global python3
        res_missing = subprocess.run(
            [str(hook_path)],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(res_missing.returncode, 0)
        self.assertIn("Local virtual environment missing", res_missing.stderr)

        # 2. With fake .venv/bin/python -> hook invokes ONLY that .venv interpreter on $REPO_TOP/main.py
        marker_file = repo_dir / "invoked_by_venv.log"
        fake_py = repo_dir / ".venv" / "bin" / "python"
        fake_py.parent.mkdir(parents=True, exist_ok=True)
        fake_py.write_text(
            f"#!/bin/sh\necho \"$0 $*\" >> \"{marker_file}\"\nexit 0\n",
            encoding="utf-8",
        )
        os.chmod(fake_py, os.stat(fake_py).st_mode | stat.S_IEXEC)

        res_ok = subprocess.run(
            [str(hook_path)],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res_ok.returncode, 0, f"Hook failed with .venv present: {res_ok.stderr}")
        invocations = marker_file.read_text(encoding="utf-8")
        self.assertIn(str(fake_py), invocations)
        self.assertIn("validate-compliance", invocations)
        self.assertIn("audit-secret-leakage", invocations)

    # -----------------------------------------------------------------------------------------------

    def test_path_compliance_catches_manual_normalization_and_top_level_climbing(self):
        """Acceptance #6 & #7: AST rules flag manual path separator normalization and top-level .parents sys.path climbing."""
        bad_file = self.tmp_dir / "bad_paths.py"
        bad_file.write_text(
            '#!/usr/bin/env python\n'
            '# coding:utf-8\n\n'
            '"""\nESSENTIAL PROCESS:\nBad path demo.\n\nDATA FLOW:\n1. Demo.\n\nKEY PARAMETERS:\n- p: path.\n"""\n\n'
            'from os import sep as osSep\n'
            'from pathlib import Path as pathPath\n'
            'from sys import path as sysPath\n\n'
            'for _ancestor in pathPath(__file__).resolve().parents:\n'
            '    sysPath.append(str(_ancestor))\n\n'
            '# -----------------------------------------------------------------------------------------------\n\n'
            'def normalize_bad(raw: str, root: pathPath) -> tuple:\n'
            '    a = raw.replace("\\\\", "/")\n'
            '    b = raw.replace(osSep, "/")\n'
            '    c = raw.split("\\\\")\n'
            '    d = raw.split(osSep)\n'
            '    e = str(root.resolve()) + "/config/settings.yaml"\n'
            '    f = raw + osSep + "child"\n'
            '    return a, b, c, d, e, f\n',
            encoding="utf-8",
        )
        violations = self.auditor.audit_file(bad_file, strict_imports=True)
        rules = [v["rule"] for v in violations]
        self.assertIn("LEGACY_PATH_CLIMBING", rules)
        self.assertEqual(rules.count("PYTHON_MANUAL_PATH_SEPARATOR_NORMALIZATION"), 6)

    # -----------------------------------------------------------------------------------------------

    def test_path_compliance_has_zero_false_positives_for_urls_docker_git_and_obsidian(self):
        """Acceptance #8: Forward slashes in URLs, routes, Docker paths, Git refs, and wikilinks are allowed."""
        good_file = self.tmp_dir / "good_paths.py"
        good_file.write_text(
            '#!/usr/bin/env python\n'
            '# coding:utf-8\n\n'
            '"""\nESSENTIAL PROCESS:\nValid URL, Docker, Git, and pathlib usage.\n\nDATA FLOW:\n1. Demo.\n\nKEY PARAMETERS:\n- None.\n"""\n\n'
            'from pathlib import Path as pathPath, PureWindowsPath as pathPureWindowsPath\n\n'
            '# -----------------------------------------------------------------------------------------------\n\n'
            'def build_refs(root: pathPath, raw_win: str) -> dict:\n'
            '    cfg = (root / "config" / "settings.yaml").relative_to(root).as_posix()\n'
            '    parsed_win = pathPureWindowsPath(raw_win).as_posix()\n'
            '    route = "/api/v1/health"\n'
            '    url = "https://github.com/Bastien-Antigravity/microservice-toolbox.git"\n'
            '    docker_bin = "/app/.venv/bin/python"\n'
            '    git_branch = "refs/heads/develop".split("/")[-1]\n'
            '    wikilink = "[[06-Microservices/Microservice-Toolbox-Hub]]"\n'
            '    cleaned_text = "foo_bar".replace("_", "-")\n'
            '    return {\n'
            '        "cfg": cfg,\n'
            '        "win": parsed_win,\n'
            '        "route": route,\n'
            '        "url": url,\n'
            '        "docker": docker_bin,\n'
            '        "branch": git_branch,\n'
            '        "link": wikilink,\n'
            '        "text": cleaned_text,\n'
            '    }\n',
            encoding="utf-8",
        )
        violations = self.auditor.audit_file(good_file, strict_imports=True, strict_lean=True)
        self.assertEqual(violations, [], f"Unexpected false positives: {violations}")

    # -----------------------------------------------------------------------------------------------

    def test_cross_os_windows_and_posix_path_handling(self):
        """Acceptance #9 & #10: Windows paths on POSIX and POSIX paths on Windows normalize and validate identically."""
        # Windows paths parsed on Linux/macOS via PureWindowsPath
        win_rel = PureWindowsPath(r"src\core\controller.py")
        self.assertEqual(win_rel.as_posix(), "src/core/controller.py")
        self.assertEqual(win_rel.parts, ("src", "core", "controller.py"))

        win_drive = PureWindowsPath(r"C:\Users\dev\secret.py")
        self.assertTrue(bool(win_drive.anchor))
        win_unc = PureWindowsPath(r"\\server\share\file.py")
        self.assertTrue(bool(win_unc.anchor))
        win_trav = PureWindowsPath(r"src\..\secret.py")
        self.assertIn("..", win_trav.parts)

        # POSIX paths parsed cross-OS via PureWindowsPath
        posix_rel = PureWindowsPath("src/core/controller.py")
        self.assertEqual(posix_rel.as_posix(), "src/core/controller.py")
        self.assertFalse(bool(posix_rel.anchor))
        self.assertEqual(posix_rel.parts, ("src", "core", "controller.py"))

        # Debloat relative normalizer handles Windows separators cleanly
        self.assertEqual(
            normalize_debloat_file_path(file_path=r"obsidian-brain\08-Squad-Agent\main.py", workspace_root=self.tmp_dir),
            "obsidian-brain/08-Squad-Agent/main.py",
        )

        # Sovereignty frontmatter validator rejects Windows drive paths & traversal on POSIX
        sov = Sovereignty(workspace_root=self.tmp_dir)
        valid_md = "---\nmicroservice: svc\ntype: note\nstatus: active\nsource_path: src/core/controller.py\n---\nBody\n"
        bad_win_drive = "---\nmicroservice: svc\ntype: note\nstatus: active\nsource_path: C:\\Users\\dev\\secret.py\n---\nBody\n"
        bad_win_trav = "---\nmicroservice: svc\ntype: note\nstatus: active\nsource_path: src\\..\\secret.py\n---\nBody\n"
        self.assertTrue(sov.validate_frontmatter(valid_md, "valid.md"))
        self.assertFalse(sov.validate_frontmatter(bad_win_drive, "drive.md"))
        self.assertFalse(sov.validate_frontmatter(bad_win_trav, "trav.md"))

    # -----------------------------------------------------------------------------------------------

    def test_ci_preflight_flags_missing_venv_for_executable_python_app(self):
        """Priority 4/5: CI preflight fails fast with PREFLIGHT_PYTHON_VENV_MISSING when an app has main.py and no .venv."""
        app_repo = self.tmp_dir / "missing-venv-app"
        app_repo.mkdir(parents=True)
        (app_repo / "requirements.txt").write_text("# deps\n", encoding="utf-8")
        (app_repo / "main.py").write_text("def main():\n    pass\n", encoding="utf-8")

        with mock_patch.dict(os.environ, {"FLEET_PREFLIGHT_ACTIVE": ""}, clear=False):
            res = run_repo_ci_preflight(repo_path=app_repo, repo_name="missing-venv-app")

        self.assertFalse(res["passed"])
        self.assertTrue(
            any(err["rule"] == "PREFLIGHT_PYTHON_VENV_MISSING" for err in res["errors"]),
            f"Expected PREFLIGHT_PYTHON_VENV_MISSING error, got: {res['errors']}",
        )

    # -----------------------------------------------------------------------------------------------

    def test_microservice_startup_contract_gate_passes_all_scaffolds_and_flags_violations(self):
        """Phase 4: Scaffolded Go/Python/Rust/C++ services satisfy startup contract; raw load_config fails fast."""
        for lang, gen_fn in (
            ("go", generate_go_scaffold),
            ("python", generate_python_scaffold),
            ("rust", generate_rust_scaffold),
            ("cpp", generate_cpp_scaffold),
        ):
            svc_dir = self.tmp_dir / f"startup-{lang}-svc"
            gen_fn(svc_dir, f"startup-{lang}-svc", 18450, f"Startup test {lang}", dry_run=False)
            errs = audit_microservice_startup_contract(repo_path=svc_dir)
            self.assertEqual(errs, [], f"Scaffolded {lang} service failed startup contract: {errs}")

        # Python service missing init_microservice and hardcoding load_config("standalone") must fail both rules
        bad_py_repo = self.tmp_dir / "bad-startup-py"
        bad_py_repo.mkdir(parents=True)
        (bad_py_repo / "main.py").write_text(
            '#!/usr/bin/env python\n'
            '# coding:utf-8\n'
            'from microservice_toolbox.config.loader import load_config as toolboxLoadConfig\n'
            'def main():\n'
            '    cfg = toolboxLoadConfig("standalone")\n'
            '    return cfg\n',
            encoding="utf-8",
        )
        bad_errs = audit_microservice_startup_contract(repo_path=bad_py_repo)
        bad_rules = {e["rule"] for e in bad_errs}
        self.assertIn("TOOLBOX_STARTUP_MISSING", bad_rules)
        self.assertIn("TOOLBOX_STARTUP_HARDCODED_PROFILE", bad_rules)

        # Active fleet microservices discovered dynamically must include 08-Squad-Agent & 09-RAG-Engine
        vault_root = SQUAD_AGENT_DIR.parent
        ws_root = vault_root.parent
        if (vault_root / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json").is_file():
            discovered = discover_fleet_microservices(vault_root=vault_root, workspace_root=ws_root)
            names = {p.name for p in discovered}
            self.assertIn("08-Squad-Agent", names)
            self.assertIn("09-RAG-Engine", names)
            self.assertNotIn("10-Agent-Factory", names)


if __name__ == "__main__":
    unittest.main()
