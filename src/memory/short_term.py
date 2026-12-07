#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Volatile in-memory conversation buffer with per-session isolation and bounded retention.

DATA FLOW:
1. Accepts message turns tagged by session_id.
2. Stores turns in a thread-safe bounded dict of per-session lists.
3. Returns chronologically ordered slices of recent turns.

KEY PARAMETERS:
- max_size: Maximum number of turns retained per session.
- max_sessions: Maximum number of distinct sessions retained in memory.
"""

from threading import RLock as threadRLock
from typing import Any as typingAny, Dict as typingDict, List as typingList, Optional as typingOptional

from microservice_toolbox.logger import ensure_safe_logger as toolboxSafeLogger
from src.interfaces import MemoryStore

# -----------------------------------------------------------------------------------------------

class ShortTermMemory(MemoryStore):
    """Volatile in-memory conversation buffer fallback with strict per-session isolation."""

    Name = "ShortTermMemory"

    def __init__(
        self,
        *,
        config: typingAny,
        logger: typingAny,
        max_size: int = 50,
        max_sessions: int = 256,
        name: typingOptional[str] = None,
    ):
        self.config = config
        self.logger = toolboxSafeLogger(logger)
        self.max_size = max_size
        self.max_sessions = max_sessions
        self.Name = name or self.__class__.__name__
        self._lock = threadRLock()
        self._buffers: typingDict[str, typingList[typingDict[str, typingAny]]] = {}

    # -----------------------------------------------------------------------------------------------

    @staticmethod
    def _normalize_session_id(session_id: typingOptional[str]) -> str:
        """Normalizes a session identifier to guarantee non-empty isolation keys."""
        if isinstance(session_id, str) and session_id.strip():
            return session_id.strip()
        return "default_session"

    # -----------------------------------------------------------------------------------------------

    @property
    def _buffer(self) -> typingList[typingDict[str, typingAny]]:
        """Backwards-compatible view of the default session buffer."""
        with self._lock:
            return self._buffers.setdefault("default_session", [])

    # -----------------------------------------------------------------------------------------------

    def add(self, message: typingDict[str, typingAny], session_id: typingOptional[str] = None) -> None:
        """Appends a new turn to the isolated session buffer, capping per-session and total capacity."""
        sid = self._normalize_session_id(session_id)
        with self._lock:
            if sid not in self._buffers and len(self._buffers) >= self.max_sessions:
                oldest_sid = next(iter(self._buffers))
                self._buffers.pop(oldest_sid, None)
            session_buf = self._buffers.setdefault(sid, [])
            session_buf.append(dict(message))
            if len(session_buf) > self.max_size:
                del session_buf[:-self.max_size]

    # -----------------------------------------------------------------------------------------------

    def retrieve(self, query: str, session_id: typingOptional[str] = None, limit: int = 10) -> typingList[typingDict[str, typingAny]]:
        """Retrieves active conversation history strictly for the requested session."""
        if limit <= 0:
            return []
        sid = self._normalize_session_id(session_id)
        with self._lock:
            session_buf = self._buffers.get(sid, [])
            return [dict(turn) for turn in session_buf[-limit:]]

    # -----------------------------------------------------------------------------------------------

    def clear(self, session_id: typingOptional[str] = None) -> None:
        """Clears the buffer for the specified session, or all sessions when session_id is None."""
        with self._lock:
            if session_id is None:
                self._buffers.clear()
            else:
                sid = self._normalize_session_id(session_id)
                self._buffers.pop(sid, None)
