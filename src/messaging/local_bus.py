#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
In-memory fallback event bus for offline testing and mock squad coordination.

DATA FLOW:
1. Registers async subscriber callbacks by normalized topic and optional agent role.
2. Routes published chat payloads to targeted @role mentions, cross-brain rooms, or broadcast channels.
3. Deduplicates event IDs via EventDeduplicator and dispatches callbacks onto the asyncio loop.

KEY PARAMETERS:
- topic: Event bus subject or channel name.
- payload: JSON-serializable message dictionary.
- role: Optional agent role suffix for chat routing.
"""

from asyncio import create_task as asyncioCreateTask
from fnmatch import fnmatch as fnmatchMatch
from re import findall as reFindall
from typing import Any as typingAny, Awaitable as typingAwaitable, Callable as typingCallable, Dict as typingDict, Optional as typingOptional

from src.interfaces.event_bus import SquadEventBus, normalize_topic
from .deduplicator import EventDeduplicator

# -----------------------------------------------------------------------------------------------

class LocalEventBus(SquadEventBus):
    """In-memory fallback event bus for NATS-offline/mock testing only."""

    _subscribers = None

    # -----------------------------------------------------------------------------------------------

    @classmethod
    def _get_subscribers(cls):
        if cls._subscribers is None:
            cls._subscribers = {}
        return cls._subscribers

    # -----------------------------------------------------------------------------------------------

    @classmethod
    def subscribe(
        cls,
        topic: str,
        callback: typingCallable[[typingDict[str, typingAny]], typingAwaitable[None]],
        role: typingOptional[str] = None,
    ):
        topic = normalize_topic(topic)
        subs = cls._get_subscribers()
        topics_to_sub = []
        is_squad_chat = topic.endswith(".squad.chat") or topic in ("antigravity.squad.chat", "bastien-antigravity.squad.chat")
        if is_squad_chat and role:
            topics_to_sub.append(f"{topic}.broadcast")
            topics_to_sub.append(f"{topic}.agent.{role}")
        elif is_squad_chat and not role:
            topics_to_sub.append(f"{topic}.*")
        else:
            topics_to_sub.append(topic)

        for t in topics_to_sub:
            if t not in subs:
                subs[t] = []
            subs[t].append(callback)

    # -----------------------------------------------------------------------------------------------

    @classmethod
    def unsubscribe(cls, topic: str, callback: typingAny) -> None:
        topic = normalize_topic(topic)
        subs = cls._get_subscribers()
        for t, cb_list in list(subs.items()):
            if t == topic or t.startswith(f"{topic}."):
                if callback in cb_list:
                    cb_list.remove(callback)

    # -----------------------------------------------------------------------------------------------

    @classmethod
    def publish(cls, topic: str, payload: typingDict[str, typingAny]):
        topic = normalize_topic(topic)
        event_id = payload.get("event_id")
        if event_id and EventDeduplicator.is_duplicate(event_id):
            return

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

            if sender == "user" and not tags:
                targets.append(f"{topic}.agent.orchestrator")

            if not targets:
                targets.append(f"{topic}.broadcast")
        else:
            targets = [topic]

        subs = cls._get_subscribers()
        callbacks_to_trigger = []
        for target in targets:
            callbacks_to_trigger.extend(subs.get(target, []))

        for sub_topic, cbs in subs.items():
            if "*" in sub_topic:
                for target in targets:
                    if fnmatchMatch(target, sub_topic):
                        callbacks_to_trigger.extend(cbs)

        if is_squad_chat:
            callbacks_to_trigger.extend(subs.get(f"{topic}.*", []))
            callbacks_to_trigger.extend(subs.get(topic, []))

        seen_cbs = set()
        unique_cbs = []
        for cb in callbacks_to_trigger:
            if cb not in seen_cbs:
                seen_cbs.add(cb)
                unique_cbs.append(cb)

        for cb in unique_cbs:
            try:
                asyncioCreateTask(cb(payload))
            except RuntimeError:
                continue
