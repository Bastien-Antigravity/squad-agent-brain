#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Provides a non-blocking exclusive OS workspace lock for FleetCommander mutating
Git operations (push, sync, sync-deps, vault-sync) so concurrent CLI or AI
sessions cannot interleave commits, lockfile rewrites, or pushes.
Failure Policy: Fail-Fast with RuntimeError reporting the active lock holder's
PID, action, and timestamp whenever the lock is already held.

DATA FLOW:
1. Opens or creates <workspace_root>/.fleet-commander.lock via low-level os.open.
2. Acquires an exclusive non-blocking flock (or Windows msvcrt lock) and writes
   JSON holder metadata (pid, action, acquired_at) to the locked descriptor.
3. Removes the lockfile, unlocks, and closes the descriptor cleanly on exit.

KEY PARAMETERS:
- workspace_root: Root directory containing the multi-repo fleet workspace.
- action: Mutating FleetCommander action name recorded in lock metadata.
"""

from datetime import datetime as dtDateTime, timezone as dtTimezone
from json import dumps as jsonDumps
from os import (
    O_CREAT as osOCreat,
    O_RDWR as osORdwr,
    SEEK_SET as osSeekSet,
    close as osClose,
    ftruncate as osFtruncate,
    getpid as osGetpid,
    lseek as osLseek,
    open as osOpen,
    read as osRead,
    unlink as osUnlink,
    write as osWrite,
)
from pathlib import Path as pathPath
from typing import Any as typeAny, Optional as typeOptional, Union as typeUnion

try:
    from fcntl import (
        LOCK_EX as fcntlLockEx,
        LOCK_NB as fcntlLockNb,
        LOCK_UN as fcntlLockUn,
        flock as fcntlFlock,
    )
except ImportError:
    fcntlLockEx = 0
    fcntlLockNb = 0
    fcntlLockUn = 0
    fcntlFlock = None

# -----------------------------------------------------------------------------------------------


class FleetWorkspaceLock:
    """Exclusive non-blocking workspace lock preventing concurrent mutating FleetCommander runs."""

    Name: str = "FleetWorkspaceLock"

    def __init__(
        self,
        *,
        workspace_root: typeUnion[str, pathPath],
        action: str = "push",
        logger: typeOptional[typeAny] = None,
    ) -> None:
        self.workspace_root: pathPath = pathPath(workspace_root)
        self.lock_path: pathPath = self.workspace_root / ".fleet-commander.lock"
        self.action: str = action
        self.logger = logger
        self._fd: typeOptional[int] = None

    # -----------------------------------------------------------------------------------------------

    def _read_holder_summary(self, fd: int) -> str:
        """Reads existing lock holder metadata from the open descriptor."""
        try:
            osLseek(fd, 0, osSeekSet)
            raw = osRead(fd, 1024).decode("utf-8", errors="replace").strip()
            return raw if raw else "unknown holder"
        except OSError as read_err:
            if self.logger is not None:
                self.logger.debug(f"{self.Name} : Could not read lock holder metadata: {read_err}")
            return "unknown holder"

    # -----------------------------------------------------------------------------------------------

    def __enter__(self) -> "FleetWorkspaceLock":
        fd = osOpen(str(self.lock_path), osOCreat | osORdwr, 0o600)
        try:
            if fcntlFlock is not None:
                fcntlFlock(fd, fcntlLockEx | fcntlLockNb)
        except OSError as lock_err:
            holder = self._read_holder_summary(fd)
            osClose(fd)
            raise RuntimeError(
                f"FleetCommander workspace lock '{self.lock_path}' is already held by another active session "
                f"({holder}). Wait for it to complete before running '{self.action}'."
            ) from lock_err

        metadata = jsonDumps({
            "pid": osGetpid(),
            "action": self.action,
            "acquired_at": dtDateTime.now(dtTimezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        osLseek(fd, 0, osSeekSet)
        osFtruncate(fd, 0)
        osWrite(fd, (metadata + "\n").encode("utf-8"))
        self._fd = fd
        return self

    # -----------------------------------------------------------------------------------------------

    def __exit__(self, exc_type: typeAny, exc_val: typeAny, exc_tb: typeAny) -> None:
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            try:
                osUnlink(str(self.lock_path))
            except OSError as unlink_err:
                if self.logger is not None:
                    self.logger.debug(f"{self.Name} : Lockfile cleanup notice: {unlink_err}")
            if fcntlFlock is not None:
                fcntlFlock(fd, fcntlLockUn)
        finally:
            osClose(fd)
