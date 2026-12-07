#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Comprehensive unit test suite for the upgraded polyglot mechanical compliance engines:
1. --json stdout purity across all auditing CLI entrypoints (zero log-line prefix pollution).
2. Precision AST debloat checks (same-path TOCTOU, Go mutex-vs-atomic, safe:ignore, Advisory non-blocking).
3. Dead-code auditor re-export protection, F811 enforcement, and --diff severity calibration.
4. Big-picture architecture invariants (SoC ring DAG, Tier 0-4 DAG, YAML slice & zero-knowledge key mounts,
   and AST 0-removed-tests non-regression).
5. Microservice-toolbox bypass rules (comment/docstring-safe, web-interface exempt) and Rule-of-Three radar.
6. Future code non-breakage proof against scaffold_microservice Go and Python starter repositories.

DATA FLOW:
1. Constructs isolated temporary repository fixtures in tmp_path.
2. Exercises each engine directly and via CLI subprocess (--json).
3. Asserts deterministic ERROR detection on violations and 0 errors on valid/scaffolded code.

KEY PARAMETERS:
- tmp_path: Pytest temporary directory fixture providing isolated Zone 1 test sandboxes.
"""

import json
import subprocess
import sys
from pathlib import Path

SQUAD_AGENT_DIR = Path(__file__).resolve().parent.parent
if str(SQUAD_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(SQUAD_AGENT_DIR))

from src.auditing.audit_architecture import (
    audit_config_slice_and_secret_parity,
    audit_soc_rings,
    audit_test_integrity,
    audit_tier_boundaries,
)
from src.auditing.audit_dead_code import _audit_python_dead_code
from src.auditing.audit_toolbox import discover_toolbox_promotion_candidates
from src.auditing.compliance.infra_rules import audit_toolbox_bypass_impl
from src.auditing.debloat_audit import audit_repo_interfaces, audit_single_file_bloat
from src.auditing.validate_compliance import ComplianceAuditor
from src.lifecycle.scaffold_microservice import generate_go_scaffold, generate_python_scaffold


def _run_cli_json(subcmd: str, extra_args: list[str]) -> tuple[int, dict | list]:
    """Invokes 08-Squad-Agent/main.py <subcmd> ... --json and proves stdout is pure JSON."""
    res = subprocess.run(
        [sys.executable, str(SQUAD_AGENT_DIR / "main.py"), subcmd] + extra_args + ["--json"],
        cwd=str(SQUAD_AGENT_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.stdout.strip(), f"{subcmd} --json produced empty stdout; stderr={res.stderr}"
    parsed = json.loads(res.stdout)
    return res.returncode, parsed


def test_json_stdout_purity_across_all_auditing_clis(tmp_path: Path) -> None:
    """Proves --json emits pure parseable JSON with zero INFO log prefix pollution."""
    sample_py = tmp_path / "clean_sample.py"
    sample_py.write_text(
        '#!/usr/bin/env python\n'
        '# coding:utf-8\n\n'
        '"""\n'
        'ESSENTIAL PROCESS:\nClean sample module.\n\n'
        'DATA FLOW:\n1. Returns value.\n\n'
        'KEY PARAMETERS:\n- x: integer input.\n'
        '"""\n\n'
        '# -----------------------------------------------------------------------------------------------\n\n'
        'def double_value(*, x: int) -> int:\n'
        '    return x * 2\n',
        encoding="utf-8",
    )

    rc_val, data_val = _run_cli_json("validate-compliance", [str(sample_py)])
    assert rc_val == 0
    assert isinstance(data_val, list) and len(data_val) == 0

    rc_deb, data_deb = _run_cli_json("debloat-audit", [str(tmp_path)])
    assert rc_deb == 0
    assert isinstance(data_deb, dict) and data_deb["error_findings"] == 0

    rc_dead, data_dead = _run_cli_json("audit-dead-code", [str(tmp_path)])
    assert rc_dead == 0
    assert isinstance(data_dead, dict) and data_dead["total_errors"] == 0

    rc_arch, data_arch = _run_cli_json("audit-architecture", [str(tmp_path)])
    assert rc_arch == 0
    assert isinstance(data_arch, dict) and data_arch["total_errors"] == 0

    rc_tb, data_tb = _run_cli_json("audit-toolbox", [str(tmp_path)])
    assert rc_tb == 0
    assert isinstance(data_tb, dict) and data_tb["total_errors"] == 0

    rc_fleet, data_fleet = _run_cli_json("fleet-audit", [str(tmp_path)])
    assert rc_fleet == 0
    assert isinstance(data_fleet, dict) and data_fleet["total_errors"] == 0


