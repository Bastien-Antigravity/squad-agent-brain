#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Messaging adapter package exposing concrete NATS and in-memory squad event bus implementations.

DATA FLOW:
1. Exports EventDeduplicator, LocalEventBus, DualSquadEventBus, and normalize_topic.

KEY PARAMETERS:
- DualSquadEventBus: Primary NATS-backed event bus with fail-fast production mode.
- LocalEventBus: In-memory test/mock fallback event bus.
"""

from src.interfaces.event_bus import normalize_topic
from .deduplicator import EventDeduplicator
from .local_bus import LocalEventBus
from .dual_bus import DualSquadEventBus
