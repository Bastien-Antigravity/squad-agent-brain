#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Hybrid dual-layer memory store composing short-term chronological conversation storage with
long-term semantic RAG retrieval.

DATA FLOW:
1. Delegates turn writes to the short-term MemoryStore.
2. Prepends long-term semantic context turns ahead of recent short-term turns on retrieve().
3. Fans out clear() and delete_by_brain() across both configured layers.

KEY PARAMETERS:
- short_term: Short-term MemoryStore (ShortTermMemory or PostgresMemoryStore).
- long_term: Optional long-term MemoryStore (RAGMemoryStore).
"""

from typing import Any as typingAny, Dict as typingDict, List as typingList, Optional as typingOptional

from microservice_toolbox.logger import ensure_safe_logger as toolboxSafeLogger
from src.interfaces import MemoryStore

# -----------------------------------------------------------------------------------------------

class DualLayerMemoryStore(MemoryStore):
    """Hybrid memory store combining short-term conversation context with long-term semantic RAG."""

    Name = "DualLayerMemoryStore"

    def __init__(
        self,
        *,
        config: typingAny,
        logger: typingAny,
        short_term: MemoryStore,
        long_term: typingOptional[MemoryStore] = None,
        name: typingOptional[str] = None,
    ):
        self.config = config
        self.logger = toolboxSafeLogger(logger)
        self.short_term = short_term
        self.long_term = long_term
        self.Name = name or self.__class__.__name__

    # -----------------------------------------------------------------------------------------------

    def add(self, message: typingDict[str, typingAny], session_id: typingOptional[str] = None) -> None:
        """Persists a conversation turn in the short-term storage layer."""
        self.short_term.add(message, session_id)

    # -----------------------------------------------------------------------------------------------

    def retrieve(self, query: str, session_id: typingOptional[str] = None, limit: int = 10) -> typingList[typingDict[str, typingAny]]:
        """Retrieves and consolidates short-term turns and long-term semantic context turns."""
        turns = self.short_term.retrieve(query, session_id, limit=limit)
        if self.long_term:
            long_term_turns = self.long_term.retrieve(query, session_id, limit=5)
            return long_term_turns + turns
        return turns

    # -----------------------------------------------------------------------------------------------

    def clear(self, session_id: typingOptional[str] = None) -> None:
        """Purges history inside all integrated memory layers."""
        self.short_term.clear(session_id)
        if self.long_term:
            self.long_term.clear(session_id)

    # -----------------------------------------------------------------------------------------------

    def delete_by_brain(self, brain_id: str) -> int:
        """Purges conversation records for a specific brain partition across storage layers."""
        total = 0
        if hasattr(self.short_term, "delete_by_brain"):
            total += self.short_term.delete_by_brain(brain_id)
        if hasattr(self.long_term, "delete_by_brain"):
            total += self.long_term.delete_by_brain(brain_id)
        return total
