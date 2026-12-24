#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Self-contained Zone-1 unit tests verifying Docker usability, config-only gemini_model
resolution, role-owned non-filesystem tool access, host-to-container workspace path
translation, plain external git repository discovery and non-Bastien compliance exemption,
core agent wildcard cross-brain routing, REST brain reload endpoints, and scaffolder git/compose wiring.

DATA FLOW:
1. Provisions isolated temporary directories with zero sibling repository dependencies.
2. Exercises BaseAgent, AutoRepairCoordinator, WorkspaceDiscovery, CommandController,
   SquadRESTHandler, and scaffold_microservice against realistic Docker/multi-brain fixtures.
3. Verifies zero hardcoded LLM defaults, strict eval readonly isolation, and end-to-end routing.

KEY PARAMETERS:
- SQUAD_DIR: Root directory of 08-Squad-Agent.
"""

from os import environ as osEnviron
from pathlib import Path as pathPath
from sys import path as sysPath
from tempfile import TemporaryDirectory as tempfileTemporaryDirectory
from unittest import IsolatedAsyncioTestCase as unittestIsolatedAsyncioTestCase, main as unittestMain
from unittest.mock import MagicMock as mockMagicMock, patch as mockPatch
from fastapi import FastAPI as fastapiFastAPI
from fastapi.testclient import TestClient as fastapiTestClient
from yaml import safe_load as yamlSafeLoad

SQUAD_DIR = pathPath(__file__).resolve().parent.parent
TOOLBOX_PY_DIR = SQUAD_DIR.parent.parent / "microservice-toolbox" / "python"
for _candidate in (str(TOOLBOX_PY_DIR), str(SQUAD_DIR)):
    if _candidate not in sysPath:
        sysPath.insert(0, _candidate)

import src.bootstrap as _bootstrap  # noqa: F401
from src.agents.autorepair import AutoRepairCoordinator
from src.agents.base_agent import BaseAgent
from src.agents.developer import DeveloperAgent
from src.agents.docindexer import DocIndexerAgent
from src.agents.oracle import OracleAgent
from src.agents.orchestrator import OrchestratorAgent
from src.agents.workspace_discovery import (
    discover_registered_domain_workspaces,
    is_bastien_compliant_workspace,
    translate_workspace_path,
)
from src.core.controller import CommandController
from src.lib.orchestration_lib import resolve_vault_and_workspace
from src.lifecycle.scaffold_microservice import main as scaffold_microservice_main
from src.lifecycle.scaffold_new_brain import scaffold_workspace
from src.rest.rest_handler import SquadRESTHandler

# -----------------------------------------------------------------------------------------------


class _FakeBus:
    """Minimal in-memory SquadEventBus stub for Zone-1 unit testing."""

    def __init__(self) -> None:
        self.published = []
        self.subscriptions = []

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def subscribe(self, topic: str, callback, role=None) -> list:
        self.subscriptions.append((topic, role, callback))
        return []

    async def unsubscribe(self, topic: str, callback, nats_subs=None) -> None:
        return None

    async def publish(self, topic: str, payload: dict) -> None:
        self.published.append((topic, payload))


# -----------------------------------------------------------------------------------------------


def _make_cfg(*, gemini_model: str = "gemini-3.8-flash", include_model: bool = True, llm_model: str = "") -> mockMagicMock:
    """Builds a minimal mock AppConfig with configurable gemini_model / llm.model entries."""
    squad_cap = {"target_brain_id": "obsidian-brain", "autorepair": {"enabled": False}}
    if include_model:
        squad_cap["gemini_model"] = gemini_model
    if llm_model:
        squad_cap["llm"] = {"model": llm_model}
    cfg = mockMagicMock()
    cfg.data = {"capabilities": {"squad_agent": squad_cap, "nats": {"subject_prefix": "bastien-antigravity"}}}
    cfg.get_capability.side_effect = lambda name: cfg.data["capabilities"].get(name, {})
    cfg.get_version.return_value = "0.0.1"
    cfg.get_rest_addr.return_value = "127.0.0.1:8093"
    return cfg


# -----------------------------------------------------------------------------------------------


class TestDockerAndMultiBrainReadiness(unittestIsolatedAsyncioTestCase):
    """Zone-1 tests for Docker readiness, config-only model, multi-brain routing, and external repos."""

    async def test_config_only_gemini_model_and_fail_fast_when_missing(self) -> None:
        """BaseAgent and AutoRepair must not hardcode model defaults and must fail fast if unset."""
        bus = _FakeBus()
        logger = mockMagicMock()
        cfg_missing = _make_cfg(include_model=False)

        with mockPatch.dict(osEnviron, {"GEMINI_MODEL": ""}, clear=False):
            agent = BaseAgent(
                role_name="architect",
                prompt_file="01-Architect/Prompt-Architect.md",
                config=cfg_missing,
                logger=logger,
                pg_pool=None,
                event_bus=bus,
            )
            self.assertEqual(agent.model_name, "")

            agent.client = mockMagicMock()
            await agent.think_and_respond("sess-no-model", fallback_message="Review code")
            agent.client.models.generate_content.assert_not_called()
            self.assertEqual(len(bus.published), 1)
            self.assertIn("[Config Error]", bus.published[0][1]["content"])

            healer = AutoRepairCoordinator(
                config=cfg_missing,
                logger=logger,
                pg_pool=None,
                event_bus=bus,
            )
            self.assertEqual(healer.model_name, "")
            healer.genai_client = mockMagicMock()
            rca = await healer._run_rca({"service_name": "demo", "message": "boom"}, 4, [], "", "")
            healer.genai_client.models.generate_content.assert_not_called()
            self.assertIn("demo", rca["root_cause"])

            cfg_llm = _make_cfg(include_model=False, llm_model="gemini-3.8-flash")
            agent_from_llm = BaseAgent(
                role_name="architect",
                prompt_file="01-Architect/Prompt-Architect.md",
                config=cfg_llm,
                logger=logger,
                pg_pool=None,
                event_bus=bus,
            )
            self.assertEqual(agent_from_llm.model_name, "gemini-3.8-flash")

            healer_from_llm = AutoRepairCoordinator(
                config=cfg_llm,
                logger=logger,
                pg_pool=None,
                event_bus=bus,
            )
            self.assertEqual(healer_from_llm.model_name, "gemini-3.8-flash")

    # -------------------------------------------------------------------------------------------

    async def test_role_owned_non_fs_tools_unblocked_in_daemon_and_locked_in_eval_readonly(self) -> None:
        """Orchestrator/Oracle/DocIndexer keep role-owned non-FS tools in daemon mode but lock on enable_readonly_mode."""
        cfg = _make_cfg()
        logger = mockMagicMock()
        bus = _FakeBus()

        orch = OrchestratorAgent(config=cfg, logger=logger, pg_pool=None, event_bus=bus)
        oracle = OracleAgent(config=cfg, logger=logger, pg_pool=None, event_bus=bus)
        doc_idx = DocIndexerAgent(config=cfg, logger=logger, pg_pool=None, event_bus=bus)

        self.assertIn("record_strategic_milestone", [t.__name__ for t in orch._get_effective_tools()])
        self.assertIn("record_strategic_milestone", [t.__name__ for t in oracle._get_effective_tools()])
        self.assertIn("index_brain_document", [t.__name__ for t in doc_idx._get_effective_tools()])
        self.assertIn("purge_brain_index", [t.__name__ for t in doc_idx._get_effective_tools()])

        # Filesystem mutations remain strictly blocked in daemon mode
        res_fs = await orch.execute_tool("write_workspace_file", {"path": "x.py", "content": "x=1"})
        self.assertIn("disabled in read-only mode", res_fs)

        # Role-owned milestone tool executes in daemon mode and publishes to strategic subject
        res_ms = await orch.execute_tool(
            "record_strategic_milestone",
            {"session_id": "s1", "milestone": "M1", "action": "ship", "outcome": "ok"},
        )
        self.assertIn("successfully recorded", res_ms)
        self.assertTrue(any(topic == "bastien-antigravity.strategic.milestone" for topic, _ in bus.published))

        # Strict eval readonly locks even role-owned tools
        orch.enable_readonly_mode()
        self.assertNotIn("record_strategic_milestone", [t.__name__ for t in orch._get_effective_tools()])
        doc_idx.enable_readonly_mode()
        self.assertNotIn("index_brain_document", [t.__name__ for t in doc_idx._get_effective_tools()])

    # -------------------------------------------------------------------------------------------

    def test_workspace_path_translation_host_and_docker_mounts(self) -> None:
        """Translates host paths into EXTRA_WORKSPACES_DIR and /workspaces paths back to host mounts."""
        with tempfileTemporaryDirectory() as tmpdir:
            root = pathPath(tmpdir).resolve()
            extra_mount = root / "container_workspaces"
            domain_ws = extra_mount / "trading-ws"
            domain_vault = domain_ws / "trading-brain"
            domain_vault.mkdir(parents=True)

            with mockPatch.dict(osEnviron, {"EXTRA_WORKSPACES_DIR": str(extra_mount)}, clear=False):
                mapped_ws = translate_workspace_path(
                    raw_path=pathPath("/Users/alice/docker-deployment/workspaces/trading-ws"),
                )
                mapped_vault = translate_workspace_path(
                    raw_path=pathPath("/Users/alice/docker-deployment/workspaces/trading-ws/trading-brain"),
                )
                self.assertEqual(mapped_ws, domain_ws.resolve())
                self.assertEqual(mapped_vault, domain_vault.resolve())

            host_central = root / "host_central"
            host_ext = host_central / "docker-deployment" / "workspaces" / "external-app"
            host_ext.mkdir(parents=True)
            with mockPatch.dict(osEnviron, {"EXTRA_WORKSPACES_DIR": ""}, clear=False):
                mapped_back = translate_workspace_path(
                    raw_path=pathPath("/workspaces/external-app"),
                    central_workspace_root=host_central,
                )
                self.assertEqual(mapped_back, host_ext.resolve())

    # -------------------------------------------------------------------------------------------

    async def test_external_git_repo_discovery_and_non_bastien_compliance_exemption(self) -> None:
        """Plain git repos in EXTRA_WORKSPACES_DIR are discovered as external_repo and skip Bastien ComplianceAuditor."""
        with tempfileTemporaryDirectory() as tmpdir:
            root = pathPath(tmpdir).resolve()
            central_ws = root / "Bastien-Antigravity"
            central_vault = central_ws / "obsidian-brain"
            central_vault.mkdir(parents=True)

            extra_dir = root / "workspaces"
            ext_repo = extra_dir / "my-saas-app"
            (ext_repo / ".git").mkdir(parents=True)
            (ext_repo / "README.md").write_text("# My SaaS App\nPlain Python FastAPI service.\n", encoding="utf-8")

            domain_ws = extra_dir / "trading-ws"
            (domain_ws / "trading-brain" / "00-AI-Orchestration").mkdir(parents=True)

            with mockPatch.dict(osEnviron, {"EXTRA_WORKSPACES_DIR": str(extra_dir)}, clear=False):
                discovered = discover_registered_domain_workspaces(
                    central_vault_root=central_vault,
                    central_workspace_root=central_ws,
                )
                by_id = {d["brain_id"]: d for d in discovered}
                self.assertIn("my-saas-app", by_id)
                self.assertEqual(by_id["my-saas-app"]["workspace_kind"], "external_repo")
                self.assertIn("trading-brain", by_id)
                self.assertEqual(by_id["trading-brain"]["workspace_kind"], "domain_brain")

                self.assertFalse(
                    is_bastien_compliant_workspace(
                        workspace_path=ext_repo,
                        central_workspace_root=central_ws,
                    )
                )
                self.assertTrue(
                    is_bastien_compliant_workspace(
                        workspace_path=domain_ws,
                        central_workspace_root=central_ws,
                    )
                )

                dev = DeveloperAgent(
                    config=_make_cfg(),
                    logger=mockMagicMock(),
                    pg_pool=None,
                    event_bus=_FakeBus(),
                )
                dev.current_task_context = {
                    "target_brain_id": "my-saas-app",
                    "target_workspace_path": str(ext_repo),
                    "workspace_kind": "external_repo",
                }
                prompt = dev._load_system_prompt()
                self.assertIn("compliance_profile: external", prompt)
                self.assertIn("My SaaS App", prompt)
                self.assertNotIn("CANONICAL ECOSYSTEM & ANTI-BLOAT GUARDRAILS", prompt)

                # Plain non-Bastien Python (whole-module import os, no Triple-Block header) writes cleanly without violations
                write_res = await dev.execute_tool(
                    "write_workspace_file",
                    {"path": "app.py", "content": "import os\n\ndef main():\n    return os.getcwd()\n"},
                )
                self.assertEqual(write_res, "Success writing to file app.py")
                self.assertTrue((ext_repo / "app.py").is_file())

    # -------------------------------------------------------------------------------------------

    async def test_core_agent_wildcard_subscription_and_auto_task_context_hydration(self) -> None:
        """Core engineering agents subscribe to bastien-antigravity.*.squad.chat and hydrate missing task_context."""
        with tempfileTemporaryDirectory() as tmpdir:
            extra_dir = pathPath(tmpdir).resolve() / "workspaces"
            ext_repo = extra_dir / "external-cli"
            (ext_repo / ".git").mkdir(parents=True)

            bus = _FakeBus()
            dev = DeveloperAgent(
                config=_make_cfg(),
                logger=mockMagicMock(),
                pg_pool=None,
                event_bus=bus,
            )
            await dev.start()

            subscribed_topics = [topic for topic, _, _ in bus.subscriptions]
            self.assertIn("bastien-antigravity.squad.chat", subscribed_topics)
            self.assertIn("bastien-antigravity.*.squad.chat", subscribed_topics)

            captured = {}

            async def _capture_think(session_id, **kwargs):
                captured["session_id"] = session_id
                captured.update(kwargs)

            with mockPatch.dict(osEnviron, {"EXTRA_WORKSPACES_DIR": str(extra_dir)}, clear=False), \
                 mockPatch.object(dev, "think_and_respond", side_effect=_capture_think):
                await dev.on_chat_message({
                    "sender": "user",
                    "session_id": "sess-ext-1",
                    "content": "@developer add health endpoint",
                    "source_brain_id": "external-cli",
                    "reply_topic": "bastien-antigravity.external-cli.squad.chat",
                })

            self.assertEqual(captured.get("source_brain"), "external-cli")
            ctx = captured.get("task_context") or {}
            self.assertEqual(ctx.get("target_brain_id"), "external-cli")
            self.assertEqual(ctx.get("target_workspace_path"), str(ext_repo.resolve()))
            self.assertEqual(ctx.get("workspace_kind"), "external_repo")

    # -------------------------------------------------------------------------------------------

    async def test_rest_brains_endpoints_and_commands_allowed_over_rest_flag(self) -> None:
        """REST exposes /api/v1/squad/brains, /reload, and allowed_over_rest flags on /commands."""
        with tempfileTemporaryDirectory() as tmpdir:
            extra_dir = pathPath(tmpdir).resolve() / "workspaces"
            domain_ws = extra_dir / "quant-ws"
            prompt_dir = domain_ws / "quant-brain" / "07-Core-KMS" / "Role-Prompts" / "20-AlphaBot"
            prompt_dir.mkdir(parents=True)
            (prompt_dir / "Prompt-AlphaBot.md").write_text("# AlphaBot\nSignal researcher.\n", encoding="utf-8")

            bus = _FakeBus()
            cfg = _make_cfg()
            logger = mockMagicMock()
            controller = CommandController(config=cfg, logger=logger)
            controller.pool = None
            controller.event_bus = bus

            app = fastapiFastAPI()
            handler = SquadRESTHandler(controller, logger)
            handler.register_routes(app)

            with mockPatch.dict(
                osEnviron,
                {"EXTRA_WORKSPACES_DIR": str(extra_dir), "GITHUB_TOKEN": "ghp_test_token"},
                clear=False,
            ):
                with fastapiTestClient(app) as client:
                    cmd_resp = client.get("/api/v1/squad/commands")
                    self.assertEqual(cmd_resp.status_code, 200)
                    cmd_by_name = {c["name"]: c for c in cmd_resp.json()["commands"]}
                    self.assertTrue(cmd_by_name["validate-compliance"]["allowed_over_rest"])
                    self.assertFalse(cmd_by_name["scaffold-microservice"]["allowed_over_rest"])

                    brains_resp = client.get("/api/v1/squad/brains")
                    self.assertEqual(brains_resp.status_code, 200)
                    brain_ids = [b["brain_id"] for b in brains_resp.json()["brains"]]
                    self.assertIn("obsidian-brain", brain_ids)
                    self.assertIn("quant-brain", brain_ids)

                    reload_1 = client.post("/api/v1/squad/brains/reload")
                    self.assertEqual(reload_1.status_code, 200)
                    self.assertIn("quant-brain:alphabot", reload_1.json()["added_agents"])

                    # Second reload must be idempotent (zero duplicate agents added)
                    reload_2 = client.post("/api/v1/squad/brains/reload")
                    self.assertEqual(reload_2.status_code, 200)
                    self.assertEqual(reload_2.json()["added_agents"], [])

    # -------------------------------------------------------------------------------------------

    def test_scaffold_microservice_git_init_develop_and_domain_compose_registration(self) -> None:
        """Scaffolding a microservice in a domain workspace initializes git on develop and registers compose service."""
        vault_root, _ = resolve_vault_and_workspace(__file__)
        with tempfileTemporaryDirectory() as tmpdir:
            ws_dest = pathPath(tmpdir).resolve() / "fin-workspace"
            brain_name = "fin-brain"
            with mockPatch("src.lifecycle.scaffold_new_brain._register_workspace_with_rag"):
                scaffold_workspace(brain_name, ws_dest, vault_root, dry_run=False, fleet_mode="docker")

            svc_name = "risk-calc"
            with mockPatch(
                "sys.argv",
                [
                    "scaffold_microservice.py",
                    "--name",
                    svc_name,
                    "--lang",
                    "go",
                    "--port",
                    "18420",
                    "--layer",
                    "L3",
                    "--fleet-mode",
                    "docker",
                    "--brain",
                    str(ws_dest / brain_name),
                ],
            ):
                scaffold_microservice_main()

            svc_dir = ws_dest / svc_name
            self.assertTrue((svc_dir / ".git").is_dir(), "Scaffolded microservice must initialize a git repo")
            head_text = (svc_dir / ".git" / "HEAD").read_text(encoding="utf-8").strip()
            self.assertEqual(head_text, "ref: refs/heads/develop")

            compose_data = yamlSafeLoad((ws_dest / "docker-compose.yaml").read_text(encoding="utf-8"))
            self.assertIn(svc_name, compose_data.get("services", {}))
            svc_entry = compose_data["services"][svc_name]
            self.assertEqual(svc_entry["build"]["context"], f"./{svc_name}")
            self.assertIn("teleremote-network", svc_entry["networks"])
            self.assertIn("${HOST_IP:-127.0.0.2}:18420:18420", svc_entry["ports"])


if __name__ == "__main__":
    unittestMain()