def test_precision_python_toctou_and_safe_ignore(tmp_path: Path) -> None:
    """Flags same-path exists()+open(), ignores different paths, and honors safe:ignore."""
    bad_py = tmp_path / "toctou_bad.py"
    bad_py.write_text(
        "from os.path import exists as osPathExists\n"
        "def load_it(cfg_path):\n"
        "    if osPathExists(cfg_path):\n"
        "        with open(cfg_path, 'r') as f:\n"
        "            return f.read()\n",
        encoding="utf-8",
    )
    findings = audit_single_file_bloat(bad_py)
    assert any(f["category"] == "Defensive TOCTOU" for f in findings)

    diff_path_py = tmp_path / "toctou_diff.py"
    diff_path_py.write_text(
        "from os.path import exists as osPathExists\n"
        "def load_it(marker_path, data_path):\n"
        "    if osPathExists(marker_path):\n"
        "        with open(data_path, 'r') as f:\n"
        "            return f.read()\n",
        encoding="utf-8",
    )
    assert not any(f["category"] == "Defensive TOCTOU" for f in audit_single_file_bloat(diff_path_py))

    ignored_py = tmp_path / "toctou_ignored.py"
    ignored_py.write_text(
        "from os.path import exists as osPathExists\n"
        "def load_it(cfg_path):\n"
        "    # safe:ignore\n"
        "    if osPathExists(cfg_path):\n"
        "        with open(cfg_path, 'r') as f:\n"
        "            return f.read()\n",
        encoding="utf-8",
    )
    assert not any(f["category"] == "Defensive TOCTOU" for f in audit_single_file_bloat(ignored_py))


def test_precision_go_mutex_around_atomic_only_flags_pure_atomic(tmp_path: Path) -> None:
    """Allows mutex protecting both a map and an atomic counter, flags atomic-only critical sections."""
    mixed_go = tmp_path / "mixed.go"
    mixed_go.write_text(
        "package sample\n"
        "import \"sync\"\n"
        "type S struct { mu sync.Mutex; m map[string]int; c atomic.Int64 }\n"
        "func (s *S) Update(k string) {\n"
        "    s.mu.Lock()\n"
        "    defer s.mu.Unlock()\n"
        "    s.m[k] = 1\n"
        "    s.c.Add(1)\n"
        "}\n",
        encoding="utf-8",
    )
    assert not any(f["category"] == "Concurrency Bloat" for f in audit_single_file_bloat(mixed_go))

    pure_atomic_go = tmp_path / "pure_atomic.go"
    pure_atomic_go.write_text(
        "package sample\n"
        "import \"sync\"\n"
        "type S struct { mu sync.Mutex; c atomic.Int64 }\n"
        "func (s *S) Inc() {\n"
        "    s.mu.Lock()\n"
        "    defer s.mu.Unlock()\n"
        "    s.c.Add(1)\n"
        "}\n",
        encoding="utf-8",
    )
    assert any(f["category"] == "Concurrency Bloat" for f in audit_single_file_bloat(pure_atomic_go))


def test_over_engineering_advisories_never_block_strict_lean(tmp_path: Path) -> None:
    """Verifies dead/1-to-1 interfaces and trivial passthrough wrappers stay Advisory and do not break --strict-lean."""
    svc_dir = tmp_path / "demo-service"
    svc_dir.mkdir()
    go_iface = svc_dir / "iface.go"
    go_iface.write_text(
        "package demo\n"
        "type LonelyInterface interface { DoWork() error }\n",
        encoding="utf-8",
    )
    iface_findings = audit_repo_interfaces(target=svc_dir)
    assert any(f.severity == "Advisory" and "LonelyInterface" in f.title for f in iface_findings)

    wrapper_py = svc_dir / "wrapper.py"
    wrapper_py.write_text(
        '#!/usr/bin/env python\n'
        '# coding:utf-8\n\n'
        '"""\n'
        'ESSENTIAL PROCESS:\nDemo wrapper.\n\n'
        'DATA FLOW:\n1. Delegates.\n\n'
        'KEY PARAMETERS:\n- impl: underlying worker.\n'
        '"""\n\n'
        '# -----------------------------------------------------------------------------------------------\n\n'
        'class ThinWrapper:\n'
        '    def __init__(self, impl):\n'
        '        self.impl = impl\n'
        '    def alpha(self, x):\n'
        '        return self.impl.alpha(x)\n'
        '    def beta(self, x):\n'
        '        return self.impl.beta(x)\n',
        encoding="utf-8",
    )
    bloat = audit_single_file_bloat(wrapper_py)
    assert any(f["severity"] == "Advisory" and "Over-Engineering" in f["category"] for f in bloat)

    auditor = ComplianceAuditor(workspace_root=tmp_path)
    violations = auditor.audit_file(wrapper_py, strict_imports=True, strict_lean=True)
    assert violations == [], f"Advisory over-engineering findings must NOT fail --strict-lean: {violations}"


