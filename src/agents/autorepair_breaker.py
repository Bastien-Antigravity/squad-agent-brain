#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Sliding-window restart/repair circuit breaker protecting services from crash-repair loops.

DATA FLOW:
1. Tracks strike timestamps per (brain_id, service_name) tuple.
2. Trips into frozen state when strikes exceed max_strikes within window_sec.
3. Auto-thaws after window_sec elapses or upon explicit operator unfreeze.

KEY PARAMETERS:
- max_strikes: Maximum allowed repair/restart strikes before freezing.
- window_sec: Sliding window duration in monotonic seconds.
"""

from time import monotonic as timeMonotonic
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional, Tuple as typeTuple

# -----------------------------------------------------------------------------------------------


class RestartCircuitBreaker:
    """Enforces the 3-strike sliding window circuit breaker per (brain_id, service_name)."""

    def __init__(self, *, max_strikes: int = 3, window_sec: float = 120.0):
        self.max_strikes = max_strikes
        self.window_sec = window_sec
        self._strikes: typeDict[typeTuple[str, str], typeList[float]] = {}
        self._frozen: typeDict[typeTuple[str, str], float] = {}

    # -----------------------------------------------------------------------------------------------

    def _prune(self, key: typeTuple[str, str], now: float) -> typeList[float]:
        cutoff = now - self.window_sec
        active = [ts for ts in self._strikes.get(key, []) if ts >= cutoff]
        self._strikes[key] = active
        return active

    # -----------------------------------------------------------------------------------------------

    def is_frozen(self, brain_id: str, service_name: str, now: typeOptional[float] = None) -> bool:
        t = now if now is not None else timeMonotonic()
        key = (brain_id, service_name)
        frozen_at = self._frozen.get(key)
        if frozen_at is None:
            return False
        if t - frozen_at > self.window_sec:
            del self._frozen[key]
            self._strikes[key] = []
            return False
        return True

    # -----------------------------------------------------------------------------------------------

    def record_strike(self, brain_id: str, service_name: str, now: typeOptional[float] = None) -> typeTuple[bool, int]:
        """Records a repair/restart strike; returns (is_now_frozen, count_in_window)."""
        t = now if now is not None else timeMonotonic()
        key = (brain_id, service_name)
        if self.is_frozen(brain_id, service_name, t):
            return True, len(self._strikes.get(key, []))
        active = self._prune(key, t)
        active.append(t)
        if len(active) > self.max_strikes:
            self._frozen[key] = t
            return True, len(active)
        return False, len(active)

    # -----------------------------------------------------------------------------------------------

    def status_snapshot(self) -> typeDict[str, typeAny]:
        now = timeMonotonic()
        frozen_services = [
            f"{brain}:{svc}"
            for (brain, svc) in list(self._frozen.keys())
            if self.is_frozen(brain, svc, now)
        ]
        return {
            "max_strikes": self.max_strikes,
            "window_sec": self.window_sec,
            "frozen_services": frozen_services,
        }

    # -----------------------------------------------------------------------------------------------

    def unfreeze(self, brain_id: str, service_name: str) -> bool:
        """Clears frozen circuit breaker state and strike history for a service."""
        key = (brain_id, service_name)
        was_frozen = key in self._frozen
        self._frozen.pop(key, None)
        self._strikes.pop(key, None)
        return was_frozen
