#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Command Interface defining the abstract contract for all executable CLI commands in Squad Agent.

DATA FLOW:
None (Abstract Base Interface).

KEY PARAMETERS:
None (Abstract Base Interface).
"""

from abc import ABC as abcABC, abstractmethod as abcAbstractmethod

# -----------------------------------------------------------------------------------------------

class Command(abcABC):
    """
    Abstract base class representing an executable CLI command.
    """

    # -------------------------------------------------------------------------------------------

    @abcAbstractmethod
    def execute(self, *args, **kwargs) -> None:
        """
        Executes the command logic with optional arguments.
        """
        pass
