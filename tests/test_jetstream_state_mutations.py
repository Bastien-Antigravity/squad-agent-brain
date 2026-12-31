#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Zone-1 standalone unit and adversarial tests for NATS JetStream durable fleet
state-mutation publishing in DualSquadEventBus and CommandController.

DATA FLOW:
1. Exercises DualSquadEventBus.ensure_state_stream() and publish_state_mutation()
   against an in-process JetStream mock verifying stream auto-provisioning, ACL subject
   routing, PubAck sequence durability, UTC envelopes, and WireTap recording.
2. Exercises adversarial JetStream timeout/offline faults confirming fail-fast
   enforcement when allow_local_fallback=False and LocalEventBus degradation when True.
3. Exercises CommandController mutation hooks (mode switch, incident actions, autorepair
   toggle/unfreeze, agent supervision) in an isolated tmp_path vault.

KEY PARAMETERS:
- tmp_path: Pytest isolated temporary directory fixture (zero live vault/DB access).
"""

from asyncio import gather as asyncioGather, run as asyncioRun, sleep as asyncioSleep
from json import loads as jsonLoads
from pathlib import Path as pathPath
from types import SimpleNamespace as typesSimpleNamespace
from typing import Any as typeAny, Dict as typeDict, List as typeList, Tuple as typeTuple
from unittest.mock import AsyncMock as mockAsyncMock, MagicMock as mockMagicMock, patch as mockPatch

from pytest import raises as pytestRaises
from nats.js.errors import NotFoundError as natsJsNotFoundError
from microservice_toolbox.messaging.config import NatsConfig as toolboxNatsConfig
from microservice_toolbox.trace import get_mission_id as toolboxGetMissionID, set_mission_id as toolboxSetMissionID
from microservice_toolbox.wiretap import set_enabled as wiretapSetEnabled, snapshot as wiretapSnapshot

from src.core.controller import CommandController
from src.messaging.dual_bus import DualSquadEventBus
from src.messaging.local_bus import LocalEventBus

# -----------------------------------------------------------------------------------------------


class _FakeJetStreamContext:
    """In-memory NATS JetStream context double for Zone-1 deterministic tests."""

    def __init__(self, *, precreate_stream: bool = False, fail_publish: typeAny = None) -> None:
        self.streams: typeDict[str, typeAny] = {}
        if precreate_stream:
            self.streams["SQUAD_FLEET_STATE"] = typesSimpleNamespace(config=typesSimpleNamespace(name="SQUAD_FLEET_STATE"))
        self.added_streams: typeList[typeAny] = []
        self.published: typeList[typeTuple[str, bytes, typeDict[str, typeAny]]] = []
        self.fail_publish = fail_publish

    async def stream_info(self, name: str) -> typeAny:
        if name not in self.streams:
            raise natsJsNotFoundError(code=404, err_code=10059, description="stream not found")
        return self.streams[name]

    async def add_stream(self, config: typeAny) -> typeAny:
        self.added_streams.append(config)
        self.streams[config.name] = typesSimpleNamespace(config=config)
        return self.streams[config.name]

    async def publish(
        self,
        subject: str,
        payload: bytes = b"",
        timeout: typeAny = None,
        stream: typeAny = None,
        headers: typeAny = None,
        msg_ttl: typeAny = None,
    ) -> typeAny:
        if self.fail_publish is not None:
            raise self.fail_publish
        self.published.append((subject, payload, {"timeout": timeout, "headers": headers or {}}))
        return typesSimpleNamespace(stream="SQUAD_FLEET_STATE", seq=len(self.published), duplicate=False)


# -----------------------------------------------------------------------------------------------


def _make_connected_bus(
    *,
    js_ctx: _FakeJetStreamContext,
    allow_local_fallback: bool = False,
) -> DualSquadEventBus:
    """Creates a DualSquadEventBus wired to a fake connected NATS/JetStream handle."""
    logger = mockMagicMock()
    cfg = toolboxNatsConfig(servers=["nats://localhost:4222"], client_id="test_squad_js")
    bus = DualSquadEventBus(cfg, logger, allow_local_fallback=allow_local_fallback)
    fake_nc = mockMagicMock()
    fake_nc.jetstream.return_value = js_ctx
    fake_nc.close = mockAsyncMock()
    bus.nc = fake_nc
    bus.nats_connected = True
    return bus


# -----------------------------------------------------------------------------------------------


def _create_isolated_vault(*, tmp_path: pathPath, initial_mode: str = "4") -> pathPath:
    """Builds a minimal isolated obsidian-brain governance vault under tmp_path."""
    vault = tmp_path / "isolated-vault"
    cfg_dir = vault / "00-AI-Orchestration" / "Config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (vault / "08-Squad-Agent").mkdir(parents=True, exist_ok=True)

    (cfg_dir / "MODE-MANUAL.md").write_text(
        f"---\nactive_mode: {initial_mode}\n---\n# Mode Manual\n",
        encoding="utf-8",
    )
    (vault / "00-AI-Orchestration" / "AI-Session-State.md").write_text(
        f'---\nactive-protocol: "[[MODE-MANUAL#Mode-{initial_mode}]]"\n---\n',
        encoding="utf-8",
    )
    (vault / "AI-Session-State.md").write_text(
        f'---\nactive-protocol: "[[MODE-MANUAL#Mode-{initial_mode}]]"\n---\n',
        encoding="utf-8",
    )
    return vault


# -----------------------------------------------------------------------------------------------


def test_jetstream_auto_provisions_stream_and_publishes_primary_and_satellite_mutations() -> None:
    """DualSquadEventBus provisions SQUAD_FLEET_STATE once and routes primary/satellite mutations."""
    js_ctx = _FakeJetStreamContext(precreate_stream=False)
    bus = _make_connected_bus(js_ctx=js_ctx, allow_local_fallback=False)

    async def _run() -> None:
        prev_mission_id = toolboxGetMissionID()
        toolboxSetMissionID("mission-js-001")
        wiretapSetEnabled(True)
        try:
            ack1 = await bus.publish_state_mutation(
                mutation_type="mode_switched",
                payload={"mode": "1", "mode_name": "Spec-First"},
                brain_id="obsidian-brain",
            )
            ack2 = await bus.publish_state_mutation(
                mutation_type="incident_mutated",
                payload={"incident_id": "inc-99", "action": "approved"},
                brain_id="trading-brain",
            )
        finally:
            wiretapSetEnabled(False)
            toolboxSetMissionID(prev_mission_id or "")

        assert len(js_ctx.added_streams) == 1
        stream_cfg = js_ctx.added_streams[0]
        assert stream_cfg.name == "SQUAD_FLEET_STATE"
        assert stream_cfg.subjects == [
            "bastien-antigravity.squad.state.>",
            "bastien-antigravity.*.squad.state.>",
        ]

        assert ack1["published"] is True
        assert ack1["durable"] is True
        assert ack1["stream"] == "SQUAD_FLEET_STATE"
        assert ack1["seq"] == 1
        assert ack1["subject"] == "bastien-antigravity.squad.state.mode_switched"

        assert ack2["published"] is True
        assert ack2["durable"] is True
        assert ack2["seq"] == 2
        assert ack2["subject"] == "bastien-antigravity.trading-brain.squad.state.incident_mutated"

        subj1, raw1, meta1 = js_ctx.published[0]
        env1 = jsonLoads(raw1.decode("utf-8"))
        assert subj1 == "bastien-antigravity.squad.state.mode_switched"
        assert env1["mutation_type"] == "mode_switched"
        assert env1["brain_id"] == "obsidian-brain"
        assert env1["mission_id"] == "mission-js-001"
        assert env1["timestamp"].endswith("+00:00") or env1["timestamp"].endswith("Z")
        assert env1["data"]["mode"] == "1"
        assert meta1["headers"]["Nats-Msg-Id"] == ack1["event_id"]

        snap = wiretapSnapshot()
        assert any(edge.get("protocol") == "NATS JETSTREAM" for edge in snap)

    asyncioRun(_run())


# -----------------------------------------------------------------------------------------------


def test_jetstream_publish_fail_fast_vs_local_fallback_adversarial() -> None:
    """Adversarial faults fail fast without fallback, and degrade cleanly only when opted in."""
    async def _run() -> None:
        # 1. JetStream ACK timeout with allow_local_fallback=False must raise RuntimeError
        failing_js = _FakeJetStreamContext(precreate_stream=True, fail_publish=TimeoutError("ack timeout"))
        strict_bus = _make_connected_bus(js_ctx=failing_js, allow_local_fallback=False)
        with pytestRaises(RuntimeError, match="failed JetStream publish"):
            await strict_bus.publish_state_mutation(
                mutation_type="mode_switched",
                payload={"mode": "3"},
            )
        strict_bus.logger.error.assert_called()

        # 2. Disconnected bus with allow_local_fallback=False must raise RuntimeError
        offline_strict = DualSquadEventBus("nats://localhost:4222", mockMagicMock(), allow_local_fallback=False)
        with pytestRaises(RuntimeError, match="local fallback is disabled"):
            await offline_strict.publish_state_mutation(
                mutation_type="autorepair_toggled",
                payload={"enabled": False},
            )

        # 3. Invalid/empty mutation_type fails fast with ValueError
        with pytestRaises(ValueError, match="mutation_type"):
            await strict_bus.publish_state_mutation(mutation_type="!!!", payload={})

        # 4. Opt-in allow_local_fallback=True degrades to LocalEventBus with durable=False
        LocalEventBus._subscribers = None
        received: typeList[typeDict[str, typeAny]] = []

        async def _cb(event: typeDict[str, typeAny]) -> None:
            received.append(event)

        LocalEventBus.subscribe("bastien-antigravity.squad.state.autorepair_toggled", _cb)
        fallback_bus = DualSquadEventBus("nats://localhost:4222", mockMagicMock(), allow_local_fallback=True)
        res = await fallback_bus.publish_state_mutation(
            mutation_type="autorepair_toggled",
            payload={"enabled": True},
        )
        await asyncioSleep(0.02)
        assert res["published"] is True
        assert res["durable"] is False
        assert res["stream"] == "LOCAL_FALLBACK"
        assert len(received) == 1
        assert received[0]["mutation_type"] == "autorepair_toggled"

    asyncioRun(_run())


# -----------------------------------------------------------------------------------------------


def test_controller_emits_jetstream_state_mutations_across_lifecycle(tmp_path: pathPath) -> None:
    """CommandController publishes durable JetStream mutations across mode, incident, and agent actions."""
    vault = _create_isolated_vault(tmp_path=tmp_path, initial_mode="4")
    js_ctx = _FakeJetStreamContext(precreate_stream=True)
    bus = _make_connected_bus(js_ctx=js_ctx, allow_local_fallback=False)

    mock_cfg = mockMagicMock()
    mock_cfg.data = {"capabilities": {"squad_agent": {"target_brain_id": "obsidian-brain"}}}
    mock_cfg.get_version.return_value = "1.2.3"
    mock_logger = mockMagicMock()

    with mockPatch("src.core.controller.get_pg_pool", return_value=None):
        controller = CommandController(config=mock_cfg, logger=mock_logger)
    controller.repo_root = vault / "08-Squad-Agent"
    controller.event_bus = bus

    healer = mockMagicMock()
    healer.approve_incident = mockAsyncMock(return_value=(True, {"incident_id": "inc-42", "status": "APPROVED", "brain_id": "obsidian-brain"}))
    healer.reject_incident = mockAsyncMock(return_value=(True, {"incident_id": "inc-43", "status": "REJECTED", "brain_id": "obsidian-brain"}))
    healer.resolve_incident = mockAsyncMock(return_value=(True, {"incident_id": "inc-44", "status": "RESOLVED", "brain_id": "obsidian-brain"}))
    healer.set_enabled.return_value = {"enabled": False, "auto_apply": False, "paused_reason": "maintenance"}
    healer.unfreeze_service.return_value = {"service_name": "log-server", "was_frozen": True}
    controller.incident_healer = healer

    class _FakeAgent:
        role_name = "qa"
        target_brain_id = "obsidian-brain"
        running = False

        async def start(self) -> None:
            self.running = True

    async def _run() -> None:
        ok_mode, _ = await controller.switch_mode("1")
        assert ok_mode is True
        assert await controller.get_active_mode() == "1"

        ok_app, _ = await controller.approve_incident("inc-42")
        assert ok_app is True
        ok_rej, _ = await controller.reject_incident("inc-43", reason="false positive")
        assert ok_rej is True
        ok_res, _ = await controller.resolve_incident("inc-44", note="manual fix")
        assert ok_res is True

        controller.set_autorepair_enabled(False, reason="maintenance")
        controller.unfreeze_autorepair_service("log-server", brain_id="trading-brain")
        ready = await controller.start_and_supervise_agents([_FakeAgent()])
        assert ready == 1

        if controller._background_tasks:
            await asyncioGather(*list(controller._background_tasks))

    asyncioRun(_run())

    subjects = [subj for subj, _, _ in js_ctx.published]
    assert "bastien-antigravity.squad.state.mode_switched" in subjects
    assert "bastien-antigravity.squad.state.incident_mutated" in subjects
    assert "bastien-antigravity.squad.state.autorepair_toggled" in subjects
    assert "bastien-antigravity.trading-brain.squad.state.autorepair_service_unfrozen" in subjects
    assert "bastien-antigravity.squad.state.agents_supervised" in subjects
    assert len(subjects) == 7
