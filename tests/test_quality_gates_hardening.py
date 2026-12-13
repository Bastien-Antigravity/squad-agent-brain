#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Regression unit tests for hardened 08-Squad-Agent quality engines, sovereignty protections,
REST command runner allowlist, and secret leakage auditor bounds.

DATA FLOW:
1. Constructs isolated temporary repositories and FastAPI test clients (Zone 1 CI-safe).
2. Exercises audit_dead_code, debloat_audit, Sovereignty, SquadRESTHandler, and SecretLeakAuditor.
3. Asserts blocking ERROR behavior on F821/SyntaxError, collision-free debloat keys,
   11-Code-Doc/read-only safety, REST HTTP 403 allowlist enforcement, and bounded log reporting.

KEY PARAMETERS:
- tmp_path: Pytest isolated temporary directory fixture.
"""

from datetime import datetime as dtDateTime, timezone as dtTimezone
from json import loads as jsonLoads
from pathlib import Path as pathlibPath
from unittest.mock import MagicMock as mockMagicMock

from fastapi import FastAPI as fastapiFastAPI
from fastapi.testclient import TestClient as fastapiTestClient

from src.auditing.audit_dead_code import audit_repository_dead_code
from src.auditing.audit_secret_leakage import SecretLeakAuditor
from src.auditing.compliance.manifest_rules import (
    CANONICAL_GO_VERSION,
    audit_go_mod_impl,
    audit_python_manifest_impl,
)
from src.auditing.debloat_audit import get_default_baseline_path, make_debloat_finding_key
from src.fleet.github_ci_status import resolve_fleet_ci_statuses
from src.lib.sovereignty import Sovereignty
from src.rest.rest_handler import SquadRESTHandler

# -----------------------------------------------------------------------------------------------


def test_audit_dead_code_blocks_f821_in_prod_init_and_tests(tmp_path: pathlibPath) -> None:
    """audit_dead_code must flag F821 undefined names as blocking ERRORs in prod, __init__.py, and tests."""
    repo = tmp_path / "sample-repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "pkg" / "__init__.py").write_text("VALUE = undefined_init_symbol\n", encoding="utf-8")
    (repo / "pkg" / "worker.py").write_text("def run():\n    return missing_runtime_helper()\n", encoding="utf-8")
    (repo / "tests" / "test_worker.py").write_text("def test_it():\n    assert undefined_test_name == 1\n", encoding="utf-8")

    report = audit_repository_dead_code(repo_path=repo)
    error_rules = {e["rule"] for e in report["errors"]}
    error_files = {pathlibPath(e["file"]).name for e in report["errors"]}

    assert "DEAD_CODE_PY_F821" in error_rules
    assert "__init__.py" in error_files
    assert "worker.py" in error_files
    assert "test_worker.py" in error_files


# -----------------------------------------------------------------------------------------------


def test_audit_dead_code_blocks_python_syntax_error(tmp_path: pathlibPath) -> None:
    """audit_dead_code must report Python syntax errors as blocking ERRORs."""
    repo = tmp_path / "broken-syntax-repo"
    repo.mkdir()
    (repo / "broken.py").write_text("def oops(:\n    pass\n", encoding="utf-8")

    report = audit_repository_dead_code(repo_path=repo)
    assert report["error_count"] >= 1
    assert any(e["severity"] == "ERROR" for e in report["errors"])


# -----------------------------------------------------------------------------------------------


def test_debloat_finding_key_avoids_basename_collisions_and_baseline_is_portable(tmp_path: pathlibPath) -> None:
    """make_debloat_finding_key distinguishes identical filenames across repos; committed baseline has zero /Users/ paths."""
    k1 = make_debloat_finding_key(
        file_path=str(tmp_path / "repo-a" / "main.py"),
        category="OVER_DEFENSIVE",
        title="Redundant Guard",
        workspace_root=tmp_path,
    )
    k2 = make_debloat_finding_key(
        file_path=str(tmp_path / "repo-b" / "main.py"),
        category="OVER_DEFENSIVE",
        title="Redundant Guard",
        workspace_root=tmp_path,
    )
    assert k1 != k2
    assert k1.startswith("repo-a/main.py::")
    assert k2.startswith("repo-b/main.py::")

    baseline_path = get_default_baseline_path()
    assert baseline_path.exists()
    raw_baseline = baseline_path.read_text(encoding="utf-8")
    assert "/Users/" not in raw_baseline
    parsed = jsonLoads(raw_baseline)
    assert all("::" in k and "/" in k.split("::", 1)[0] or k.split("::", 1)[0].endswith((".py", ".go", ".rs")) for k in parsed.get("keys", []))


# -----------------------------------------------------------------------------------------------


def test_sovereignty_protects_codedoc_and_scopes_scan_telemetry(tmp_path: pathlibPath) -> None:
    """Sovereignty skips 11-Code-Doc, ignores FEAT-agent specs for [SCAN], and refuses to wipe malformed YAML."""
    mirror_dir = tmp_path / "11-Code-Doc" / "mirror"
    mirror_dir.mkdir(parents=True)
    mirror_file = mirror_dir / "main.py.md"
    mirror_orig = "---\ntype: code-mirror\nstatus: auto-generated\n---\n# Mirror\n"
    mirror_file.write_text(mirror_orig, encoding="utf-8")

    bdd_dir = tmp_path / "02-Business-BDD" / "02-Behavior-Specs"
    bdd_dir.mkdir(parents=True)
    feat_file = bdd_dir / "FEAT-022-Squad-Agent-Lifecycle.md"
    feat_file.write_text(
        "---\nmicroservice: 08-Squad-Agent\ntype: spec\nstatus: active\ntags:\n  - '#type/spec'\n  - '#state/active'\n  - '#zone/2-bdd'\n---\n# Feature\n",
        encoding="utf-8",
    )

    bad_fm_file = tmp_path / "broken_fm.md"
    bad_fm_orig = "---\ntitle: [unterminated\n---\n# Body\n"
    bad_fm_file.write_text(bad_fm_orig, encoding="utf-8")

    engine = Sovereignty(workspace_root=tmp_path)
    engine.auto_fix_file(mirror_file)
    engine.audit_file(mirror_file)
    assert mirror_file.read_text(encoding="utf-8") == mirror_orig
    assert not any("main.py.md" in e for e in engine.errors)

    engine.audit_file(feat_file)
    assert not any("[SCAN]" in e for e in engine.errors)

    engine.auto_fix_file(bad_fm_file)
    assert bad_fm_file.read_text(encoding="utf-8") == bad_fm_orig


# -----------------------------------------------------------------------------------------------


def test_squad_rest_handler_enforces_command_allowlist(tmp_path: pathlibPath) -> None:
    """GET /api/v1/squad/run/{cmd_name} must reject destructive/unlisted commands with HTTP 403."""
    controller = mockMagicMock()
    controller.repo_root = tmp_path
    controller.config = mockMagicMock()
    controller.config.data = {"capabilities": {"squad_agent": {"github": {"token": "ghp_test_token_123456"}}}}
    controller.config.decrypt_secret.side_effect = lambda v: v

    app = fastapiFastAPI()
    handler = SquadRESTHandler(controller, logger=mockMagicMock())
    handler.register_routes(app)
    client = fastapiTestClient(app)

    for forbidden in ("destroy-sandbox", "fleet-refresh", "unlock-vault", "close-mission", "unknown-cmd"):
        resp = client.get(f"/api/v1/squad/run/{forbidden}")
        assert resp.status_code == 403

    resp_self = client.get("/api/v1/squad/run/squad-agent")
    assert resp_self.status_code == 400


# -----------------------------------------------------------------------------------------------


def test_secret_leak_auditor_filters_non_secret_keys_and_caps_log_spam(tmp_path: pathlibPath) -> None:
    """SecretLeakAuditor ignores non-sensitive ENC keys, aggregates leaks to 1 record per (file, secret), and uses incremental cursor."""
    native_yaml = tmp_path / "docker-deployment" / "modes" / "local" / "config" / "native.yaml"
    native_yaml.parent.mkdir(parents=True)
    native_yaml.write_text(
        "capabilities:\n"
        "  squad_agent:\n"
        "    user: ENC(non_secret_user)\n"
        "    api_key: ENC(real_api_key_token)\n",
        encoding="utf-8",
    )

    log_file = tmp_path / "service.log"
    log_file.write_text("\n".join("leaked=super_secret_token_999" for _ in range(25)) + "\n", encoding="utf-8")
    cursor_file = tmp_path / ".secret_leak_cursor.json"

    auditor = SecretLeakAuditor(workspace_root=tmp_path)
    auditor.decrypt_secret = lambda *, cipher_str: "super_secret_token_999" if "real_api_key" in cipher_str else "bastien_user"

    secrets = auditor.extract_known_secrets()
    assert len(secrets) == 1
    assert "super_secret_token_999" in secrets.values()

    violations = auditor.audit_log_files(known_secrets=secrets, scrub=False, cursor_path=cursor_file)
    assert len(violations) == 1
    assert violations[0]["occurrences"] == 25
    assert violations[0]["line"] == 1
    assert violations[0]["last_line"] == 25
    assert "[REDACTED_SECRET]" in violations[0]["message"]
    assert "super_secret_token_999" not in violations[0]["message"]

    # Incremental cursor: clean log advances offset, unchanged log is skipped, appended leak is caught immediately
    log_file.write_text("clean startup line\n", encoding="utf-8")
    assert auditor.audit_log_files(known_secrets=secrets, scrub=False, cursor_path=cursor_file) == []
    assert cursor_file.is_file()
    cursor_snapshot = jsonLoads(cursor_file.read_text(encoding="utf-8"))
    assert cursor_snapshot[str(log_file.resolve())]["offset"] == log_file.stat().st_size

    # Unchanged file stays clean via cursor fast-path
    assert auditor.audit_log_files(known_secrets=secrets, scrub=False, cursor_path=cursor_file) == []

    # Appending a new line with a leak triggers delta detection without missing anything
    with open(log_file, "a", encoding="utf-8") as fh:
        fh.write("appended=super_secret_token_999\n")
    delta_violations = auditor.audit_log_files(known_secrets=secrets, scrub=False, cursor_path=cursor_file)
    assert len(delta_violations) == 1
    assert delta_violations[0]["line"] == 2
    assert delta_violations[0]["occurrences"] == 1


# -----------------------------------------------------------------------------------------------


def test_go_mod_version_subversion_drift_and_python_manifest_gates(tmp_path: pathlibPath) -> None:
    """Enforces exact Go subversion parity, Python manifest completeness, and retired vulture removal."""
    drifted_go = tmp_path / "go.mod"
    drifted_content = "module github.com/Bastien-Antigravity/demo\n\ngo 1.25.4\n"
    drifted_go.write_text(drifted_content, encoding="utf-8")
    go_violations = audit_go_mod_impl(
        file_path=drifted_go,
        content=drifted_content,
        lines=drifted_content.splitlines(),
    )
    assert any(v["rule"] == "GO_VERSION_SUBVERSION_DRIFT" for v in go_violations)

    aligned_content = f"module github.com/Bastien-Antigravity/demo\n\ngo {CANONICAL_GO_VERSION}\n"
    drifted_go.write_text(aligned_content, encoding="utf-8")
    assert audit_go_mod_impl(
        file_path=drifted_go,
        content=aligned_content,
        lines=aligned_content.splitlines(),
    ) == []

    # Python manifest completeness + retired tool ban
    py_repo = tmp_path / "py-svc"
    py_repo.mkdir()
    (py_repo / "app.py").write_text(
        "import yaml\n"
        "try:\n"
        "    import optional_only_dep\n"
        "except ImportError:\n"
        "    optional_only_dep = None\n",
        encoding="utf-8",
    )
    req_file = py_repo / "requirements.txt"
    req_file.write_text("vulture==2.16\nrequests==2.34.2\n", encoding="utf-8")
    py_violations = audit_python_manifest_impl(req_file)
    py_rules = {v["rule"] for v in py_violations}
    assert "PYTHON_RETIRED_DEPENDENCY" in py_rules
    assert "PYTHON_MISSING_MANIFEST_DEPENDENCY" in py_rules
    assert any("pyyaml" in v["message"].lower() for v in py_violations)
    assert not any("optional-only-dep" in v["message"].lower() for v in py_violations)

    req_file.write_text("PyYAML==6.0.3\nrequests==2.34.2\n", encoding="utf-8")
    assert audit_python_manifest_impl(req_file) == []


# -----------------------------------------------------------------------------------------------


def test_github_ci_status_waits_for_chained_ghcr_and_ignores_dependabot(tmp_path: pathlibPath) -> None:
    """resolve_fleet_ci_statuses waits through CI -> GHCR workflow_run, ignores dynamic Dependabot runs, and flags GHCR failures."""
    svc_ok = tmp_path / "svc-ok"
    (svc_ok / ".github" / "workflows").mkdir(parents=True)
    (svc_ok / ".github" / "workflows" / "ci.yml").write_text("name: Fleet CI\n", encoding="utf-8")
    (svc_ok / ".github" / "workflows" / "docker-publish.yml").write_text("name: GHCR\n", encoding="utf-8")

    svc_fail = tmp_path / "svc-fail"
    (svc_fail / ".github" / "workflows").mkdir(parents=True)
    (svc_fail / ".github" / "workflows" / "ci.yml").write_text("name: Fleet CI\n", encoding="utf-8")
    (svc_fail / ".github" / "workflows" / "docker-publish.yml").write_text("name: GHCR\n", encoding="utf-8")

    fresh_iso = dtDateTime.now(dtTimezone.utc).isoformat().replace("+00:00", "Z")
    ok_calls = {"n": 0}

    def _fake_fetch(*, slug: str, head_sha: str, token: str):
        if slug.endswith("/svc-ok"):
            ok_calls["n"] += 1
            if ok_calls["n"] == 1:
                return ([{"id": 1, "name": "Fleet CI", "event": "push", "status": "in_progress", "conclusion": None, "updated_at": fresh_iso}], None)
            if ok_calls["n"] == 2:
                # Fleet CI just succeeded; GHCR workflow_run has not spawned yet -> must wait!
                return (
                    [
                        {"id": 1, "name": "Fleet CI", "event": "push", "status": "completed", "conclusion": "success", "updated_at": fresh_iso},
                        {"id": 99, "name": "go_modules Update", "event": "dynamic", "status": "completed", "conclusion": "failure", "updated_at": fresh_iso},
                    ],
                    None,
                )
            return (
                [
                    {"id": 1, "name": "Fleet CI", "event": "push", "status": "completed", "conclusion": "success", "updated_at": fresh_iso},
                    {"id": 2, "name": "Build & Publish Docker Image to GHCR", "event": "workflow_run", "status": "completed", "conclusion": "success", "updated_at": fresh_iso},
                    {"id": 99, "name": "go_modules Update", "event": "dynamic", "status": "completed", "conclusion": "failure", "updated_at": fresh_iso},
                ],
                None,
            )
        return (
            [
                {"id": 10, "name": "Fleet CI", "event": "push", "status": "completed", "conclusion": "success", "updated_at": fresh_iso},
                {"id": 11, "name": "Build & Publish Docker Image to GHCR", "event": "workflow_run", "status": "completed", "conclusion": "failure", "html_url": "https://github.com/org/svc-fail/actions/runs/11", "updated_at": fresh_iso},
            ],
            None,
        )

    commander = mockMagicMock()
    commander.config = None
    commander.base_path = str(tmp_path)
    commander.repo_remotes = {"svc-ok": "https://github.com/Bastien-Antigravity/svc-ok.git", "svc-fail": "https://github.com/Bastien-Antigravity/svc-fail.git"}

    entries = [
        {"name": "svc-ok", "path": svc_ok, "slug": "Bastien-Antigravity/svc-ok", "target_sha": "aaa111", "commit_age_sec": 10.0, "is_unpushed": False},
        {"name": "svc-fail", "path": svc_fail, "slug": "Bastien-Antigravity/svc-fail", "target_sha": "bbb222", "commit_age_sec": 10.0, "is_unpushed": False},
    ]

    statuses, fails = resolve_fleet_ci_statuses(
        commander=commander,
        repo_entries=entries,
        wait_ci=True,
        timeout_sec=30,
        poll_interval_sec=0,
        fetcher=_fake_fetch,
    )
    assert ok_calls["n"] == 3
    assert statuses["svc-ok"]["ok"] is True
    assert statuses["svc-ok"]["label"] == "CI:OK GHCR:OK"
    assert statuses["svc-fail"]["ok"] is False
    assert statuses["svc-fail"]["label"] == "CI:OK GHCR:FAIL"
    assert any(r[0] == "svc-fail" and "actions/runs/11" in r[2] for r in fails)