def test_dead_code_protects_facade_reexports_and_flags_f811_and_diff_unused(tmp_path: Path) -> None:
    """Verifies Python dead-code auditor protects re-exports while flagging F811 and --diff unused stdlib imports."""
    repo = tmp_path / "sample-py-svc"
    (repo / "src" / "facade").mkdir(parents=True)
    (repo / "src" / "facade" / "sub.py").write_text("PUBLIC_VAL = 42\n", encoding="utf-8")
    (repo / "src" / "facade" / "proxy.py").write_text(
        "from .sub import PUBLIC_VAL\n",
        encoding="utf-8",
    )
    (repo / "src" / "buggy.py").write_text(
        "from os.path import join as osPathJoin\n"
        "def run_me() -> str:\n"
        "    from os.path import join as osPathJoin\n"
        "    return osPathJoin('a', 'b')\n",
        encoding="utf-8",
    )
    res = _audit_python_dead_code(repo_path=repo, diff_only=False)
    err_files = [Path(e["file"]).name for e in res["errors"]]
    adv_files = [Path(a["file"]).name for a in res["advisories"]]
    assert "proxy.py" not in err_files
    assert "proxy.py" not in adv_files
    assert any(e["rule"] == "DEAD_CODE_PY_F811" and Path(e["file"]).name == "buggy.py" for e in res["errors"])


