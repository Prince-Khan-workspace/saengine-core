"""Who may write a project: whoever holds the lock on ``project-store.saengine-tmp``.

The operating system keeps the lock and frees it when its holder ends, however it ends. It also
works between computers on a Windows network folder. A folder kept in step by a sync client
(OneDrive) has no such lock: there each computer has its own copy.
"""

from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path
from typing import Any

from saengine.store.errors import StoreError
from saengine.store.files import LOCK_NAME, PATIENCE

if os.name == "nt":
    import msvcrt

    #: A byte far behind the content: Windows keeps others from reading a locked one.
    _AT = 1 << 30

    def _lock(fd: int) -> None:
        os.lseek(fd, _AT, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock(fd: int) -> None:
        os.lseek(fd, _AT, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class ProjectLock:
    """The held lock. ``describe`` writes how the holder is reached; ``release`` gives it up."""

    def __init__(self, path: Path, fd: int) -> None:
        self._path = path
        self._fd: int | None = fd

    @staticmethod
    def take(root: Path, wait: float = 0.0) -> ProjectLock | None:
        """The lock of the project at ``root``, or None when another program holds it."""
        path = root / LOCK_NAME
        start = time.monotonic()
        while True:
            try:
                fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
            except OSError as error:
                # Windows also refuses for the moment the last holder's file is being removed.
                if isinstance(error, PermissionError) and time.monotonic() < start + PATIENCE:
                    time.sleep(0.02)
                    continue
                raise StoreError(f"{root} cannot be written: {error.strerror}.") from error
            try:
                _lock(fd)
            except OSError:
                os.close(fd)
            else:
                lock = ProjectLock(path, fd)
                # The last holder may have removed the file between our opening and locking it.
                try:
                    if os.path.samestat(os.fstat(fd), os.stat(path)):
                        lock.describe({})
                        return lock
                except OSError:
                    pass
                lock._close()
                continue
            if time.monotonic() >= start + wait:
                return None
            time.sleep(0.05)

    def describe(self, extra: dict[str, Any]) -> None:
        assert self._fd is not None
        text = json.dumps({"host": socket.gethostname(), "pid": os.getpid(), **extra})
        os.lseek(self._fd, 0, os.SEEK_SET)
        os.truncate(self._fd, 0)
        os.write(self._fd, text.encode("utf-8"))

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            if os.name != "nt":
                self._path.unlink(missing_ok=True)  # while it is still ours
        except OSError:
            pass
        self._close()
        if os.name == "nt":
            try:
                self._path.unlink(missing_ok=True)  # refused when the next one has it open
            except OSError:
                pass

    def _close(self) -> None:
        if self._fd is not None:
            try:
                _unlock(self._fd)
            except OSError:
                pass
            os.close(self._fd)
            self._fd = None


def holder(root: Path) -> dict[str, Any]:
    """What the lock's holder wrote about itself; empty when there is nothing to read."""
    try:
        found = json.loads((root / LOCK_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}
