#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Backward-compatible shim re-exporting SquadEventBus from src.interfaces.event_bus and concrete
event bus implementations from src.messaging.

DATA FLOW:
1. Imports the abstract SquadEventBus contract and normalize_topic from src.interfaces.event_bus.
2. Re-exports EventDeduplicator, LocalEventBus, DualSquadEventBus, and nats_connect for legacy callers.

KEY PARAMETERS:
- nats_connect: Exposed NATS connector reference honored by DualSquadEventBus and unit tests.
"""

from microservice_toolbox.messaging.connector import connect as toolboxNatsConnect
from src.interfaces.event_bus import SquadEventBus, normalize_topic
from src.messaging import DualSquadEventBus, EventDeduplicator, LocalEventBus

# -----------------------------------------------------------------------------------------------

nats_connect = toolboxNatsConnect
