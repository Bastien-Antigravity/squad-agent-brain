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
from unittest.mock import MagicMock as mockMagicMock, patch as mockPatch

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


# -----------------------------------------------------------------------------------------------


def test_audit_tier0_pure_config_blocks_safe_socket_env_leaks(tmp_path: pathlibPath) -> None:
    """SAFE_SOCKET_ENV_LEAK blocks BASTIEN_TLS_*, STRICT_LOGGER, CONTAINER, and /etc/bastien/tls in safe-socket."""
    from src.auditing.compliance.infra_rules import audit_tier0_pure_config_impl

    ss_src = tmp_path / "safe-socket" / "src" / "utils" / "leak.go"
    ss_src.parent.mkdir(parents=True)
    bad_code = (
        "package utils\n"
        "import \"os\"\n"
        "func bad() string {\n"
        "    _ = os.Getenv(\"BASTIEN_TLS_MODE\")\n"
        "    _ = os.Getenv(\"STRICT_LOGGER\")\n"
        "    _ = os.Getenv(\"CONTAINER\")\n"
        "    return \"/etc/bastien/tls\"\n"
        "}\n"
    )
    ss_src.write_text(bad_code, encoding="utf-8")

    violations = audit_tier0_pure_config_impl(
        file_path=ss_src,
        ext=".go",
        content=bad_code,
        lines=bad_code.splitlines(),
    )
    assert len(violations) == 4
    assert all(v["rule"] == "SAFE_SOCKET_ENV_LEAK" for v in violations)

    # Non-safe-socket repos must not be flagged by this Tier-0 rule
    other = tmp_path / "config-server" / "src" / "tls.go"
    other.parent.mkdir(parents=True)
    other.write_text(bad_code, encoding="utf-8")
    assert audit_tier0_pure_config_impl(
        file_path=other,
        ext=".go",
        content=bad_code,
        lines=bad_code.splitlines(),
    ) == []


# -----------------------------------------------------------------------------------------------


def test_audit_tier1_distconf_dynamism_blocks_env_and_fallback_leaks(tmp_path: pathlibPath) -> None:
    """DISTCONF_ENV_OR_FALLBACK_LEAK blocks STRICT_LOGGER and out-of-loader env/127.0.0.1 fallbacks in distributed-config."""
    from src.auditing.compliance.infra_rules import audit_tier1_distconf_dynamism_impl

    net_src = tmp_path / "distributed-config" / "src" / "network" / "client.go"
    net_src.parent.mkdir(parents=True)
    bad_code = (
        "package network\n"
        "import \"os\"\n"
        "func bad() string {\n"
        "    _ = os.Getenv(\"CUSTOM_ENV\")\n"
        "    return \"127.0.0.1\"\n"
        "}\n"
    )
    net_src.write_text(bad_code, encoding="utf-8")
    violations = audit_tier1_distconf_dynamism_impl(
        file_path=net_src,
        ext=".go",
        content=bad_code,
        lines=bad_code.splitlines(),
    )
    assert len(violations) == 2
    assert all(v["rule"] == "DISTCONF_ENV_OR_FALLBACK_LEAK" for v in violations)

    # STRICT_LOGGER is blocked everywhere inside distributed-config (including src/utils)
    util_src = tmp_path / "distributed-config" / "src" / "utils" / "logger.go"
    util_src.parent.mkdir(parents=True)
    strict_code = 'package utils\nimport "os"\nfunc x() { _ = os.Getenv("STRICT_LOGGER") }\n'
    util_src.write_text(strict_code, encoding="utf-8")
    strict_v = audit_tier1_distconf_dynamism_impl(
        file_path=util_src,
        ext=".go",
        content=strict_code,
        lines=strict_code.splitlines(),
    )
    assert len(strict_v) == 1
    assert strict_v[0]["rule"] == "DISTCONF_ENV_OR_FALLBACK_LEAK"

    # CloudStrategy documented bootstrap envs (CONFIG_PATH, NAME, CHECK_TEST_IPS) remain permitted
    cloud_src = tmp_path / "distributed-config" / "src" / "strategies" / "cloud.go"
    cloud_src.parent.mkdir(parents=True)
    ok_cloud = 'package strategies\nimport "os"\nfunc ok() { _ = os.Getenv("CONFIG_PATH"); _ = os.Getenv("CHECK_TEST_IPS") }\n'
    cloud_src.write_text(ok_cloud, encoding="utf-8")
    assert audit_tier1_distconf_dynamism_impl(
        file_path=cloud_src,
        ext=".go",
        content=ok_cloud,
        lines=ok_cloud.splitlines(),
    ) == []


