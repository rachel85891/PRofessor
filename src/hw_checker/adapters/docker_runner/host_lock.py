"""A host-wide exclusive lock for the runner: one round at a time on a machine.

A round starts by sweeping every labelled Docker resource and shares one SQL Server and one
package cache, so a second round (or an authoring preview with execution) running at the
same time would delete the first one's containers and race on the cache. The lock is an OS
file lock (`msvcrt.locking` on Windows, `fcntl.flock` elsewhere): the OS releases it when
the process dies, so a crash leaves nothing stale, and the lock file itself may stay behind.
"""

import logging
import sys
import threading
from pathlib import Path
from typing import BinaryIO, Protocol

from hw_checker.domain.errors import ExecutionEnvironmentError, RunnerBusyError

logger = logging.getLogger(__name__)

LOCK_FILE_PATTERN = "runner-{volume}.lock"
"""Name of the lock file; `volume` is the runner's package cache volume, so runners with
other resources (the integration tests') have a lock of their own."""


class RoundLock(Protocol):
    """What the runner needs from a lock: take it (idempotent) and give it back."""

    def acquire(self) -> bool:
        """Take the lock without waiting; True when this call took it, False when already held.

        Raises:
            RunnerBusyError: another holder has it; nothing was changed.
            ExecutionEnvironmentError: the lock file cannot be created or opened.
        """
        ...

    def release(self) -> None:
        """Give the lock back; does nothing when it is not held."""
        ...


def lock_file_path(directory: Path, cache_volume: str) -> Path:
    """The lock file for the runner whose package cache volume is `cache_volume`."""
    return directory / LOCK_FILE_PATTERN.format(volume=cache_volume)


class HostLock:
    """Exclusive, non-blocking lock on one file; reentrant for the same object.

    Thread-safe. Two `HostLock` objects on one file exclude each other, also within one
    process.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._handle: BinaryIO | None = None
        self._guard = threading.Lock()

    @property
    def held(self) -> bool:
        """Whether this object holds the lock now."""
        return self._handle is not None

    def acquire(self) -> bool:
        with self._guard:
            if self._handle is not None:
                return False
            handle = self._open()
            if not _try_lock(handle):
                handle.close()
                raise RunnerBusyError(
                    "Another round or preview on this machine is already using the Docker "
                    f"runner (lock file {self._path.name}). Nothing was changed. Wait until "
                    "it has finished, then run again."
                )
            self._handle = handle
            logger.info("Took the runner lock %s", self._path.name)
            return True

    def release(self) -> None:
        with self._guard:
            handle, self._handle = self._handle, None
            if handle is None:
                return
            try:
                _unlock(handle)
            finally:
                handle.close()
            logger.info("Released the runner lock %s", self._path.name)

    def _open(self) -> BinaryIO:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            return self._path.open("a+b")
        except OSError as error:
            raise ExecutionEnvironmentError(
                f"cannot create the runner lock file {self._path.name}: {error}"
            ) from error


def _try_lock(handle: BinaryIO) -> bool:
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(handle: BinaryIO) -> None:
    """Unlock explicitly; closing the handle would release it too."""
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        logger.debug("Unlocking failed; closing the file releases the lock", exc_info=True)
