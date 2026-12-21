#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Zone-1 standalone unit and adversarial tests for process coherence, proportional operational
modes, staged/source secret scanning, fleet-wide Git hooks with raw-push guard, graph-backed
TaskDecomposer blast-radius routing, and end-to-end X-Bastien-Mission-ID propagation.

DATA FLOW:
1. Constructs isolated temporary vaults, Git repositories, and mock HTTP/event-bus harnesses.
2. Exercises apply_mode_protocol, SecretLeakAuditor.audit_source_secrets, install_fleet_hooks,
   TaskDecomposer, Squad Control FastAPI MissionIDMiddleware, RAGMemoryStore, and DualSquadEventBus.
3. Verifies fail-fast blocking on leaked credentials and raw git pushes, plus lossless mission tracing.

KEY PARAMETERS:
- tmp_path: Pytest isolated temporary directory fixture (100% single-repo CI safe).
"""

from asyncio import run as asyncioRun
from json import dumps as jsonDumps
from os import environ as osEnviron
from pathlib import Path as pathlibPath
from subprocess import run as subprocessRun
from unittest.mock import MagicMock as mockMagicMock, patch as mockPatch

from fastapi.testclient import TestClient as fastapiTestClient
from microservice_toolbox.trace import set_mission_id as toolboxSetMissionID

from src.agents.orchestrator import OrchestratorAgent
from src.auditing.audit_secret_leakage import SecretLeakAuditor
from src.auditing.validate_compliance import ComplianceAuditor
from src.core.switch_mode import apply_mode_protocol
from src.lib.task_decomposer import TaskDecomposer
from src.lifecycle.install_git_hooks import install_fleet_hooks, install_hooks
from src.memory.rag_store import RAGMemoryStore
from src.messaging.dual_bus import DualSquadEventBus
from src.messaging.local_bus import LocalEventBus
from src.web.server import app

# -----------------------------------------------------------------------------------------------


def _init_git_repo(*, repo_dir: pathlibPath) -> None:
    """Initializes an isolated local Git repository with dummy user identity."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocessRun(["git", "init"], cwd=str(repo_dir), capture_output=True, text=True, check=True)
    subprocessRun(
        ["git", "config", "user.email", "ci-test@bastien-antigravity.local"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        check=True,
    )
    subprocessRun(
        ["git", "config", "user.name", "Bastien CI Test"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        check=True,
    )


# -----------------------------------------------------------------------------------------------


def test_switch_mode_apply_protocol_updates_manual_and_session_states(tmp_path: pathlibPath) -> None:
    """apply_mode_protocol atomically syncs MODE-MANUAL.md and both AI-Session-State.md files."""
    fake_vault = tmp_path / "obsidian-brain"
    cfg_dir = fake_vault / "00-AI-Orchestration" / "Config"
    cfg_dir.mkdir(parents=True)

    mode_file = cfg_dir / "MODE-MANUAL.md"
    orch_state = fake_vault / "00-AI-Orchestration" / "AI-Session-State.md"
    root_state = fake_vault / "AI-Session-State.md"

    mode_file.write_text("---\nactive_mode: 1\n---\n# Mode Manual\n", encoding="utf-8")
    orch_state.write_text('---\nactive-protocol: "[[MODE-MANUAL#Mode-1]]"\n---\n', encoding="utf-8")
    root_state.write_text('---\nactive-protocol: "[[MODE-MANUAL#Mode-1]]"\n---\n', encoding="utf-8")

    assert apply_mode_protocol("4", vault_root_override=fake_vault) is True
    assert "active_mode: 4" in mode_file.read_text(encoding="utf-8")
    assert 'active-protocol: "[[MODE-MANUAL#Mode-4]]"' in orch_state.read_text(encoding="utf-8")
    assert 'active-protocol: "[[MODE-MANUAL#Mode-4]]"' in root_state.read_text(encoding="utf-8")

    assert apply_mode_protocol("1", vault_root_override=fake_vault) is True
    assert "active_mode: 1" in mode_file.read_text(encoding="utf-8")
    assert 'active-protocol: "[[MODE-MANUAL#Mode-1]]"' in root_state.read_text(encoding="utf-8")

    assert apply_mode_protocol("9", vault_root_override=fake_vault) is False

    # Missing session file must fail atomically without mutating MODE-MANUAL.md
    orch_state.unlink()
    assert apply_mode_protocol("4", vault_root_override=fake_vault) is False
    assert "active_mode: 1" in mode_file.read_text(encoding="utf-8")

    # Missing required field must fail atomically without partial writes
    orch_state.write_text("---\nstatus: broken\n---\n", encoding="utf-8")
    assert apply_mode_protocol("4", vault_root_override=fake_vault) is False
    assert "active_mode: 1" in mode_file.read_text(encoding="utf-8")


# -----------------------------------------------------------------------------------------------


def test_secret_leak_auditor_staged_and_source_detection_with_suppressions(tmp_path: pathlibPath) -> None:
    """SecretLeakAuditor catches staged tokens and .env files while honoring safe:ignore and PEM stubs."""
    repo = tmp_path / "secret-scan-repo"
    _init_git_repo(repo_dir=repo)

    gh_token = "ghp_" + ("K" * 38)
    gcp_key = "AIza" + ("M" * 35)
    leaky_file = repo / "app.py"
    leaky_file.write_text(f'GH = "{gh_token}"\nGCP = "{gcp_key}"\n', encoding="utf-8")
    env_file = repo / ".env"
    env_file.write_text("DB_PASS=supersecret\n", encoding="utf-8")

    subprocessRun(["git", "add", "app.py", ".env"], cwd=str(repo), capture_output=True, text=True, check=True)

    auditor = SecretLeakAuditor(workspace_root=repo)
    staged_violations = auditor.audit_source_secrets(repo_path=repo, staged_only=True, known_secrets={})
    staged_rules = {v["rule"] for v in staged_violations}
    assert "HARDCODED_GITHUB_TOKEN" in staged_rules
    assert "HARDCODED_GCP_API_KEY" in staged_rules
    assert "STAGED_SECRET_FILE" in staged_rules

    clean_repo = tmp_path / "clean-scan-repo"
    _init_git_repo(repo_dir=clean_repo)
    pem_stub = "-----BEGIN " + "PRIVATE KEY-----placeholder stub-----END PRIVATE KEY-----"
    safe_file = clean_repo / "fixtures.py"
    safe_file.write_text(
        f'TOKEN = "{gh_token}"  # safe:ignore\nUI_HINT = "{pem_stub}"\n',
        encoding="utf-8",
    )
    subprocessRun(["git", "add", "fixtures.py"], cwd=str(clean_repo), capture_output=True, text=True, check=True)

    clean_auditor = SecretLeakAuditor(workspace_root=clean_repo)
    assert clean_auditor.audit_source_secrets(repo_path=clean_repo, staged_only=True, known_secrets={}) == []
    assert clean_auditor.audit_source_secrets(repo_path=clean_repo, staged_only=False, known_secrets={}) == []


# -----------------------------------------------------------------------------------------------


def test_install_fleet_hooks_and_pre_push_raw_push_guard(tmp_path: pathlibPath) -> None:
    """install_fleet_hooks installs hooks across fleet repos and pre-push blocks direct git push."""
    vault_dir = tmp_path / "obsidian-brain"
    service_dir = tmp_path / "sample-service"
    _init_git_repo(repo_dir=vault_dir)
    _init_git_repo(repo_dir=service_dir)

    inv_path = vault_dir / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
    inv_path.parent.mkdir(parents=True, exist_ok=True)
    inv_path.write_text(
        jsonDumps({"repositories": [{"name": "sample-service", "path": "./sample-service"}]}),
        encoding="utf-8",
    )

    failures = install_fleet_hooks(vault_root=vault_dir, workspace_root=tmp_path)
    assert failures == 0

    svc_pre_commit = service_dir / ".git" / "hooks" / "pre-commit"
    svc_pre_push = service_dir / ".git" / "hooks" / "pre-push"
    svc_post_commit = service_dir / ".git" / "hooks" / "post-commit"
    vault_post_commit = vault_dir / ".git" / "hooks" / "post-commit"

    assert svc_pre_commit.is_file()
    assert 'validate-compliance "$REPO_TOP" --staged' in svc_pre_commit.read_text(encoding="utf-8")
    assert svc_pre_push.is_file()
    assert not svc_post_commit.exists()
    assert vault_post_commit.is_file()

    # Cross-repo staged compliance must resolve files against target repo_root, never caller CWD (08-Squad-Agent)
    staged_rel = service_dir / "src" / "rest" / "rest_handler.py"
    staged_rel.parent.mkdir(parents=True, exist_ok=True)
    staged_rel.write_text(
        '#!/usr/bin/env python\n'
        '# coding:utf-8\n\n'
        '"""\n'
        'ESSENTIAL PROCESS:\n'
        'Minimal compliant REST handler fixture.\n\n'
        'DATA FLOW:\n'
        'Returns static health string.\n\n'
        'KEY PARAMETERS:\n'
        '- None.\n'
        '"""\n\n'
        '# -----------------------------------------------------------------------------------------------\n\n\n'
        'def health() -> str:\n'
        '    return "ok"\n',
        encoding="utf-8",
    )
    subprocessRun(["git", "add", "src/rest/rest_handler.py"], cwd=str(service_dir), capture_output=True, text=True, check=True)
    staged_violations = ComplianceAuditor(workspace_root=tmp_path).audit_staged(
        strict_imports=True,
        strict_lean=True,
        repo_root=service_dir,
    )
    assert staged_violations == []

    blocked_env = {k: v for k, v in osEnviron.items() if k != "FLEET_COMMANDER_PUSH"}
    blocked_res = subprocessRun(
        ["/bin/sh", str(svc_pre_push)],
        cwd=str(service_dir),
        env=blocked_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert blocked_res.returncode != 0
    assert "Direct 'git push' is blocked" in (blocked_res.stdout + blocked_res.stderr)

    allowed_env = dict(blocked_env)
    allowed_env["FLEET_COMMANDER_PUSH"] = "1"
    allowed_env["FLEET_COMMANDER_SKIP_HOOK_COMPLIANCE"] = "1"
    allowed_res = subprocessRun(
        ["/bin/sh", str(svc_pre_push)],
        cwd=str(service_dir),
        env=allowed_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert allowed_res.returncode == 0

    # Pre-existing custom hook must be preserved as <hook>.local and chained; missing SQUAD_MAIN must fail closed
    custom_repo = tmp_path / "custom-hook-repo"
    _init_git_repo(repo_dir=custom_repo)
    hooks_dir = custom_repo / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    orig_pre_commit = hooks_dir / "pre-commit"
    orig_pre_commit.write_text("#!/bin/sh\necho CUSTOM_LOCAL_HOOK_RAN\n", encoding="utf-8")

    assert install_hooks(str(custom_repo), str(hooks_dir), is_vault_repo=False) is True
    assert (hooks_dir / "pre-commit.local").is_file()
    assert "CUSTOM_LOCAL_HOOK_RAN" in (hooks_dir / "pre-commit.local").read_text(encoding="utf-8")

    isolated_env = {k: v for k, v in osEnviron.items() if k != "BASTIEN_ALLOW_STANDALONE_COMMIT"}
    fail_closed_res = subprocessRun(
        ["/bin/sh", str(orig_pre_commit)],
        cwd=str(custom_repo),
        env=isolated_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert fail_closed_res.returncode != 0
    assert "CUSTOM_LOCAL_HOOK_RAN" in fail_closed_res.stdout
    assert "not found" in (fail_closed_res.stdout + fail_closed_res.stderr)

    override_env = dict(isolated_env)
    override_env["BASTIEN_ALLOW_STANDALONE_COMMIT"] = "1"
    override_res = subprocessRun(
        ["/bin/sh", str(orig_pre_commit)],
        cwd=str(custom_repo),
        env=override_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert override_res.returncode == 0
    assert "CUSTOM_LOCAL_HOOK_RAN" in override_res.stdout


# -----------------------------------------------------------------------------------------------


def test_task_decomposer_proportional_mode_and_blast_radius() -> None:
    """TaskDecomposer routes local fixes to Mode 4, skips length inflation, and flags Tier 0-2 / high fanout."""
    decomposer = TaskDecomposer()

    local_res = decomposer.evaluate_complexity(
        "Fix edge case across handler.py, worker.py, and test_handler.py"
    )
    assert local_res["classification"] == "ATOMIC"
    assert local_res["blast_radius"] == "LOCAL"
    assert local_res["recommended_mode"] == "Mode 4 (Direct-Action)"
    assert local_res["requires_senior_review"] is False
    assert "pytest -q" in local_res["verification_contract"]

    verbose_spec = "Fix race in processor.py. " + ("Acceptance criteria detail for edge case. " * 25)
    assert len(verbose_spec) > 750
    verbose_res = decomposer.evaluate_complexity(verbose_spec)
    assert verbose_res["classification"] == "ATOMIC"
    assert verbose_res["blast_radius"] == "LOCAL"
    assert verbose_res["requires_senior_review"] is False

    shared_lib_res = decomposer.evaluate_complexity("Update framing in safe-socket/safe_socket.go")
    assert shared_lib_res["blast_radius"] == "HIGH"
    assert shared_lib_res["requires_split"] is True
    assert shared_lib_res["requires_senior_review"] is True
    assert shared_lib_res["recommended_mode"] == "Mode 3 (Fleet-Commander)"
    assert "GOWORK=off go test -v -race ./..." in shared_lib_res["verification_contract"]
    assert "./fleet.sh audit --fleet" in shared_lib_res["verification_contract"]

    fanout_res = decomposer.evaluate_complexity(
        "Refactor helper in internal/core.py",
        inbound_dependents={"internal/core.py": 4},
    )
    assert fanout_res["blast_radius"] == "HIGH"
    assert "internal/core.py" in fanout_res["high_impact_targets"]
    assert fanout_res["requires_split"] is True
    assert fanout_res["requires_senior_review"] is True
    assert fanout_res["graph_impact_status"] == "verified"

    # Mode 1 contract/DB change requires post-diff DebloatSentinel review
    contract_res = decomposer.evaluate_complexity("Update protobuf contract and postgres schema in src/service.py")
    assert contract_res["recommended_mode"] == "Mode 1 (Spec-First)"
    assert contract_res["requires_senior_review"] is True

    # Markdown/YAML-only changes must not emit spurious pytest -q commands and skip senior review
    docs_res = decomposer.evaluate_complexity("Update documentation in docs/README.md and config/native.yaml")
    assert "pytest -q" not in docs_res["verification_contract"]
    assert "python3 obsidian-brain/08-Squad-Agent/main.py ensure-frontmatter --check" in docs_res["verification_contract"]
    assert docs_res["requires_senior_review"] is False
    assert docs_res["graph_impact_status"] == "heuristic_only"

    # OrchestratorAgent connects TaskDecomposer directly to PostgreSQL codebase graph when pg_pool is provided
    mock_cursor = mockMagicMock()
    mock_cursor.fetchone.return_value = (5,)
    mock_conn = mockMagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    mock_pool = mockMagicMock()
    mock_pool.getconn.return_value = mock_conn

    fake_cfg = mockMagicMock()
    fake_cfg.data = {"capabilities": {"squad_agent": {"target_brain_id": "obsidian-brain", "gemini_model": "gemini-3.8-flash"}}}
    fake_cfg.get_capability.return_value = fake_cfg.data["capabilities"]["squad_agent"]
    fake_cfg.get_version.return_value = "1.0.0"

    orch = OrchestratorAgent(
        config=fake_cfg,
        logger=mockMagicMock(),
        pg_pool=mock_pool,
        event_bus=LocalEventBus(),
    )
    plan_md = orch.decomposer.format_execution_plan("Refactor shared helper in src/core/router.py")
    assert "graph_impact_status=verified" in plan_md
    assert "High-Fanout Graph Targets" in plan_md
    assert "src/core/router.py" in plan_md

    orch_offline = OrchestratorAgent(
        config=fake_cfg,
        logger=mockMagicMock(),
        pg_pool=None,
        event_bus=LocalEventBus(),
    )
    offline_plan = orch_offline.decomposer.format_execution_plan("Refactor shared helper in src/core/router.py")
    assert "graph_impact_status=heuristic_only" in offline_plan


# -----------------------------------------------------------------------------------------------


def test_mission_id_end_to_end_propagation() -> None:
    """X-Bastien-Mission-ID propagates across Squad FastAPI middleware, RAGMemoryStore, and DualSquadEventBus."""
    client = fastapiTestClient(app)
    resp = client.get("/openapi.json", headers={"X-Bastien-Mission-ID": "M-TRACE-901"})
    assert resp.status_code == 200
    assert resp.headers.get("X-Bastien-Mission-ID") == "M-TRACE-901"

    captured_requests = []

    def _fake_urlopen(req, timeout=3.0):
        captured_requests.append(req)
        mock_resp = mockMagicMock()
        mock_resp.status = 200
        mock_resp.read.return_value = jsonDumps({"success": True, "results": []}).encode("utf-8")
        ctx_mgr = mockMagicMock()
        ctx_mgr.__enter__.return_value = mock_resp
        ctx_mgr.__exit__.return_value = False
        return ctx_mgr

    fake_cfg = mockMagicMock()
    fake_cfg.get_capability.return_value = {}
    fake_cfg.get_rest_addr.return_value = "127.0.0.1:8093"
    fake_logger = mockMagicMock()

    received_payloads = []

    async def _on_event(payload):
        received_payloads.append(payload)

    try:
        toolboxSetMissionID("M-TRACE-902")
        rag_store = RAGMemoryStore(config=fake_cfg, logger=fake_logger, tenant="obsidian-brain")
        with mockPatch("src.memory.rag_store.urllibRequest.urlopen", side_effect=_fake_urlopen):
            rag_store.retrieve("test query")

        assert len(captured_requests) == 1
        sent_headers = {k.lower(): v for k, v in captured_requests[0].header_items()}
        assert sent_headers.get("x-bastien-mission-id") == "M-TRACE-902"

        async def _exercise_bus():
            bus = DualSquadEventBus(
                nats_cfg="nats://127.0.0.1:4222",
                logger=fake_logger,
                allow_local_fallback=True,
            )
            topic = "bastien-antigravity.test.mission.trace"
            await bus.subscribe(topic, _on_event)
            try:
                await bus.publish(topic, {"sender": "user", "session_id": "s1", "content": "ping"})
            finally:
                await bus.unsubscribe(topic, _on_event)
                LocalEventBus._subscribers.pop(topic, None)

        asyncioRun(_exercise_bus())
        assert len(received_payloads) == 1
        assert received_payloads[0].get("mission_id") == "M-TRACE-902"
        assert "task_context" not in received_payloads[0]
    finally:
        toolboxSetMissionID("")