# -----------------------------------------------------------------------------------------------


def test_fleet_commander_github_pr_and_hygiene(tmp_path: pathlibPath) -> None:
    """execute_github_pr_impl verifies CI, prunes Dependabot PRs/branches & restore* tags (keeping v0.0.1), and opens a PR."""
    from src.fleet.github_pr import execute_github_pr_impl

    repo_dir = tmp_path / "distributed-config"
    repo_dir.mkdir(parents=True)

    api_calls = []

    def _fake_req(*, method: str, url: str, token: str, payload=None):
        api_calls.append((method, url, payload))
        if method == "GET" and "/pulls?state=open&per_page=50" in url:
            return 200, [
                {"number": 15, "head": {"ref": "dependabot/cargo/distconf/rust/libloading-0.9"}, "user": {"login": "dependabot[bot]"}},
                {"number": 99, "head": {"ref": "feature/human-work"}, "user": {"login": "bastien"}},
            ]
        if method == "GET" and "/branches?per_page=100" in url:
            return 200, [
                {"name": "develop"},
                {"name": "main"},
                {"name": "dependabot/cargo/distconf/rust/libloading-0.9"},
            ]
        if method == "GET" and "/tags?per_page=100" in url:
            return 200, [
                {"name": "v0.0.1"},
                {"name": "restore-point/ecosystem-hardening-20261123"},
                {"name": "restore/pre-hardening-2026-11-20"},
            ]
        if method == "GET" and "head=Bastien-Antigravity:develop&base=main" in url:
            return 200, []
        if method == "POST" and url.endswith("/pulls"):
            return 201, {"number": 26, "html_url": "https://github.com/Bastien-Antigravity/distributed-config/pull/26"}
        if method == "DELETE":
            return 204, {}
        return 200, {}

    def _fake_ci(*, commander, repo_entries, wait_ci, timeout_sec):
        return {"distributed-config": {"ok": True, "label": "CI:OK", "pending": False}}, []

    git_cmds = []

    def _fake_run_cmd(cmd, cwd):
        git_cmds.append(cmd)
        if cmd[:2] == ["git", "rev-parse"] and "origin/develop" in cmd:
            return "abc1234567890", ""
        if cmd[:2] == ["git", "rev-parse"] and "origin/main" in cmd:
            return "000111222", ""
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return "develop", ""
        if cmd[:2] == ["git", "log"] and "--format=%ct" in cmd:
            return "1700000000", ""
        if cmd[:2] == ["git", "log"]:
            return "abc1234 feat: rc hardening", ""
        if cmd[:2] == ["git", "for-each-ref"]:
            return "origin/dependabot/cargo/distconf/rust/libloading-0.9", ""
        if cmd[:2] == ["git", "tag"] and "-l" in cmd:
            return "v0.0.1\nrestore-point-pre-wiretap\nrestore/pre-packaging-2026-11-19\n", ""
        return "", ""

    commander = mockMagicMock()
    commander.base_path = str(tmp_path)
    commander.repos = ["distributed-config"]
    commander.dry_run = False
    commander.config = None
    commander._run_command.side_effect = _fake_run_cmd

    with mockPatch("src.fleet.github_pr._resolve_github_api_token", return_value="fake-token"):
        rc = execute_github_pr_impl(
            commander=commander,
            repo_remotes={"distributed-config": "https://github.com/Bastien-Antigravity/distributed-config.git"},
            title="release(distributed-config): RC hardening",
            prune_dependabot=True,
            prune_restore_tags=True,
            wait_ci=True,
            request_fn=_fake_req,
            ci_resolver=_fake_ci,
        )

    assert rc == 0
    # Dependabot PR #15 closed (human PR #99 untouched)
    assert any(m == "PATCH" and u.endswith("/pulls/15") and p == {"state": "closed"} for m, u, p in api_calls)
    assert not any("/pulls/99" in u for _, u, _ in api_calls)
    # Remote dependabot branch deleted
    assert any(m == "DELETE" and u.endswith("/git/refs/heads/dependabot/cargo/distconf/rust/libloading-0.9") for m, u, _ in api_calls)
    # Restore tags deleted remotely & locally, v0.0.1 preserved
    assert any(m == "DELETE" and u.endswith("/git/refs/tags/restore-point/ecosystem-hardening-20261123") for m, u, _ in api_calls)
    assert not any("v0.0.1" in u for _, u, _ in api_calls)
    assert ["git", "tag", "-d", "restore-point-pre-wiretap"] in git_cmds
    assert ["git", "tag", "-d", "v0.0.1"] not in git_cmds
    # Release PR created
    assert any(m == "POST" and u.endswith("/pulls") and p["head"] == "develop" and p["base"] == "main" for m, u, p in api_calls)


