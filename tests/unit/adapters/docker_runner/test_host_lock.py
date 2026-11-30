"""The host-wide runner lock: fail fast while held elsewhere, free after release or a crash."""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from hw_checker.adapters.docker_runner.host_lock import (
    LOCK_FILE_PATTERN,
    HostLock,
    lock_file_path,
)
from hw_checker.domain.errors import ExecutionEnvironmentError, RunnerBusyError


def lock_in(tmp_path: Path, volume: str = "cache") -> HostLock:
    return HostLock(lock_file_path(tmp_path, volume))


def test_the_second_holder_fails_at_once_and_succeeds_after_release(tmp_path: Path) -> None:
    first, second = lock_in(tmp_path), lock_in(tmp_path)
    assert first.acquire() is True

    with pytest.raises(RunnerBusyError):
        second.acquire()
    assert not second.held

    first.release()
    assert second.acquire() is True
    second.release()


def test_a_different_cache_volume_is_an_independent_lock(tmp_path: Path) -> None:
    real, integration = lock_in(tmp_path, "nuget-cache"), lock_in(tmp_path, "nuget-cache-it")
    real.acquire()

    assert integration.acquire() is True

    real.release()
    integration.release()


def test_the_same_object_does_not_deadlock_itself(tmp_path: Path) -> None:
    lock = lock_in(tmp_path)

    assert lock.acquire() is True
    assert lock.acquire() is False
    assert lock.held

    lock.release()
    assert not lock.held
    lock.release()


def test_release_after_an_exception_frees_the_lock(tmp_path: Path) -> None:
    lock, other = lock_in(tmp_path), lock_in(tmp_path)

    with pytest.raises(ValueError, match="boom"):
        try:
            lock.acquire()
            raise ValueError("boom")
        finally:
            lock.release()

    assert other.acquire() is True
    other.release()


def test_the_lock_file_is_named_after_the_cache_volume_in_the_given_folder(
    tmp_path: Path,
) -> None:
    path = lock_file_path(tmp_path, "nuget-cache")

    assert path.parent == tmp_path
    assert path.name == LOCK_FILE_PATTERN.format(volume="nuget-cache")
    assert "nuget-cache" in path.name


def test_a_lock_file_left_by_a_dead_holder_does_not_block(tmp_path: Path) -> None:
    path = lock_file_path(tmp_path, "cache")
    path.write_bytes(b"")

    lock = HostLock(path)

    assert lock.acquire() is True
    lock.release()


def test_the_folder_is_created_when_missing(tmp_path: Path) -> None:
    lock = HostLock(lock_file_path(tmp_path / "new" / "workspace", "cache"))

    assert lock.acquire() is True
    lock.release()


def test_busy_message_says_what_happened_and_names_no_path(tmp_path: Path) -> None:
    holder = lock_in(tmp_path)
    holder.acquire()

    with pytest.raises(RunnerBusyError) as caught:
        lock_in(tmp_path).acquire()

    message = str(caught.value)
    assert "Another round or preview on this machine" in message
    assert "Nothing was changed" in message
    assert str(tmp_path) not in message
    assert isinstance(caught.value, ExecutionEnvironmentError)
    holder.release()


def test_an_unusable_lock_folder_is_an_environment_error(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a folder", encoding="utf-8")

    with pytest.raises(ExecutionEnvironmentError, match="cannot create the runner lock file"):
        HostLock(lock_file_path(blocker, "cache")).acquire()


HOLDER = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    from hw_checker.adapters.docker_runner.host_lock import HostLock
    lock = HostLock(Path(sys.argv[1]))
    lock.acquire()
    print("held", flush=True)
    time.sleep(60)
    """
)


def kill_with_children(process: "subprocess.Popen[str]") -> None:
    """Kill the process and its children: a Windows venv's python.exe is a launcher stub."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False
        )
    else:
        process.kill()
    process.wait()


def test_a_killed_process_leaves_nothing_that_blocks_the_next_run(tmp_path: Path) -> None:
    path = lock_file_path(tmp_path, "cache")
    holder = subprocess.Popen(
        [sys.executable, "-I", "-c", HOLDER, str(path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(RunnerBusyError):
            HostLock(path).acquire()
    finally:
        kill_with_children(holder)

    survivor = HostLock(path)
    assert survivor.acquire() is True
    survivor.release()
