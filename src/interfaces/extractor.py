#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Extractor Interface defining the abstract contract for codebase parser and extractor utilities.

DATA FLOW:
None (Abstract Base Interface).

KEY PARAMETERS:
None (Abstract Base Interface).
"""

from abc import ABC as abcABC, abstractmethod as abcAbstractmethod
from typing import Any as typeAny

# -----------------------------------------------------------------------------------------------

class Extractor(abcABC):
    """
    Abstract base class representing a codebase AST or info extractor.
    """

    # -------------------------------------------------------------------------------------------

    @abcAbstractmethod
    def extract(self, *args, **kwargs) -> typeAny:
        """
        Runs the extraction process and returns extracted data.
        """
        pass