# -----------------------------------------------------------------------------------------------


def test_audit_relative_source_path_safety_blocks_silent_abs_fallback_and_frontmatter(tmp_path: pathlibPath) -> None:
    """Compliance rules block silent absolute-path fallbacks, absolute ChunkMetadata source_path, and bad vault frontmatter."""
    from src.auditing.compliance.infra_rules import audit_relative_source_path_safety_impl

    bad_py = tmp_path / "pipeline.py"
    bad_src = (
        "def index(abs_path, ws_root):\n"
        "    try:\n"
        "        rel_path = str(abs_path.resolve().relative_to(ws_root.resolve()))\n"
        "    except ValueError:\n"
        "        rel_path = str(abs_path)\n"
        "    meta = ChunkMetadata(source_path='/Users/imac/Desktop/leak.md')\n"
        "    raw = {'source_path': abs_path}\n"
        "    return rel_path, meta, raw\n"
    )
    bad_py.write_text(bad_src, encoding="utf-8")
    violations = audit_relative_source_path_safety_impl(
        file_path=bad_py,
        ext=".py",
        content=bad_src,
        lines=bad_src.splitlines(),
    )
    rules = [v["rule"] for v in violations]
    assert "SILENT_ABSOLUTE_PATH_FALLBACK" in rules
    assert rules.count("ABSOLUTE_CHUNK_SOURCE_PATH") == 2

    clean_py = tmp_path / "clean_pipeline.py"
    clean_src = (
        "def index(abs_path, ws_root):\n"
        "    rel_obj = resolve_relative_to_root(target=abs_path, root=ws_root)\n"
        "    if rel_obj is None:\n"
        "        return None\n"
        "    rel_path = rel_obj.as_posix()\n"
        "    return ChunkMetadata(source_path=rel_path)\n"
    )
    clean_py.write_text(clean_src, encoding="utf-8")
    assert audit_relative_source_path_safety_impl(
        file_path=clean_py,
        ext=".py",
        content=clean_src,
        lines=clean_src.splitlines(),
    ) == []

    # Sovereignty frontmatter source_path guard
    taxonomy = tmp_path / "tag_taxonomy.md"
    taxonomy.write_text("# Taxonomy\n", encoding="utf-8")
    sov = Sovereignty(taxonomy, tmp_path)
    bad_note = (
        "---\n"
        "microservice: core-kms\n"
        "type: note\n"
        "status: active\n"
        "source_path: /Users/imac/Desktop/Bastien-Antigravity/obsidian-brain/07-Core-KMS/AI-Session-State.md\n"
        "---\n"
        "# Bad Note\n"
    )
    assert sov.validate_frontmatter(bad_note, "bad.md") is False
    assert any("Invalid frontmatter source_path" in err for err in sov.errors)

    good_note = (
        "---\n"
        "microservice: core-kms\n"
        "type: note\n"
        "status: active\n"
        "source_path: obsidian-brain/07-Core-KMS/AI-Session-State.md\n"
        "---\n"
        "# Good Note\n"
    )
    sov_ok = Sovereignty(taxonomy, tmp_path)
    assert sov_ok.validate_frontmatter(good_note, "good.md") is True


# -----------------------------------------------------------------------------------------------


