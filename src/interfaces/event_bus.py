#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Defines the abstract SquadEventBus interface contract and canonical topic normalization helper
for multi-agent pub/sub communication in 08-Squad-Agent.

DATA FLOW:
1. Declares async connect, publish, subscribe, and close methods for event bus implementations.
2. Normalizes legacy chat topics onto the canonical bastien-antigravity namespace.

KEY PARAMETERS:
- topic: Event bus subject or channel name.
- payload: JSON-serializable event dictionary.
"""

from typing import Any as typingAny, Awaitable as typingAwaitable, Callable as typingCallable, Dict as typingDict, Optional as typingOptional

# -----------------------------------------------------------------------------------------------

def normalize_topic(topic: str) -> str:
    """Normalizes legacy topic names to canonical ecosystem prefix."""
    if topic == "antigravity.squad.chat":
        return "bastien-antigravity.squad.chat"
    return topic

# -----------------------------------------------------------------------------------------------

class SquadEventBus:
    """Abstract interface defining the pub/sub event bus contract for AI squad coordination."""

    # -----------------------------------------------------------------------------------------------

    async def connect(self) -> None:
        """Initializes connection to the underlying message bus."""
        raise NotImplementedError

    # -----------------------------------------------------------------------------------------------

    async def publish(self, topic: str, payload: typingDict[str, typingAny]) -> None:
        """Broadcasts a payload JSON dictionary onto a topic channel."""
        raise NotImplementedError

    # -----------------------------------------------------------------------------------------------

    async def publish_state_mutation(
        self,
        *,
        mutation_type: str,
        payload: typingDict[str, typingAny],
        brain_id: typingOptional[str] = None,
    ) -> typingDict[str, typingAny]:
        """Publishes a durable fleet state mutation event onto NATS JetStream."""
        raise NotImplementedError

    # -----------------------------------------------------------------------------------------------

    async def subscribe(
        self,
        topic: str,
        callback: typingCallable[[typingDict[str, typingAny]], typingAwaitable[None]],
        role: typingOptional[str] = None,
    ) -> None:
        """Registers a non-blocking async callback listener for a topic channel."""
        raise NotImplementedError

    # -----------------------------------------------------------------------------------------------

    async def close(self) -> None:
        """Cleans up resources and disconnects from the transit layer."""
        raise NotImplementedError
