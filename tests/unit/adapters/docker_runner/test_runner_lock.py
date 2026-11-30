"""The runner takes the host-wide lock before its first Docker call and gives it back."""

import contextlib
from pathlib import Path

import pytest

from hw_checker.adapters.docker_runner.engine import Resource
from hw_checker.adapters.docker_runner.host_lock import HostLock, lock_file_path
from hw_checker.adapters.docker_runner.runner import DockerCodeRunner
from hw_checker.adapters.docker_runner.sql_server import SqlServerProvisioner
from hw_checker.domain.errors import ExecutionEnvironmentError, RunnerBusyError
from tests.unit.adapters.docker_runner.fake_engine import FakeClock, FakeEngine
from tests.unit.adapters.docker_runner.test_engine_and_config import config, sql_server_config

PREFIX = "hw-checker-test"


def runner(engine: FakeEngine, lock: HostLock, databases: bool = False) -> DockerCodeRunner:
    clock = FakeClock()
    provisioner = (
        SqlServerProvisioner(sql_server_config(), engine, PREFIX, clock=clock, sleep=clock.sleep)
        if databases
        else None
    )
    return DockerCodeRunner(
        config(database=sql_server_config() if databases else None),
        engine,
        clock=clock,
        sleep=clock.sleep,
        database=provisioner,
        round_lock=lock,
    )


def lock_for(tmp_path: Path) -> HostLock:
    return HostLock(lock_file_path(tmp_path, config().nuget_cache_volume))


def busy_elsewhere(tmp_path: Path) -> HostLock:
    other = lock_for(tmp_path)
    other.acquire()
    return other


@pytest.mark.parametrize("step", ["sweep_leftovers", "check_environment", "start_round"])
def test_a_busy_runner_stops_every_start_of_round_step_before_any_engine_call(
    tmp_path: Path, step: str
) -> None:
    other = busy_elsewhere(tmp_path)
    engine = FakeEngine()

    with pytest.raises(RunnerBusyError, match="Another round or preview on this machine"):
        getattr(runner(engine, lock_for(tmp_path), databases=True), step)()

    assert engine.calls == []
    other.release()


def test_a_busy_runner_error_is_an_execution_environment_error(tmp_path: Path) -> None:
    other = busy_elsewhere(tmp_path)

    with pytest.raises(ExecutionEnvironmentError):
        runner(FakeEngine(), lock_for(tmp_path)).sweep_leftovers()

    other.release()


def test_the_lock_is_already_held_when_the_sweep_first_asks_docker(tmp_path: Path) -> None:
    lock = lock_for(tmp_path)
    held_at_first_call: list[bool] = []

    class WatchingEngine(FakeEngine):
        def list_labelled(self, label: str) -> tuple[Resource, ...]:
            held_at_first_call.append(lock.held)
            return super().list_labelled(label)

    runner(WatchingEngine(), lock).sweep_leftovers()

    assert held_at_first_call == [True]


def test_the_whole_start_of_round_is_reentrant_for_one_runner(tmp_path: Path) -> None:
    lock = lock_for(tmp_path)
    code_runner = runner(FakeEngine(), lock, databases=True)

    code_runner.sweep_leftovers()
    code_runner.check_environment()
    code_runner.start_round()

    assert lock.held
    code_runner.finish_round()


def test_finish_round_gives_the_lock_back_and_is_safe_twice(tmp_path: Path) -> None:
    lock = lock_for(tmp_path)
    code_runner = runner(FakeEngine(), lock)
    code_runner.sweep_leftovers()

    code_runner.finish_round()
    code_runner.finish_round()

    assert not lock.held
    follower = lock_for(tmp_path)
    assert follower.acquire() is True
    follower.release()


def test_finish_round_gives_the_lock_back_even_when_stopping_the_server_fails(
    tmp_path: Path,
) -> None:
    lock = lock_for(tmp_path)
    engine = FakeEngine()
    code_runner = runner(engine, lock, databases=True)
    code_runner.start_round()
    engine.fail_on["remove_container"] = RuntimeError("boom")

    with contextlib.suppress(RuntimeError):
        code_runner.finish_round()

    assert not lock.held


def test_a_runner_without_a_lock_behaves_as_before() -> None:
    engine = FakeEngine()
    clock = FakeClock()
    code_runner = DockerCodeRunner(config(), engine, clock=clock, sleep=clock.sleep)

    code_runner.sweep_leftovers()
    code_runner.check_environment()
    code_runner.finish_round()


def test_runners_with_different_cache_volumes_do_not_block_each_other(tmp_path: Path) -> None:
    real = HostLock(lock_file_path(tmp_path, "nuget-cache"))
    integration = HostLock(lock_file_path(tmp_path, "nuget-cache-it"))
    engine = FakeEngine()
    runner(engine, real).sweep_leftovers()

    runner(engine, integration).sweep_leftovers()

    assert real.held and integration.held
    real.release()
    integration.release()