def test_fleet_commander_pr_clean_github_reinit_base_and_fleet_guard(tmp_path: pathlibPath) -> None:
    """execute_github_pr_impl refuses --reinit-base in --fleet mode, cleans draft releases/caches/runs, and preserves branch protection."""
    from src.fleet.github_pr import execute_github_pr_impl

    repo_dir = tmp_path / "distributed-config"
    repo_dir.mkdir(parents=True)
    (repo_dir / "README.md").write_text("---\nlanguage: go\n---\n# Distributed Config\n\nA hardened distributed configuration engine.\n", encoding="utf-8")

    # 1. --fleet + --reinit-base MUST fail fast
    fleet_cmd = mockMagicMock()
    fleet_cmd.base_path = str(tmp_path)
    fleet_cmd.repos = ["distributed-config", "safe-socket"]
    fleet_cmd.single_mode = False
    fleet_cmd.dry_run = False
    fleet_cmd.config = None
    assert execute_github_pr_impl(
        commander=fleet_cmd,
        repo_remotes={"distributed-config": "https://github.com/Bastien-Antigravity/distributed-config.git"},
        reinit_base=True,
    ) == 1

    # 2. Single-repo --clean-github --reinit-base
    api_calls = []

    def _fake_req(*, method: str, url: str, token: str, payload=None):
        api_calls.append((method, url, payload))
        if method == "GET" and "/releases?" in url:
            return 200, [
                {"id": 101, "tag_name": "v1.9.9", "draft": True},
                {"id": 102, "tag_name": "v0.0.1", "draft": False},
            ]
        if method == "GET" and "/actions/caches?" in url:
            return 200, {
                "actions_caches": [
                    {"id": 201, "ref": "refs/pull/24/merge"},
                    {"id": 202, "ref": "refs/heads/develop"},
                ]
            }
        if method == "GET" and "/actions/runs?" in url:
            return 200, {
                "workflow_runs": [
                    {"id": 300, "name": "Fleet CI", "event": "pull_request", "head_branch": "develop", "head_sha": "head999", "status": "completed", "conclusion": "success"},
                    {"id": 301, "name": "Fleet CI", "event": "push", "head_branch": "develop", "head_sha": "head999", "status": "completed", "conclusion": "success"},
                    {"id": 303, "name": "Build & Publish Docker Image to GHCR", "event": "workflow_run", "head_branch": "develop", "head_sha": "head999", "status": "completed", "conclusion": "success"},
                    {"id": 302, "name": "Fleet CI", "event": "push", "head_branch": "dependabot/go/x", "head_sha": "old111", "status": "completed", "conclusion": "failure"},
                ]
            }
        if method == "GET" and "/branches/main/protection" in url:
            return 200, {
                "enforce_admins": {"enabled": True},
                "required_pull_request_reviews": {"required_approving_review_count": 0, "dismiss_stale_reviews": False},
                "allow_force_pushes": {"enabled": False},
                "allow_deletions": {"enabled": False},
            }
        if method == "GET" and "head=Bastien-Antigravity:develop&base=main" in url:
            # First call inside reinit closes old PR #26; second call inside PR creation sees none open
            seen = sum(1 for m, u, _ in api_calls if m == "GET" and "head=Bastien-Antigravity:develop&base=main" in u)
            return (200, [{"number": 26}]) if seen == 1 else (200, [])
        if method == "POST" and url.endswith("/pulls"):
            return 201, {"number": 27, "html_url": "https://github.com/Bastien-Antigravity/distributed-config/pull/27"}
        if method in ("DELETE", "PATCH", "PUT"):
            return 200, {}
        return 200, []

    def _fake_ci(*, commander, repo_entries, wait_ci, timeout_sec):
        return {"distributed-config": {"ok": True, "label": "CI:OK", "pending": False}}, []

    def _fake_run_cmd(cmd, cwd):
        if cmd[:2] == ["git", "rev-parse"] and "origin/develop" in cmd:
            return "head999", ""
        if cmd[:3] == ["git", "rev-list", "--max-parents=0"]:
            return "root000", ""
        if cmd[:3] == ["git", "merge-base", "--is-ancestor"]:
            return "", ""
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return "develop", ""
        if cmd[:2] == ["git", "log"] and "--format=%ct" in cmd:
            return "1700000000", ""
        if cmd[:2] == ["git", "log"]:
            return "head999 feat: rc hardening", ""
        return "", ""

    cmd = mockMagicMock()
    cmd.base_path = str(tmp_path)
    cmd.repos = ["distributed-config"]
    cmd.single_mode = True
    cmd.dry_run = False
    cmd.config = None
    cmd._run_command.side_effect = _fake_run_cmd

    with mockPatch("src.fleet.github_pr._resolve_github_api_token", return_value="fake-token"):
        rc = execute_github_pr_impl(
            commander=cmd,
            repo_remotes={"distributed-config": "https://github.com/Bastien-Antigravity/distributed-config.git"},
            title="release(distributed-config): clean RC",
            clean_github=True,
            reinit_base=True,
            wait_ci=True,
            request_fn=_fake_req,
            ci_resolver=_fake_ci,
        )

    assert rc == 0
    # Draft release 101 deleted, published release 102 (v0.0.1) preserved
    assert any(m == "DELETE" and u.endswith("/releases/101") for m, u, _ in api_calls)
    assert not any("/releases/102" in u for _, u, _ in api_calls)
    # Stale PR cache 201 deleted, develop cache 202 preserved
    assert any(m == "DELETE" and u.endswith("/actions/caches/201") for m, u, _ in api_calls)
    assert not any("/actions/caches/202" in u for _, u, _ in api_calls)
    # Obsolete runs (pull_request 300, dependabot 302) deleted; push Fleet CI 301 & workflow_run GHCR 303 preserved
    assert any(m == "DELETE" and u.endswith("/actions/runs/300") for m, u, _ in api_calls)
    assert any(m == "DELETE" and u.endswith("/actions/runs/302") for m, u, _ in api_calls)
    assert not any("/actions/runs/301" in u for _, u, _ in api_calls)
    assert not any("/actions/runs/303" in u for _, u, _ in api_calls)
    # Old PR #26 closed, protection lifted -> ref force-updated to root000 -> protection restored -> fresh PR #27 opened
    assert any(m == "PATCH" and u.endswith("/pulls/26") and p == {"state": "closed"} for m, u, p in api_calls)
    assert any(m == "DELETE" and u.endswith("/branches/main/protection") for m, u, _ in api_calls)
    assert any(m == "PATCH" and u.endswith("/git/refs/heads/main") and p == {"sha": "root000", "force": True} for m, u, p in api_calls)
    assert any(m == "PUT" and u.endswith("/branches/main/protection") and p["enforce_admins"] is True for m, u, p in api_calls)
    assert any(m == "POST" and u.endswith("/pulls") and p["head"] == "develop" and p["base"] == "main" for m, u, p in api_calls)