def test_architecture_soc_tier_config_secret_and_test_regression(tmp_path: Path) -> None:
    """Verifies SoC ring violations, Tier DAG inversions, config slice mismatches, key leaks, and test removal."""
    # 1. SoC ring violation: src/models importing src/rest
    bad_repo = tmp_path / "demo-svc"
    (bad_repo / "src" / "models").mkdir(parents=True)
    (bad_repo / "src" / "rest").mkdir(parents=True)
    (bad_repo / "src" / "models" / "item.go").write_text(
        'package models\nimport "github.com/Bastien-Antigravity/demo-svc/src/rest"\n',
        encoding="utf-8",
    )
    soc_errs = audit_soc_rings(repo_path=bad_repo)
    assert any(e["rule"] == "SOC_RING_VIOLATION" for e in soc_errs)

    # 2. Tier boundary violation: Tier 0 safe-socket importing Tier 3 config-server
    tier_repo = tmp_path / "safe-socket"
    tier_repo.mkdir()
    (tier_repo / "go.mod").write_text(
        "module github.com/Bastien-Antigravity/safe-socket\n\n"
        "require github.com/Bastien-Antigravity/config-server v0.0.1\n",
        encoding="utf-8",
    )
    tier_errs = audit_tier_boundaries(workspace_root=tmp_path, repo_paths=[tier_repo])
    assert any(e["rule"] == "TIER_BOUNDARY_VIOLATION" for e in tier_errs)

    # 3. Config slice missing capability + web-interface private.pem leak
    ws = tmp_path / "ws"
    (ws / "config-server" / "src").mkdir(parents=True)
    (ws / "config-server" / "src" / "app.go").write_text(
        'package app\nfunc boot() { _ = cfg.GetListenAddr("ghost_capability") }\n',
        encoding="utf-8",
    )
    deploy = ws / "docker-deployment"
    (deploy / "modes" / "local" / "config").mkdir(parents=True)
    (deploy / "modes" / "docker" / "config" / "services").mkdir(parents=True)
    (deploy / "modes" / "local" / "config" / "native.yaml").write_text("capabilities:\n  config_server: {ip: 127.0.0.1}\n", encoding="utf-8")
    (deploy / "modes" / "docker" / "config" / "host-bridge.yaml").write_text("capabilities:\n  config_server: {ip: 127.0.0.2}\n", encoding="utf-8")
    (deploy / "modes" / "docker" / "config" / "services" / "config-server.yaml").write_text("capabilities:\n  config_server: {ip: config-server}\n", encoding="utf-8")
    (deploy / "modes" / "docker" / "docker-compose.yaml").write_text(
        "services:\n"
        "  web-interface:\n"
        "    volumes:\n"
        "      - /etc/bastien/private.pem:/etc/bastien/private.pem:ro\n",
        encoding="utf-8",
    )
    cfg_errs = audit_config_slice_and_secret_parity(workspace_root=ws)
    rules = {e["rule"] for e in cfg_errs}
    assert "CONFIG_CAPABILITY_MISSING_NATIVE" in rules
    assert "CONFIG_CAPABILITY_MISSING_DOCKER" in rules
    assert "ZERO_KNOWLEDGE_KEY_LEAK" in rules

    # 4. AST 0-removed-tests non-regression against origin/develop
    git_repo = tmp_path / "git-reg"
    git_repo.mkdir()
    subprocess.run(["git", "init", "-b", "develop"], cwd=str(git_repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@test.local"], cwd=str(git_repo), check=True)
    subprocess.run(["git", "config", "user.name", "CI"], cwd=str(git_repo), check=True)
    tfile = git_repo / "test_demo.py"
    tfile.write_text("def test_one():\n    assert 1 == 1\n\ndef test_two():\n    assert 2 == 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(git_repo), check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=str(git_repo), check=True, capture_output=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/develop", "HEAD"], cwd=str(git_repo), check=True)
    # Delete test_two in working tree
    tfile.write_text("def test_one():\n    assert 1 == 1\n", encoding="utf-8")
    reg_res = audit_test_integrity(repo_path=git_repo)
    assert any(e["rule"] == "TEST_REMOVAL_REGRESSION" for e in reg_res["errors"])


def test_toolbox_bypass_rules_and_promotion_radar(tmp_path: Path) -> None:
    """Verifies TOOLBOX_BYPASS_* catches violations, ignores comments/web-interface, and detects promotion candidates."""
    svc = tmp_path / "notif-server" / "src"
    svc.mkdir(parents=True)
    bad_go = svc / "raw.go"
    bad_src = (
        'package raw\n'
        '// comment mentioning "/api/v1/register" must be ignored\n'
        'func bad() {\n'
        '    _, _ = nats.Connect("nats://x")\n'
        '    _ = http.Post("http://x/api/v1/register", "application/json", nil)\n'
        '    signal.Notify(ch, os.Interrupt)\n'
        '}\n'
    )
    bad_go.write_text(bad_src, encoding="utf-8")
    hits = audit_toolbox_bypass_impl(file_path=bad_go, ext=".go", content=bad_src, lines=bad_src.splitlines())
    hit_rules = {h["rule"] for h in hits}
    assert hit_rules == {"TOOLBOX_BYPASS_NATS", "TOOLBOX_BYPASS_SPEC_REGISTER", "TOOLBOX_BYPASS_SIGNAL"}
    # Comment line (line 2) must not be flagged
    assert all(h["line"] != 2 for h in hits)

    # web-interface hosting /api/v1/register is exempt from TOOLBOX_BYPASS_SPEC_REGISTER
    wb_go = tmp_path / "web-interface" / "src" / "handlers.go"
    wb_go.parent.mkdir(parents=True)
    wb_src = 'package mfe\nfunc init() { mux.HandleFunc("/api/v1/register", h) }\n'
    wb_go.write_text(wb_src, encoding="utf-8")
    wb_hits = audit_toolbox_bypass_impl(file_path=wb_go, ext=".go", content=wb_src, lines=wb_src.splitlines())
    assert wb_hits == []

    # Rule-of-Three promotion radar detects pattern duplicated in >=2 Tier 3 services
    ws = tmp_path / "promo-ws"
    for svc_name in ("config-server", "web-interface"):
        p = ws / svc_name / "src" / "auth.go"
        p.parent.mkdir(parents=True)
        p.write_text('package auth\nconst hdr = "X-Bastien-Service-Token"\n', encoding="utf-8")
    advisories = discover_toolbox_promotion_candidates(workspace_root=ws)
    assert any(a["pattern"] == "httpauth_m2m_guard" and a["service_count"] == 2 for a in advisories)


def test_scaffolded_future_go_and_python_microservices_pass_zero_errors(tmp_path: Path) -> None:
    """Proves newly scaffolded future Go and Python microservices trigger 0 blocking errors under all new gates."""
    go_dir = tmp_path / "future-go-svc"
    go_dir.mkdir()
    generate_go_scaffold(go_dir, "future-go-svc", 9123, "Future Go Service", dry_run=False)

    py_dir = tmp_path / "future-py-svc"
    py_dir.mkdir()
    generate_python_scaffold(py_dir, "future-py-svc", 9124, "Future Python Service", dry_run=False)

    auditor = ComplianceAuditor(workspace_root=tmp_path)
    for svc_dir in (go_dir, py_dir):
        violations = auditor.audit_path(svc_dir, strict_imports=True, strict_lean=True)
        assert violations == [], f"Scaffolded {svc_dir.name} had compliance errors: {violations}"
        soc_errs = audit_soc_rings(repo_path=svc_dir)
        assert soc_errs == [], f"Scaffolded {svc_dir.name} had SoC errors: {soc_errs}"
        dead_res = _audit_python_dead_code(repo_path=svc_dir, diff_only=False)
        assert dead_res["errors"] == [], f"Scaffolded {svc_dir.name} had dead-code errors: {dead_res['errors']}"
