#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
MemoryStore Interface defining the abstract contract for short-term and long-term memory storage layers.

DATA FLOW:
None (Abstract Base Interface).

KEY PARAMETERS:
None (Abstract Base Interface).
"""

from abc import ABC as abcABC, abstractmethod as abcAbstractmethod
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional

# -----------------------------------------------------------------------------------------------

class MemoryStore(abcABC):
    """
    Abstract base class representing a memory storage layer.
    """

    # -------------------------------------------------------------------------------------------

    @abcAbstractmethod
    def add(self, message: typeDict[str, typeAny], session_id: typeOptional[str] = None) -> None:
        """
        AI-CONTEXT: Persists a single conversation turn in the memory store.
        """
        pass

    # -------------------------------------------------------------------------------------------

    @abcAbstractmethod
    def retrieve(self, query: str, session_id: typeOptional[str] = None, limit: int = 10) -> typeList[typeDict[str, typeAny]]:
        """
        AI-CONTEXT: Retrieves conversation history or semantic chunks relevant to the query.
        """
        pass

    # -------------------------------------------------------------------------------------------

    @abcAbstractmethod
    def clear(self, session_id: typeOptional[str] = None) -> None:
        """
        AI-CONTEXT: Purges conversation history associated with the session.
        """
        pass