# -----------------------------------------------------------------------------------------------


def test_audit_tier2_toolbox_dynamism_and_relocated_mcp_ai_config(tmp_path: pathlibPath) -> None:
    """TOOLBOX_ENV_OR_FALLBACK_LEAK blocks env/fallback leaks in microservice-toolbox and relocated mcp_ai_config repairs JSON."""
    from src.auditing.compliance.infra_rules import audit_tier2_toolbox_dynamism_impl
    from src.utils.mcp_ai_config import safe_load_and_repair_json

    tb_src = tmp_path / "microservice-toolbox" / "go" / "pkg" / "network" / "bad.go"
    tb_src.parent.mkdir(parents=True)
    bad_code = (
        "package network\n"
        "import \"os\"\n"
        "func bad() string {\n"
        "    _ = os.Getenv(\"STRICT_LOGGER\")\n"
        "    _ = os.Getenv(\"BASTIEN_TLS_MODE\")\n"
        "    _ = os.Getenv(\"CONTAINER\")\n"
        "    return \"unknown-service\"\n"
        "}\n"
    )
    tb_src.write_text(bad_code, encoding="utf-8")
    violations = audit_tier2_toolbox_dynamism_impl(
        file_path=tb_src,
        ext=".go",
        content=bad_code,
        lines=bad_code.splitlines(),
    )
    assert len(violations) == 4
    assert all(v["rule"] == "TOOLBOX_ENV_OR_FALLBACK_LEAK" for v in violations)

    # Test files inside microservice-toolbox and non-toolbox repos must not be flagged
    tb_test = tmp_path / "microservice-toolbox" / "go" / "pkg" / "network" / "bad_test.go"
    tb_test.write_text(bad_code, encoding="utf-8")
    assert audit_tier2_toolbox_dynamism_impl(
        file_path=tb_test,
        ext=".go",
        content=bad_code,
        lines=bad_code.splitlines(),
    ) == []

    other = tmp_path / "config-server" / "src" / "main.go"
    other.parent.mkdir(parents=True)
    other.write_text(bad_code, encoding="utf-8")
    assert audit_tier2_toolbox_dynamism_impl(
        file_path=other,
        ext=".go",
        content=bad_code,
        lines=bad_code.splitlines(),
    ) == []

    # Relocated mcp_ai_config helper preserves files.exclude, repairs broken JSON, and migrates obsidian_rag SSE URL
    cfg_file = tmp_path / "mcp_config.json"
    cfg_file.write_text('{"files.exclude": {".git": true,}, "mcpServers": {"broken": 1,}}', encoding="utf-8")
    repaired = safe_load_and_repair_json(str(cfg_file), "test-mcp", mcp_url="http://127.0.0.1:8090/sse")
    assert isinstance(repaired, dict)
    assert repaired["files.exclude"][".git"] is True
    assert repaired["mcpServers"]["obsidian_rag"]["url"] == "http://127.0.0.1:8090/sse"
    saved = jsonLoads(cfg_file.read_text(encoding="utf-8"))
    assert saved["mcpServers"]["obsidian_rag"]["serverURL"] == "http://127.0.0.1:8090/sse"


