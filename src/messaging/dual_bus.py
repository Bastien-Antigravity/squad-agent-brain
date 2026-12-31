#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Provides the DualSquadEventBus concrete NATS-backed event bus with JetStream durable
fleet state-mutation publishing, fail-fast production enforcement, and opt-in in-memory
LocalEventBus fallback for offline testing.
Failure Policy: Fail-Fast on NATS/JetStream publish errors when allow_local_fallback is False.

DATA FLOW:
1. Connects to the configured NATS broker via microservice_toolbox.messaging.connector.
2. Routes chat publishes and subscriptions across @role, cross-brain, and broadcast NATS subjects.
3. Auto-provisions JetStream stream SQUAD_FLEET_STATE and publishes ACKed fleet state mutations.
4. Deduplicates inbound NATS messages per subscriber callback via EventDeduplicator.

KEY PARAMETERS:
- nats_cfg: NatsConfig instance or NATS URI string.
- logger: UniLog or compatible Logger instance.
- allow_local_fallback: Explicit opt-in flag permitting offline LocalEventBus fallback.
- state_stream_name: JetStream stream storing fleet state mutations (default: SQUAD_FLEET_STATE).
"""

from datetime import datetime as dtDatetime, timezone as dtTimezone
from json import dumps as jsonDumps, loads as jsonLoads
from os import environ as osEnviron
from re import findall as reFindall, sub as reSub
from sys import modules as sysModules
from time import monotonic as timeMonotonic
from typing import Any as typingAny, Awaitable as typingAwaitable, Callable as typingCallable, Dict as typingDict, Optional as typingOptional
from uuid import uuid4 as uuidUuid4

from nats.js.api import RetentionPolicy as natsJsRetentionPolicy, StorageType as natsJsStorageType, StreamConfig as natsJsStreamConfig
from nats.js.errors import NotFoundError as natsJsNotFoundError
from microservice_toolbox.messaging.config import NatsConfig as toolboxNatsConfig
from microservice_toolbox.messaging.connector import connect as toolboxNatsConnect
from microservice_toolbox.trace import (
    get_mission_id as toolboxGetMissionID,
    sanitize_mission_id as toolboxSanitizeMissionID,
    set_mission_id as toolboxSetMissionID,
)
from microservice_toolbox.wiretap import record_event as wiretapRecordEvent
from src.interfaces.event_bus import SquadEventBus, normalize_topic
from .deduplicator import EventDeduplicator
from .local_bus import LocalEventBus

# -----------------------------------------------------------------------------------------------

def _resolve_nats_connect() -> typingAny:
    """Resolves NATS connect callable while honoring legacy src.interfaces.interfaces patches."""
    legacy_mod = sysModules.get("src.interfaces.interfaces")
    if legacy_mod is not None and hasattr(legacy_mod, "nats_connect"):
        return getattr(legacy_mod, "nats_connect")
    return toolboxNatsConnect

# -----------------------------------------------------------------------------------------------

class DualSquadEventBus(SquadEventBus):
    """
    Unified ecosystem event bus connecting to NATS broker as the primary transport.
    Adheres strictly to the fail-fast principle: in production mode, if NATS is offline,
    it raises an exception rather than silently degrading to an isolated in-memory bus.
    Local in-memory fallback is only permitted when explicitly enabled for unit tests or offline mocking.
    """

    # -----------------------------------------------------------------------------------------------

    def __init__(self, nats_cfg: typingAny, logger: typingAny, allow_local_fallback: typingOptional[bool] = None):
        self.logger = logger
        self.nc = None
        self.js = None
        self.nats_connected = False
        self._js_stream_ready = False
        self.state_stream_name = "SQUAD_FLEET_STATE"

        if allow_local_fallback is None:
            env_val = osEnviron.get("ALLOW_LOCAL_EVENT_BUS", osEnviron.get("MOCK_EVENT_BUS", "false")).lower()
            self.allow_local_fallback = env_val in ("1", "true", "yes")
        else:
            self.allow_local_fallback = allow_local_fallback

        if isinstance(nats_cfg, str):
            self.cfg = toolboxNatsConfig(
                servers=[nats_cfg],
                client_id="python_agent_squad",
                subject_prefix="bastien-antigravity",
                connect_timeout=0.5,
                reconnect_wait=1.0,
                max_reconnects=1,
            )
        else:
            self.cfg = nats_cfg

        subject_prefix = getattr(self.cfg, "subject_prefix", "") or "bastien-antigravity"
        self.state_stream_subjects = (
            f"{subject_prefix}.squad.state.>",
            f"{subject_prefix}.*.squad.state.>",
        )

    # -----------------------------------------------------------------------------------------------

    async def connect(self) -> None:
        """Attempts a resilient connection to NATS, failing fast if offline and fallback is disabled."""
        try:
            connect_fn = _resolve_nats_connect()
            self.nc = await connect_fn(self.cfg, logger=self.logger)
            self.js = None
            self._js_stream_ready = False
            self.nats_connected = True
            self.logger.info("SquadEventBus: Connected to NATS message broker.")
        except Exception as e:
            self.nats_connected = False
            if self.nc:
                try:
                    await self.nc.close()
                except Exception as close_err:
                    self.logger.debug(f"SquadEventBus: Error closing NATS handle after connect failure: {close_err}")
            if not self.allow_local_fallback:
                err_msg = (
                    f"SquadEventBus: NATS connection failed ({e}) and allow_local_fallback is disabled. "
                    "Failing fast per ecosystem architecture (NATS + PostgreSQL required)."
                )
                self.logger.error(err_msg)
                raise RuntimeError(err_msg)
            self.logger.warning(
                f"SquadEventBus: NATS connection failed ({e}). Falling back to in-memory LocalEventBus (testing/mock mode)."
            )

    # -----------------------------------------------------------------------------------------------

    async def publish(self, topic: str, payload: typingDict[str, typingAny]) -> None:
        """Routes message broadcast depending on NATS connection state."""
        topic = normalize_topic(topic)
        if "event_id" not in payload:
            payload["event_id"] = str(uuidUuid4())
        if "mission_id" not in payload:
            raw_ctx = payload.get("task_context")
            ctx_mid = raw_ctx.get("mission_id") if isinstance(raw_ctx, dict) else None
            active_mid = toolboxSanitizeMissionID(ctx_mid) or toolboxGetMissionID()
            if active_mid:
                payload["mission_id"] = active_mid

        if self.nats_connected:
            targets = []
            is_squad_chat = topic.endswith(".squad.chat") or topic in ("antigravity.squad.chat", "bastien-antigravity.squad.chat")
            if is_squad_chat:
                content = payload.get("content", "").lower()
                sender = payload.get("sender")

                tags = reFindall(r'@([a-zA-Z0-9_-]+(?::[a-zA-Z0-9_-]+)?)', content)
                for tag in tags:
                    tag_clean = tag.lower()
                    if ":" in tag_clean:
                        target_brain, target_role = tag_clean.split(":", 1)
                        if target_brain in ("root", "obsidian-brain", "main"):
                            targets.append(f"bastien-antigravity.squad.chat.agent.{target_role}")
                        else:
                            targets.append(f"bastien-antigravity.{target_brain}.squad.chat.agent.{target_role}")
                    else:
                        targets.append(f"{topic}.agent.{tag_clean}")

                if sender == "user" and "orchestrator" not in [t.split(":")[-1].lower() for t in tags]:
                    targets.append(f"{topic}.agent.orchestrator")

                if not targets:
                    targets.append(f"{topic}.broadcast")
            else:
                targets = [topic]

            try:
                for target_subject in targets:
                    await self.nc.publish(target_subject, jsonDumps(payload).encode("utf-8"))
            except Exception as e:
                self.logger.error(f"SquadEventBus failed to publish to NATS: {e}")
                if self.allow_local_fallback:
                    LocalEventBus.publish(topic, payload)
                else:
                    raise
        else:
            if not self.allow_local_fallback:
                raise RuntimeError(
                    f"SquadEventBus cannot publish to topic '{topic}': NATS is not connected and local fallback is disabled."
                )
            LocalEventBus.publish(topic, payload)

    # -----------------------------------------------------------------------------------------------

    async def subscribe(
        self,
        topic: str,
        callback: typingCallable[[typingDict[str, typingAny]], typingAwaitable[None]],
        role: typingOptional[str] = None,
    ) -> typingAny:
        """Subscribes callback to the correct event provider."""
        topic = normalize_topic(topic)

        if self.allow_local_fallback:
            LocalEventBus.subscribe(topic, callback, role)

        if self.nats_connected:
            sub_key = id(callback)

            async def nats_callback(msg):
                try:
                    payload = jsonLoads(msg.data.decode("utf-8"))
                    event_id = payload.get("event_id")
                    if event_id and EventDeduplicator.is_duplicate(sub_key, event_id):
                        return
                    raw_ctx = payload.get("task_context")
                    ctx_mid = raw_ctx.get("mission_id") if isinstance(raw_ctx, dict) else None
                    inbound_mid = toolboxSanitizeMissionID(payload.get("mission_id") or ctx_mid)
                    if inbound_mid:
                        toolboxSetMissionID(inbound_mid, logger=self.logger)
                    await callback(payload)
                except Exception as e:
                    self.logger.error(f"SquadEventBus subscriber failed to process NATS payload: {e}")

            topics_to_sub = []
            is_squad_chat = topic.endswith(".squad.chat") or topic in ("antigravity.squad.chat", "bastien-antigravity.squad.chat")
            if is_squad_chat and role:
                topics_to_sub.append(f"{topic}.broadcast")
                topics_to_sub.append(f"{topic}.agent.{role}")
            elif is_squad_chat and not role:
                topics_to_sub.append(f"{topic}.>")
            else:
                topics_to_sub.append(topic)

            nats_subs = []
            for t in topics_to_sub:
                try:
                    sub = await self.nc.subscribe(t, cb=nats_callback)
                    nats_subs.append(sub)
                    self.logger.info(f"SquadEventBus subscribed to NATS topic '{t}'")
                except Exception as e:
                    self.logger.error(f"SquadEventBus failed NATS subscription to '{t}': {e}")
            return nats_subs
        elif not self.allow_local_fallback:
            raise RuntimeError(
                f"SquadEventBus cannot subscribe to topic '{topic}': NATS is not connected and local fallback is disabled."
            )
        return []

    # -----------------------------------------------------------------------------------------------

    async def unsubscribe(self, topic: str, callback: typingAny, nats_subs: typingOptional[list] = None) -> None:
        """Unsubscribes callback and optional NATS subscriptions cleanly."""
        if self.allow_local_fallback:
            LocalEventBus.unsubscribe(topic, callback)
        if nats_subs:
            for sub in nats_subs:
                try:
                    await sub.unsubscribe()
                except Exception as unsub_err:
                    self.logger.debug(f"SquadEventBus unsubscribe error ignored: {unsub_err}")

    # -----------------------------------------------------------------------------------------------

    async def ensure_state_stream(self) -> bool:
        """Ensures JetStream stream SQUAD_FLEET_STATE exists for ACL-compliant fleet state mutations."""
        if not self.nats_connected or self.nc is None:
            raise RuntimeError(
                f"SquadEventBus cannot initialize JetStream stream '{self.state_stream_name}': NATS is not connected."
            )
        if self.js is None:
            self.js = self.nc.jetstream()
        try:
            await self.js.stream_info(self.state_stream_name)
        except natsJsNotFoundError:
            stream_cfg = natsJsStreamConfig(
                name=self.state_stream_name,
                description="Durable audit stream for Bastien-Antigravity 08-Squad-Agent fleet state mutations",
                subjects=list(self.state_stream_subjects),
                retention=natsJsRetentionPolicy.LIMITS,
                storage=natsJsStorageType.FILE,
                max_age=259200.0,
                max_msgs=100000,
            )
            await self.js.add_stream(stream_cfg)
            self.logger.info(
                f"SquadEventBus: Provisioned JetStream stream '{self.state_stream_name}' "
                f"on subjects {list(self.state_stream_subjects)}."
            )
        self._js_stream_ready = True
        return True

    # -----------------------------------------------------------------------------------------------

    def _state_mutation_subject(self, *, mutation_type: str, brain_id: str) -> str:
        """Builds an ACL-compliant JetStream subject for primary or satellite brain state mutations."""
        slug = reSub(r"[^a-z0-9_-]+", "_", mutation_type.strip().lower()).strip("_")
        if not slug:
            raise ValueError("mutation_type must contain at least one alphanumeric character")
        prefix = getattr(self.cfg, "subject_prefix", "") or "bastien-antigravity"
        if brain_id in ("obsidian-brain", "root", "main", ""):
            return f"{prefix}.squad.state.{slug}"
        clean_brain = reSub(r"[^a-zA-Z0-9_-]+", "-", brain_id.strip()).strip("-")
        return f"{prefix}.{clean_brain}.squad.state.{slug}"

    # -----------------------------------------------------------------------------------------------

    def _record_jetstream_wiretap(
        self,
        *,
        subject: str,
        summary: str,
        bytes_count: int,
        started: float,
        is_err: bool,
    ) -> None:
        """Records NATS JetStream publish telemetry onto the ecosystem WireTap bus."""
        wiretapRecordEvent(
            source="squad_agent",
            target="nats",
            protocol="NATS JetStream",
            framing="JSON",
            channel=subject,
            category="state_mutation",
            direction="outbound",
            payload_summary=summary,
            bytes_count=bytes_count,
            latency_ms=(timeMonotonic() - started) * 1000.0,
            is_err=is_err,
        )

    # -----------------------------------------------------------------------------------------------

    async def publish_state_mutation(
        self,
        *,
        mutation_type: str,
        payload: typingDict[str, typingAny],
        brain_id: typingOptional[str] = None,
    ) -> typingDict[str, typingAny]:
        """Publishes a durable, ACK-verified fleet state mutation event onto NATS JetStream."""
        resolved_brain = (brain_id or "obsidian-brain").strip() or "obsidian-brain"
        subject = self._state_mutation_subject(mutation_type=mutation_type, brain_id=resolved_brain)
        slug = subject.rsplit(".", 1)[-1]
        event_id = str(payload.get("event_id") or uuidUuid4())
        active_mid = toolboxSanitizeMissionID(payload.get("mission_id")) or toolboxGetMissionID()

        envelope: typingDict[str, typingAny] = {
            "event_id": event_id,
            "mutation_type": slug,
            "brain_id": resolved_brain,
            "timestamp": dtDatetime.now(dtTimezone.utc).isoformat(),
            "data": dict(payload),
        }
        if active_mid:
            envelope["mission_id"] = active_mid

        if not self.nats_connected:
            if not self.allow_local_fallback:
                err_msg = (
                    f"SquadEventBus cannot publish state mutation '{slug}' to '{subject}': "
                    "NATS is not connected and local fallback is disabled."
                )
                self.logger.error(err_msg)
                raise RuntimeError(err_msg)
            LocalEventBus.publish(subject, envelope)
            return {"published": True, "durable": False, "subject": subject, "stream": "LOCAL_FALLBACK", "seq": 0, "event_id": event_id}

        encoded = jsonDumps(envelope).encode("utf-8")
        started = timeMonotonic()
        try:
            if not self._js_stream_ready:
                await self.ensure_state_stream()
            ack = await self.js.publish(subject, encoded, timeout=5.0, headers={"Nats-Msg-Id": event_id})
            ack_stream = getattr(ack, "stream", self.state_stream_name) or self.state_stream_name
            ack_seq = int(getattr(ack, "seq", 0) or 0)
            self._record_jetstream_wiretap(
                subject=subject,
                summary=f"{slug} (stream={ack_stream}, seq={ack_seq})",
                bytes_count=len(encoded),
                started=started,
                is_err=False,
            )
            return {"published": True, "durable": True, "subject": subject, "stream": ack_stream, "seq": ack_seq, "event_id": event_id}
        except Exception as exc:
            self._record_jetstream_wiretap(
                subject=subject,
                summary=f"{slug} error: {exc}",
                bytes_count=len(encoded),
                started=started,
                is_err=True,
            )
            self.logger.error(f"SquadEventBus failed JetStream publish to '{subject}': {exc}")
            if self.allow_local_fallback:
                LocalEventBus.publish(subject, envelope)
                return {"published": True, "durable": False, "subject": subject, "stream": "LOCAL_FALLBACK", "seq": 0, "event_id": event_id}
            raise RuntimeError(f"SquadEventBus failed JetStream publish to '{subject}': {exc}") from exc

    # -----------------------------------------------------------------------------------------------

    async def close(self) -> None:
        """Closes connection cleanly."""
        if self.nats_connected:
            try:
                await self.nc.close()
            except Exception as close_err:
                self.logger.debug(f"SquadEventBus close error ignored: {close_err}")
            self.nats_connected = False
        self.js = None
        self._js_stream_ready = False
