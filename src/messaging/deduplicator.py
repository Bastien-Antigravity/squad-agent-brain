#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Bounded event ID deduplicator preventing duplicate local or NATS message delivery across
squad event subscribers.

DATA FLOW:
1. Tracks seen event IDs globally for local publish deduplication and per subscriber key for NATS.
2. Evicts entries once MAX_SIZE is exceeded to maintain bounded memory usage.

KEY PARAMETERS:
- MAX_SIZE: Maximum number of tracked event IDs per scope.
"""

from typing import Any as typingAny, Optional as typingOptional

# -----------------------------------------------------------------------------------------------

class EventDeduplicator:
    """Tracks recently processed event IDs globally and per subscriber."""

    _seen = {}  # subscriber_key -> set of event_ids
    _global_seen = set()
    MAX_SIZE = 1000

    # -----------------------------------------------------------------------------------------------

    @classmethod
    def is_duplicate(cls, arg1: typingAny, arg2: typingOptional[str] = None) -> bool:
        if arg2 is None:
            event_id = str(arg1)
            if not event_id:
                return False
            if event_id in cls._global_seen:
                return True
            cls._global_seen.add(event_id)
            if len(cls._global_seen) > cls.MAX_SIZE:
                try:
                    cls._global_seen.pop()
                except KeyError:
                    return False
            return False
        else:
            sub_key = arg1
            event_id = str(arg2)
            if not event_id:
                return False
            if sub_key not in cls._seen:
                cls._seen[sub_key] = set()
            sub_set = cls._seen[sub_key]
            if event_id in sub_set:
                return True
            sub_set.add(event_id)
            if len(sub_set) > cls.MAX_SIZE:
                try:
                    sub_set.pop()
                except KeyError:
                    return False
            return False