# -----------------------------------------------------------------------------------------------


def test_audit_tier2_flexible_logger_dynamism(tmp_path: pathlibPath) -> None:
    """FLEXIBLE_LOGGER_ENV_OR_FALLBACK_LEAK blocks env/fallback leaks while allowing LOG_DIR in paths.go."""
    from src.auditing.compliance.infra_rules import audit_tier2_flexible_logger_dynamism_impl

    fl_bad = tmp_path / "flexible-logger" / "src" / "profiles" / "bad.go"
    fl_bad.parent.mkdir(parents=True)
    bad_code = (
        "package profiles\n"
        "import \"os\"\n"
        "func bad() string {\n"
        "    _ = os.Getenv(\"DOCKER_ENV\")\n"
        "    _ = os.Getenv(\"LOG_DIR\")\n"
        "    _ = \"/var/log/fleet\"\n"
        "    return \"127.0.0.1\"\n"
        "}\n"
    )
    fl_bad.write_text(bad_code, encoding="utf-8")
    violations = audit_tier2_flexible_logger_dynamism_impl(
        file_path=fl_bad,
        ext=".go",
        content=bad_code,
        lines=bad_code.splitlines(),
    )
    assert len(violations) == 4
    assert all(v["rule"] == "FLEXIBLE_LOGGER_ENV_OR_FALLBACK_LEAK" for v in violations)

    # LOG_DIR inside src/helpers/paths.go is explicitly permitted; DOCKER_ENV is still forbidden there
    fl_paths = tmp_path / "flexible-logger" / "src" / "helpers" / "paths.go"
    fl_paths.parent.mkdir(parents=True)
    good_paths = "package helpers\nimport \"os\"\nfunc dir() string { return os.Getenv(\"LOG_DIR\") }\n"
    fl_paths.write_text(good_paths, encoding="utf-8")
    assert audit_tier2_flexible_logger_dynamism_impl(
        file_path=fl_paths,
        ext=".go",
        content=good_paths,
        lines=good_paths.splitlines(),
    ) == []

    # Test files inside flexible-logger must not be flagged
    fl_test = tmp_path / "flexible-logger" / "src" / "profiles" / "bad_test.go"
    fl_test.write_text(bad_code, encoding="utf-8")
    assert audit_tier2_flexible_logger_dynamism_impl(
        file_path=fl_test,
        ext=".go",
        content=bad_code,
        lines=bad_code.splitlines(),
    ) == []


# -----------------------------------------------------------------------------------------------


def test_audit_tier2_universal_logger_dynamism(tmp_path: pathlibPath) -> None:
    """UNILOG_ENV_OR_FALLBACK_LEAK blocks env reads outside cgo_bridge and silent SDK fallbacks."""
    from src.auditing.compliance.infra_rules import audit_tier2_universal_logger_dynamism_impl

    # 1. Go env read outside src/cgo_bridge/ must fail
    ul_go_bad = tmp_path / "universal-logger" / "src" / "bootstrap" / "bad.go"
    ul_go_bad.parent.mkdir(parents=True)
    go_bad = 'package bootstrap\nimport "os"\nfunc f() string { return os.Getenv("LOG_DIR") }\n'
    ul_go_bad.write_text(go_bad, encoding="utf-8")
    v_go = audit_tier2_universal_logger_dynamism_impl(
        file_path=ul_go_bad,
        ext=".go",
        filename="bad.go",
        is_test_file=False,
        lines=go_bad.splitlines(),
    )
    assert len(v_go) == 1
    assert v_go[0]["rule"] == "UNILOG_ENV_OR_FALLBACK_LEAK"

    # 2. C-shared env bridging inside src/cgo_bridge/ is allowed (but UniLog_Config_Get_Safe is blocked)
    ul_cgo_ok = tmp_path / "universal-logger" / "src" / "cgo_bridge" / "initialize.go"
    ul_cgo_ok.parent.mkdir(parents=True)
    cgo_ok = 'package main\nfunc sync() { _ = os.Getenv("LOG_DIR") }\n'
    ul_cgo_ok.write_text(cgo_ok, encoding="utf-8")
    assert audit_tier2_universal_logger_dynamism_impl(
        file_path=ul_cgo_ok,
        ext=".go",
        filename="initialize.go",
        is_test_file=False,
        lines=cgo_ok.splitlines(),
    ) == []

    # 3. Python silent fallbacks and hardcoded app_name default must fail
    ul_py_bad = tmp_path / "universal-logger" / "unilog" / "python" / "unilog" / "facade.py"
    ul_py_bad.parent.mkdir(parents=True)
    py_bad = (
        'def __init__(self, app_name: str = "python-app"):\n'
        '    return getattr(cls, s.upper(), cls.INFO)\n'
        '    _ = UniLog_Config_Get_Safe(0)\n'
    )
    ul_py_bad.write_text(py_bad, encoding="utf-8")
    v_py = audit_tier2_universal_logger_dynamism_impl(
        file_path=ul_py_bad,
        ext=".py",
        filename="facade.py",
        is_test_file=False,
        lines=py_bad.splitlines(),
    )
    assert len(v_py) == 3
    assert all(v["rule"] == "UNILOG_ENV_OR_FALLBACK_LEAK" for v in v_py)

    # 4. Test files are exempt
    assert audit_tier2_universal_logger_dynamism_impl(
        file_path=ul_py_bad,
        ext=".py",
        filename="test_facade.py",
        is_test_file=True,
        lines=py_bad.splitlines(),
    ) == []


# -----------------------------------------------------------------------------------------------


def test_secret_leak_auditor_handles_unreadable_key_dirs(tmp_path: pathlibPath) -> None:
    """SecretLeakAuditor degrades gracefully when external key dirs raise PermissionError."""
    from unittest.mock import patch as mockPatch

    def _raise_perm(self: pathlibPath) -> bool:
        raise PermissionError("Operation not permitted")

    with mockPatch.object(pathlibPath, "is_dir", _raise_perm), mockPatch.object(
        pathlibPath, "is_file", _raise_perm
    ):
        auditor = SecretLeakAuditor(workspace_root=tmp_path)
    assert auditor.priv_key_paths == []
    assert auditor.priv_key_path is None


# -----------------------------------------------------------------------------------------------


def test_sovereignty_utc_mandate_skips_normative_prohibitions(tmp_path: pathlibPath) -> None:
    """validate_utc_mandate ignores normative anti-pattern rules while still flagging real local timestamps."""
    from src.lib.sovereignty import Sovereignty

    engine = Sovereignty(taxonomy_path=None, workspace_root=tmp_path)
    standard_doc = (
        "# 14. Temporal Integrity & Universal UTC Standard\n"
        "1. **Zero Local Time Ingestion or Storage**: Never log local time.\n"
        "```python\n"
        "# Local Time example\n"
        "```\n"
    )
    engine.validate_utc_mandate(standard_doc, "14-Temporal-Integrity-and-UTC-Standard.md")
    assert engine.warnings == []

    engine.validate_utc_mandate("Standup scheduled at 3:30 PM Local Time.\n", "notes.md")
    assert len(engine.warnings) == 1
    assert "Local Time" in engine.warnings[0]
