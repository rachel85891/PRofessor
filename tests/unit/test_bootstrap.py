import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import BaseModel, SecretStr

from hw_checker import bootstrap
from hw_checker.adapters.docker_runner.host_lock import HostLock, lock_file_path
from hw_checker.adapters.git_local import LocalGitClient
from hw_checker.adapters.github_api import GitHubCodeHost
from hw_checker.adapters.llm_copilot_sdk import CopilotSdkLLMClient
from hw_checker.adapters.llm_openai_compatible import OpenAICompatibleLLMClient
from hw_checker.adapters.llm_routing import RoutingLLMClient
from hw_checker.cli import LlmCheckReply
from hw_checker.config.errors import ConfigurationError
from hw_checker.config.settings import (
    LLM_ROLES,
    REPO_ROOT,
    CopilotSettings,
    DatabaseSettings,
    FixerSettings,
    GitHubSettings,
    JudgeRailsSettings,
    LlmSettings,
    RunnerSettings,
    Settings,
    StatusSettings,
    StorageSettings,
)
from hw_checker.domain import (
    AssignmentResult,
    ExecutionResult,
    FailureKind,
    NotEvaluated,
    NotEvaluatedReason,
    RepoRunResult,
    RepoRunStatus,
    RosterWarning,
    RosterWarningKind,
    RunStatus,
    RunSummary,
    Severity,
    StepStatus,
)
from hw_checker.domain.errors import ExecutionEnvironmentError, LLMError, RunnerBusyError
from hw_checker.judge.diff import build_round_diff
from hw_checker.ports import LLMClient
from hw_checker.ports.llm import TokenUsage
from tests.fakes.llm import FakeLLMClient
from tests.unit.adapters.docker_runner.fake_engine import FakeEngine
from tests.unit.domain import builders

FAKE_KEY = "not-a-real-key"  # pragma: allowlist secret


@pytest.mark.parametrize(
    "environ",
    [
        {},
        {"LANGSMITH_TRACING": "false"},
        {"LANGSMITH_TRACING": "", "LANGSMITH_API_KEY": "  "},
    ],
    ids=["nothing-set", "tracing-false", "blank"],
)
def test_tracing_off_is_accepted(environ: dict[str, str]) -> None:
    bootstrap.require_tracing_off(environ)


@pytest.mark.parametrize(
    ("environ", "named"),
    [
        ({"LANGSMITH_TRACING": "true"}, "LANGSMITH_TRACING"),
        ({"LANGCHAIN_TRACING_V2": "1"}, "LANGCHAIN_TRACING_V2"),
        ({"LANGSMITH_TRACING": "false", "LANGSMITH_API_KEY": FAKE_KEY}, "LANGSMITH_API_KEY"),
        ({"LANGCHAIN_API_KEY": FAKE_KEY}, "LANGCHAIN_API_KEY"),
    ],
    ids=["langsmith-tracing", "langchain-tracing", "langsmith-key", "langchain-key"],
)
def test_tracing_switch_or_key_is_refused(environ: dict[str, str], named: str) -> None:
    with pytest.raises(ConfigurationError, match=f"tracing must stay off.*{named}"):
        bootstrap.require_tracing_off(environ)


def test_studio_graph_refuses_to_build_with_tracing_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    bootstrap.studio_graph.cache_clear()

    with pytest.raises(ConfigurationError):
        bootstrap.studio_graph()


def test_llm_client_needs_the_api_key() -> None:
    with pytest.raises(ConfigurationError, match="HW_CHECKER_LLM__API_KEY"):
        bootstrap.build_openrouter_client(Settings(llm=LlmSettings()))


def test_llm_client_is_built_with_the_api_key() -> None:
    settings = Settings(llm=LlmSettings(api_key=SecretStr(FAKE_KEY)))

    client = bootstrap.build_openrouter_client(settings)

    assert isinstance(client, OpenAICompatibleLLMClient)


def test_llm_calls_trust_the_system_certificate_store(monkeypatch: pytest.MonkeyPatch) -> None:
    context = ssl.create_default_context()
    monkeypatch.setattr(bootstrap, "system_tls_context", lambda: context)
    built: list[dict[str, Any]] = []

    class RecordingClient(httpx2.Client):
        def __init__(self, **kwargs: Any) -> None:
            built.append(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(httpx2, "Client", RecordingClient)
    settings = Settings(llm=LlmSettings(api_key=SecretStr(FAKE_KEY), timeout_seconds=45))

    bootstrap.build_openrouter_client(settings)

    assert len(built) == 1
    assert built[0]["verify"] is context
    assert built[0]["timeout"] == 45


def test_github_config_maps_the_account_and_limits() -> None:
    github = GitHubSettings(account="review-bot", fork_prefix="fork_", fork_wait_seconds=9)

    config = bootstrap.github_config(github)

    assert (config.account, config.fork_prefix, config.fork_wait_seconds) == (
        "review-bot",
        "fork_",
        9,
    )
    assert (config.api_url, config.web_url) == (github.api_url, github.web_url)


def test_publishing_clients_are_built_without_a_token_too() -> None:
    settings = Settings()

    assert isinstance(bootstrap.build_code_host(settings), GitHubCodeHost)
    assert isinstance(bootstrap.build_publishing_git(settings), LocalGitClient)


def test_fixer_config_maps_the_limits_and_salts_the_cache_with_the_models() -> None:
    settings = Settings(fixer=FixerSettings(max_attempts=3, max_fix_lines=4))

    config = bootstrap.fixer_config(settings)

    assert (config.max_attempts, config.max_fix_lines) == (3, 4)
    assert config.max_prompt_chars == settings.llm.max_prompt_chars
    other_models = settings.model_copy(
        update={
            "llm": settings.llm.model_copy(update={"roles": {**settings.llm.roles, "fixer": "x/y"}})
        }
    )
    assert bootstrap.fixer_config(other_models).cache_salt != config.cache_salt
    assert bootstrap.fixer_config(settings).cache_salt == config.cache_salt


def _salt_with(**llm: Any) -> str:
    settings = Settings()
    return bootstrap.fixer_config(
        settings.model_copy(update={"llm": settings.llm.model_copy(update=llm)})
    ).cache_salt


@pytest.mark.parametrize(
    "llm",
    [
        {"provider": "copilot"},
        {
            "copilot": CopilotSettings(
                roles={**CopilotSettings().roles, "fixer": "claude-haiku-5.5"}
            )
        },
        {"role_max_output_tokens": {"fixer": 16_000}},
        {"role_output_modes": {"fixer": "json_prompt"}},
        {"extra_body": {**LlmSettings().extra_body, "reasoning": {"effort": "low"}}},
    ],
)
def test_every_setting_that_shapes_a_reply_changes_the_fixer_cache_salt(
    llm: dict[str, Any],
) -> None:
    assert _salt_with(**llm) != _salt_with()


def test_settings_that_cannot_change_a_reply_leave_the_fixer_cache_salt_alone() -> None:
    assert _salt_with(timeout_seconds=600) == _salt_with()
    assert _salt_with(api_key=SecretStr("sk-test")) == _salt_with()


def test_the_fixer_cache_lives_in_the_workspace_only_when_the_fixer_is_on(tmp_path: Path) -> None:
    off = Settings(workspace_dir=tmp_path)
    on = Settings(
        workspace_dir=tmp_path,
        fixer=FixerSettings(enabled=True),
        llm=LlmSettings(provider="copilot", student_code_approved=True),
    )

    assert bootstrap.fixer_cache(off) is None
    assert bootstrap.fixer_cache(on) is not None
    assert (tmp_path / "fixer_cache.sqlite").is_file()


def test_the_status_workbook_defaults_to_the_workspace_and_can_be_moved(tmp_path: Path) -> None:
    default = bootstrap.status_workbook_path(Settings(workspace_dir=tmp_path))
    moved = bootstrap.status_workbook_path(
        Settings(
            workspace_dir=tmp_path, status=StatusSettings(workbook=tmp_path / "elsewhere.xlsx")
        )
    )

    assert default == tmp_path.resolve() / "status" / "hw-status.xlsx"
    assert moved == tmp_path / "elsewhere.xlsx"


class CountingClient:
    """An LLM client that counts how often it is opened and closed."""

    opened = 0
    closed = 0

    def __enter__(self) -> "CountingClient":
        CountingClient.opened += 1
        return self

    def __exit__(self, *exc: object) -> None:
        CountingClient.closed += 1

    def complete(self, role: str, prompt: str, output_type: type[Any]) -> Any:
        return output_type(answer="pong")

    def complete_with_usage(self, role: str, prompt: str, output_type: type[Any]) -> Any:
        return output_type(answer="pong"), TokenUsage()


@pytest.fixture
def counting(monkeypatch: pytest.MonkeyPatch) -> type[CountingClient]:
    CountingClient.opened = CountingClient.closed = 0

    @contextmanager
    def open_client(settings: Settings) -> Iterator[CountingClient]:
        with CountingClient() as client:
            yield client

    monkeypatch.setattr(bootstrap, "open_llm_client", open_client)
    return CountingClient


class Pong(BaseModel):
    answer: str


FIXER_ON = Settings(
    fixer=FixerSettings(enabled=True),
    llm=LlmSettings(provider="copilot", student_code_approved=True),
)


def test_no_fixer_client_when_the_fixer_is_off(counting: type[CountingClient]) -> None:
    with bootstrap.open_round_llm(Settings()) as client:
        assert client is None

    assert counting.opened == 0


def test_the_fixer_client_opens_on_its_first_call_once_and_always_closes(
    counting: type[CountingClient],
) -> None:
    with bootstrap.open_round_llm(FIXER_ON) as client:
        assert client is not None
        assert counting.opened == 0
        client.complete("fixer", "p", Pong)
        client.complete_with_usage("judge", "p", Pong)

    assert (counting.opened, counting.closed) == (1, 1)


def test_the_fixer_client_closes_when_the_round_fails(counting: type[CountingClient]) -> None:
    with pytest.raises(RuntimeError), bootstrap.open_round_llm(FIXER_ON) as client:
        assert client is not None
        client.complete("fixer", "p", Pong)
        raise RuntimeError("the round failed")

    assert (counting.opened, counting.closed) == (1, 1)


def test_a_fixer_client_that_was_never_called_starts_nothing(
    counting: type[CountingClient],
) -> None:
    with bootstrap.open_round_llm(FIXER_ON):
        pass

    assert (counting.opened, counting.closed) == (0, 0)


def test_the_openrouter_fixer_without_a_key_fails_before_the_round(
    counting: type[CountingClient],
) -> None:
    settings = FIXER_ON.model_copy(
        update={"llm": FIXER_ON.llm.model_copy(update={"provider": "openrouter"})}
    )

    with (
        pytest.raises(ConfigurationError, match="HW_CHECKER_LLM__API_KEY"),
        bootstrap.open_round_llm(settings),
    ):
        pass


def test_llm_config_maps_every_role_and_limit() -> None:
    llm = LlmSettings(max_retries=4, max_prompt_chars=99, max_output_tokens=512)

    config = bootstrap.llm_config(llm)

    assert dict(config.models) == dict(llm.roles)
    assert (config.base_url, config.max_retries, config.max_prompt_chars) == (
        llm.base_url,
        4,
        99,
    )
    assert config.extra_body == llm.extra_body
    assert (config.temperature, config.max_output_tokens) == (None, 512)


def test_openrouter_is_the_default_provider() -> None:
    settings = Settings(llm=LlmSettings(api_key=SecretStr(FAKE_KEY)))

    with bootstrap.open_llm_client(settings) as client:
        assert isinstance(client, OpenAICompatibleLLMClient)


def test_openrouter_without_a_key_fails_before_the_block_runs() -> None:
    with (
        pytest.raises(ConfigurationError, match="HW_CHECKER_LLM__API_KEY"),
        bootstrap.open_llm_client(Settings(llm=LlmSettings())),
    ):
        pytest.fail("the block must not run")


def test_the_copilot_provider_opens_the_copilot_client_and_closes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed: list[CopilotSdkLLMClient] = []
    monkeypatch.setattr(CopilotSdkLLMClient, "close", lambda self: closed.append(self))
    settings = Settings(llm=LlmSettings(provider="copilot"))

    with bootstrap.open_llm_client(settings) as client:
        assert isinstance(client, CopilotSdkLLMClient)
        assert closed == []

    assert closed == [client]


def test_the_copilot_client_is_closed_when_the_block_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed: list[CopilotSdkLLMClient] = []
    monkeypatch.setattr(CopilotSdkLLMClient, "close", lambda self: closed.append(self))
    settings = Settings(llm=LlmSettings(provider="copilot"))

    with pytest.raises(LLMError), bootstrap.open_llm_client(settings):
        raise LLMError("a role failed")

    assert len(closed) == 1


def test_the_copilot_provider_needs_no_api_key() -> None:
    settings = Settings(llm=LlmSettings(provider="copilot"))

    with bootstrap.open_llm_client(settings) as client:
        assert isinstance(client, CopilotSdkLLMClient)


def test_the_author_limit_reaches_the_clients_and_a_long_writer_prompt_is_refused() -> None:
    llm = LlmSettings(
        role_max_prompt_chars={"author": 150000}, role_max_output_tokens={"author": 16000}
    )

    openrouter = bootstrap.llm_config(llm)
    copilot = bootstrap.copilot_config(llm)

    assert openrouter.prompt_limit("author") == copilot.prompt_limit("author") == 150000
    assert openrouter.prompt_limit("writer") == copilot.prompt_limit("writer") == 60000
    assert (openrouter.output_tokens("author"), openrouter.output_tokens("writer")) == (
        16000,
        4096,
    )
    client = OpenAICompatibleLLMClient(openrouter, SecretStr("test-key"))
    with pytest.raises(LLMError, match="60001 characters, more than the limit of 60000"):
        client.complete("writer", "x" * 60001, LlmCheckReply)


def test_the_authors_output_mode_reaches_the_openrouter_client() -> None:
    config = bootstrap.llm_config(LlmSettings(role_output_modes={"author": "json_prompt"}))

    assert (config.output_mode("author"), config.output_mode("judge")) == (
        "json_prompt",
        "json_schema",
    )


def test_copilot_config_maps_the_copilot_roles_and_the_shared_limits() -> None:
    llm = LlmSettings(
        provider="copilot",
        copilot=CopilotSettings(
            roles={"reviewer": "a", "judge": "b", "fixer": "b", "writer": "a", "author": "b"},
            start_timeout_seconds=30,
        ),
        timeout_seconds=90,
        max_retries=1,
        retry_backoff_seconds=3,
        max_prompt_chars=99,
    )

    config = bootstrap.copilot_config(llm)

    assert dict(config.models) == {
        "reviewer": "a",
        "judge": "b",
        "fixer": "b",
        "writer": "a",
        "author": "b",
    }
    assert (config.timeout_seconds, config.start_timeout_seconds) == (90, 30)
    assert (config.max_retries, config.retry_backoff_seconds, config.max_prompt_chars) == (
        1,
        3,
        99,
    )


def test_the_real_client_and_the_fake_satisfy_the_port() -> None:
    copilot = CopilotSdkLLMClient(bootstrap.copilot_config(LlmSettings()))
    clients: list[LLMClient] = [
        bootstrap.build_openrouter_client(Settings(llm=LlmSettings(api_key=SecretStr(FAKE_KEY)))),
        copilot,
        FakeLLMClient(),
    ]
    copilot.close()
    assert all(callable(client.complete) for client in clients)


def test_runner_config_maps_sizes_and_images() -> None:
    settings = RunnerSettings()

    config = bootstrap.runner_config(settings)

    assert set(config.framework_images) == set(settings.framework_images)
    assert config.framework_images["net10.0"].sdk == settings.framework_images["net10.0"].sdk
    assert config.max_archive_bytes == settings.max_archive_mb * 1024 * 1024
    assert config.max_response_bytes == settings.max_response_kb * 1024
    assert config.run_limits.memory_mb == settings.run_limits.memory_mb
    assert config.label_prefix == settings.label_prefix


def test_runner_config_has_no_database_when_they_are_off() -> None:
    config = bootstrap.runner_config(RunnerSettings())

    assert config.database is None
    assert not any("mssql" in image for image in config.images)


def test_runner_config_maps_the_sql_server_when_databases_are_on() -> None:
    settings = RunnerSettings(database=DatabaseSettings(enabled=True))

    config = bootstrap.runner_config(settings)

    assert config.database is not None
    assert config.database.image == settings.database.image
    assert config.database.user == settings.database.login
    assert config.database.mssql_memory_limit_mb < config.database.memory_mb
    assert config.images[-1] == settings.database.image


def test_remove_round_leftovers_does_nothing_with_databases_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refuse(runner: RunnerSettings) -> object:
        raise AssertionError("Docker must not be touched with databases off")

    monkeypatch.setattr(bootstrap, "build_code_runner", refuse)

    bootstrap.remove_round_leftovers(Settings(workspace_dir=tmp_path))


def test_remove_round_leftovers_sweeps_only_the_sql_server_when_databases_are_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    swept: list[str] = []

    class Runner:
        def sweep_leftovers(self) -> int:
            swept.append("full sweep")
            return 0

        def sweep_database_leftovers(self) -> int:
            swept.append("database sweep")
            return 0

    monkeypatch.setattr(bootstrap, "build_code_runner", lambda runner: Runner())
    settings = Settings(
        workspace_dir=tmp_path, runner=RunnerSettings(database=DatabaseSettings(enabled=True))
    )

    bootstrap.remove_round_leftovers(settings)

    assert swept == ["database sweep"]


def test_remove_round_leftovers_logs_when_docker_cannot_be_reached(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    def unreachable(runner: RunnerSettings) -> object:
        raise ExecutionEnvironmentError("no Docker")

    monkeypatch.setattr(bootstrap, "build_code_runner", unreachable)
    settings = Settings(
        workspace_dir=tmp_path, runner=RunnerSettings(database=DatabaseSettings(enabled=True))
    )

    bootstrap.remove_round_leftovers(settings)

    assert "Could not remove the round's leftovers" in caplog.text


def test_build_code_runner_has_no_database_when_they_are_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bootstrap, "_connect_docker", lambda runner: FakeEngine())

    runner = bootstrap.build_code_runner(RunnerSettings())

    runner.start_round()
    assert runner._database is None


def test_build_code_runner_starts_the_sql_server_when_databases_are_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = FakeEngine()
    monkeypatch.setattr(bootstrap, "_connect_docker", lambda runner: engine)
    runner = bootstrap.build_code_runner(RunnerSettings(database=DatabaseSettings(enabled=True)))

    runner.start_round()
    try:
        assert engine.started_kinds() == ["database-server"]
    finally:
        runner.finish_round()


def rich_repo_run() -> RepoRunResult:
    return RepoRunResult(
        repo_run_id="run-1/dana-api",
        repo=builders.repo_target(),
        commit_sha="0f6db0d",
        status=RepoRunStatus.DONE,
        execution=ExecutionResult(
            build_status=StepStatus.FAILED,
            run_status=StepStatus.SKIPPED,
            failure_kind=FailureKind.BUILD_FAILED,
        ),
        assignment_results=(
            AssignmentResult(
                assignment_id="hw03",
                findings=(builders.finding(severity=Severity.CRITICAL),),
                not_evaluated=(
                    NotEvaluated(requirement_id="hw03-r1", reason=NotEvaluatedReason.BUILD_FAILED),
                ),
            ),
        ),
    )


@pytest.mark.parametrize(
    "value",
    [
        rich_repo_run(),
        RunSummary(run_id="run-1", assignment_id="hw01", status=RunStatus.COMPLETED),
        RosterWarning(kind=RosterWarningKind.MISSING_PARTNER, message="Row 3: no partner", row=3),
        [builders.repo_target(), builders.repo_target(repo_id="other")],
    ],
    ids=["repo-run", "summary", "roster-warning", "repo-list"],
)
def test_checkpoint_serializer_reads_back_domain_state(value: object) -> None:
    serializer = bootstrap.checkpoint_serializer()

    assert serializer.loads_typed(serializer.dumps_typed(value)) == value


def test_checkpoint_serializer_does_not_rebuild_other_types() -> None:
    class Outside(BaseModel):
        x: int = 1

    serializer = bootstrap.checkpoint_serializer()

    assert serializer.loads_typed(serializer.dumps_typed(Outside())) == {"x": 1}


def test_round_graph_from_settings_has_a_node_per_assignment_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bootstrap, "_connect_docker", lambda runner: object())
    settings = Settings(
        workspace_dir=tmp_path / "workspace",
        assignments_dir=REPO_ROOT / "assignments",
        storage=StorageSettings(database_url=f"sqlite:///{(tmp_path / 'db.sqlite').as_posix()}"),
        max_parallel_repos=4,
    )

    graph = bootstrap.build_round_graph_from_settings(settings)

    nodes = graph.get_graph(xray=True).nodes
    assert "check_repo:assignment__general:deterministic_checks" in nodes
    assert "check_repo:assignment_hw01:deterministic_checks" in nodes
    assert graph.config is not None and graph.config.get("max_concurrency") == 4
    assert (tmp_path / "db.sqlite").is_file()


def test_open_checkpointer_uses_a_file_in_the_workspace(tmp_path: Path) -> None:
    settings = Settings(workspace_dir=tmp_path / "workspace")

    with bootstrap.open_checkpointer(settings) as checkpointer:
        assert checkpointer.get_tuple({"configurable": {"thread_id": "none"}}) is None

    assert (tmp_path / "workspace" / "checkpoints.sqlite").is_file()


def test_round_lock_is_a_file_in_the_workspace_named_after_the_cache_volume(
    tmp_path: Path,
) -> None:
    settings = Settings(workspace_dir=tmp_path, runner=RunnerSettings(nuget_cache_volume="cache-a"))
    other = Settings(workspace_dir=tmp_path, runner=RunnerSettings(nuget_cache_volume="cache-b"))

    lock, independent = bootstrap.round_lock(settings), bootstrap.round_lock(other)

    assert lock is bootstrap.round_lock(settings)
    assert lock.acquire() is True
    assert independent.acquire() is True
    assert (tmp_path / "runner-cache-a.lock").exists()
    assert (tmp_path / "runner-cache-b.lock").exists()
    lock.release()
    independent.release()


def test_build_execution_gives_the_runner_the_workspace_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(bootstrap, "_connect_docker", lambda runner: FakeEngine())
    settings = Settings(workspace_dir=tmp_path)
    held = HostLock(lock_file_path(tmp_path.resolve(), settings.runner.nuget_cache_volume))
    held.acquire()

    execution = bootstrap.build_execution(settings)

    with pytest.raises(RunnerBusyError):
        execution.prepare()
    held.release()


def test_remove_round_leftovers_touches_nothing_while_another_process_holds_the_lock(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    def refuse(runner: RunnerSettings) -> object:
        raise AssertionError("another round's SQL Server must not be swept")

    monkeypatch.setattr(bootstrap, "build_code_runner", refuse)
    settings = Settings(
        workspace_dir=tmp_path, runner=RunnerSettings(database=DatabaseSettings(enabled=True))
    )
    elsewhere = HostLock(lock_file_path(tmp_path.resolve(), settings.runner.nuget_cache_volume))
    elsewhere.acquire()

    bootstrap.remove_round_leftovers(settings)

    assert "Another round or preview on this machine" in caplog.text
    elsewhere.release()


def test_remove_round_leftovers_gives_this_process_lock_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for enabled in (False, True):
        settings = Settings(
            workspace_dir=tmp_path,
            runner=RunnerSettings(database=DatabaseSettings(enabled=enabled)),
        )
        lock = bootstrap.round_lock(settings)
        monkeypatch.setattr(bootstrap, "build_code_runner", lambda runner: FakeSweeper())
        lock.acquire()

        bootstrap.remove_round_leftovers(settings)

        assert not lock.held


class FakeSweeper:
    def sweep_database_leftovers(self) -> int:
        return 0


def _mixed_llm(**values: Any) -> LlmSettings:
    return LlmSettings(
        provider="copilot",
        role_providers={"reviewer": "openrouter", "judge": "openrouter"},
        **values,
    )


@pytest.fixture
def copilot_closes(monkeypatch: pytest.MonkeyPatch) -> list[CopilotSdkLLMClient]:
    closed: list[CopilotSdkLLMClient] = []
    monkeypatch.setattr(CopilotSdkLLMClient, "close", lambda self: closed.append(self))
    return closed


def test_mixed_routing_opens_both_providers_behind_a_routing_client(
    copilot_closes: list[CopilotSdkLLMClient],
) -> None:
    settings = Settings(llm=_mixed_llm(api_key=SecretStr(FAKE_KEY)))

    with bootstrap.open_llm_client(settings) as client:
        assert isinstance(client, RoutingLLMClient)
        assert copilot_closes == []

    assert len(copilot_closes) == 1


def test_every_provider_is_closed_when_the_block_fails(
    copilot_closes: list[CopilotSdkLLMClient],
) -> None:
    settings = Settings(llm=_mixed_llm(api_key=SecretStr(FAKE_KEY)))

    with pytest.raises(LLMError), bootstrap.open_llm_client(settings):
        raise LLMError("a role failed")

    assert len(copilot_closes) == 1


def test_a_failure_while_opening_a_provider_closes_the_ones_already_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed: list[str] = []

    @contextmanager
    def open_provider(settings: Settings, provider: str) -> Iterator[LLMClient]:
        if provider == "copilot":
            raise LLMError("the Copilot CLI did not start")
        try:
            yield FakeLLMClient()
        finally:
            closed.append(provider)

    monkeypatch.setattr(bootstrap, "_open_provider_client", open_provider)

    with (
        pytest.raises(LLMError, match="did not start"),
        bootstrap.open_llm_client(Settings(llm=_mixed_llm())),
    ):
        pytest.fail("the block must not run")

    assert closed == ["openrouter"]


def test_only_the_providers_in_use_are_opened(
    copilot_closes: list[CopilotSdkLLMClient],
) -> None:
    llm = LlmSettings(
        provider="copilot",
        role_providers={role: "openrouter" for role in LLM_ROLES},
        api_key=SecretStr(FAKE_KEY),
    )

    with bootstrap.open_llm_client(Settings(llm=llm)) as client:
        assert isinstance(client, OpenAICompatibleLLMClient)

    assert copilot_closes == []


def test_a_routed_openrouter_role_without_a_key_fails_before_copilot_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []
    real = bootstrap._open_provider_client

    @contextmanager
    def spy(settings: Settings, provider: str) -> Iterator[LLMClient]:
        opened.append(provider)
        with real(settings, provider) as client:  # type: ignore[arg-type]
            yield client

    monkeypatch.setattr(bootstrap, "_open_provider_client", spy)

    with (
        pytest.raises(ConfigurationError, match="HW_CHECKER_LLM__API_KEY"),
        bootstrap.open_llm_client(Settings(llm=_mixed_llm())),
    ):
        pytest.fail("the block must not run")

    assert opened == ["openrouter"]


def test_the_fixer_needs_the_key_when_a_routed_role_uses_openrouter(
    counting: type[CountingClient],
) -> None:
    settings = Settings(
        fixer=FixerSettings(enabled=True),
        llm=_mixed_llm(
            student_code_approved=True, student_code_providers=("copilot", "openrouter")
        ),
    )

    with (
        pytest.raises(ConfigurationError, match="HW_CHECKER_LLM__API_KEY"),
        bootstrap.open_round_llm(settings),
    ):
        pytest.fail("the block must not run")


def test_the_fixer_needs_no_key_when_no_role_uses_openrouter(
    counting: type[CountingClient],
) -> None:
    with bootstrap.open_round_llm(FIXER_ON) as client:
        assert client is not None


def test_the_lazy_client_starts_nothing_before_its_first_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    @contextmanager
    def open_provider(settings: Settings, provider: str) -> Iterator[LLMClient]:
        opened.append(provider)
        yield FakeLLMClient({"fixer": [Pong(answer="a")], "judge": [Pong(answer="b")]})

    monkeypatch.setattr(bootstrap, "_open_provider_client", open_provider)
    settings = Settings(llm=_mixed_llm())
    lazy = bootstrap.LazyLLMClient(settings)

    assert opened == []
    assert lazy.complete("fixer", "p", Pong).answer == "a"
    assert lazy.complete("judge", "p", Pong).answer == "b"
    assert sorted(opened) == ["copilot", "openrouter"]
    lazy.close()


def test_the_student_code_lists_do_not_change_the_fixer_cache_salt() -> None:
    assert _salt_with(student_code_providers=("copilot", "openrouter")) == _salt_with()
    assert _salt_with(role_providers={"judge": "openrouter"}) != _salt_with()


# The salt of the default settings as computed on origin/main 408a817, before
# `llm.role_providers` existed, so a setup with no routing keeps its fixer cache. A settings
# change that is meant to change the salt must update this value.
DEFAULT_FIXER_CACHE_SALT = (
    "f16b176c559cfdf76701ecae2c7ecf6d606088b2fa9f1fbb23e781581a974396"  # pragma: allowlist secret
)


def test_the_default_fixer_cache_salt_is_the_one_from_before_routing() -> None:
    assert _salt_with() == DEFAULT_FIXER_CACHE_SALT


@pytest.mark.parametrize("role", ["fixer", "judge"])
def test_routing_a_role_elsewhere_changes_the_fixer_cache_salt(role: str) -> None:
    assert _salt_with(role_providers={role: "copilot"}) != DEFAULT_FIXER_CACHE_SALT


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("role_providers", {"reviewer": "openrouter"}),
        ("role_max_prompt_chars", {"reviewer": 80_000}),
        ("role_max_output_tokens", {"reviewer": 9_000}),
        ("role_output_modes", {"reviewer": "json_prompt"}),
    ],
)
def test_a_reviewer_entry_in_a_per_role_map_keeps_the_fixer_cache_salt(
    name: str, value: dict[str, Any]
) -> None:
    assert _salt_with(**{name: value}) == DEFAULT_FIXER_CACHE_SALT


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("role_providers", {"fixer": "copilot"}),
        ("role_max_prompt_chars", {"fixer": 80_000}),
        ("role_max_output_tokens", {"fixer": 9_000}),
        ("role_output_modes", {"fixer": "json_prompt"}),
    ],
)
def test_a_fixer_entry_in_a_per_role_map_changes_the_fixer_cache_salt(
    name: str, value: dict[str, Any]
) -> None:
    assert _salt_with(**{name: value}) != DEFAULT_FIXER_CACHE_SALT


RAILS_ON = Settings(
    judge_rails=JudgeRailsSettings(enabled=True),
    llm=LlmSettings(provider="copilot", student_code_approved=True),
)


def test_no_round_client_when_the_fixer_and_the_judge_rails_are_both_off(
    counting: type[CountingClient],
) -> None:
    with bootstrap.open_round_llm(Settings()) as client:
        assert client is None

    assert counting.opened == 0


def test_the_judge_rails_alone_open_the_round_client(counting: type[CountingClient]) -> None:
    with bootstrap.open_round_llm(RAILS_ON) as client:
        assert client is not None
        client.complete("reviewer", "p", Pong)

    assert (counting.opened, counting.closed) == (1, 1)


def test_the_openrouter_judge_rails_without_a_key_fail_before_the_round(
    counting: type[CountingClient],
) -> None:
    settings = RAILS_ON.model_copy(
        update={"llm": RAILS_ON.llm.model_copy(update={"provider": "openrouter"})}
    )

    with (
        pytest.raises(ConfigurationError, match="HW_CHECKER_LLM__API_KEY"),
        bootstrap.open_round_llm(settings),
    ):
        pytest.fail("the block must not run")


def _services_settings(tmp_path: Path, base: Settings) -> Settings:
    return base.model_copy(
        update={
            "workspace_dir": tmp_path / "workspace",
            "assignments_dir": REPO_ROOT / "assignments",
            "course_dir": REPO_ROOT / "course",
            "storage": StorageSettings(
                database_url=f"sqlite:///{(tmp_path / 'db.sqlite').as_posix()}"
            ),
        }
    )


@pytest.mark.parametrize(
    ("fixer", "rails", "expect_fixing", "expect_reviewing"),
    [(False, False, False, False), (True, False, True, False), (False, True, False, True)],
)
def test_each_service_is_built_only_when_its_own_setting_is_on(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixer: bool,
    rails: bool,
    expect_fixing: bool,
    expect_reviewing: bool,
) -> None:
    monkeypatch.setattr(bootstrap, "_connect_docker", lambda runner: object())
    settings = _services_settings(
        tmp_path,
        Settings(
            fixer=FixerSettings(enabled=fixer),
            judge_rails=JudgeRailsSettings(enabled=rails),
            llm=LlmSettings(provider="copilot", student_code_approved=True),
        ),
    )

    services = bootstrap.build_graph_services(settings, FakeLLMClient())

    assert (services.fixing is not None, services.reviewing is not None) == (
        expect_fixing,
        expect_reviewing,
    )
    # The reviewer, the validation and the judge are one set (ADR 0025).
    assert (services.validating is not None, services.judging is not None) == (
        expect_reviewing,
        expect_reviewing,
    )


def test_the_fixer_and_the_reviewer_share_one_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bootstrap, "_connect_docker", lambda runner: object())
    settings = _services_settings(
        tmp_path,
        Settings(
            fixer=FixerSettings(enabled=True),
            judge_rails=JudgeRailsSettings(enabled=True),
            llm=LlmSettings(provider="copilot", student_code_approved=True),
        ),
    )
    shared = FakeLLMClient()

    services = bootstrap.build_graph_services(settings, shared)

    assert services.fixing is not None and services.reviewing is not None
    assert services.judging is not None
    # No public accessor: the services hold the client they were given.
    assert services.fixing._llm is shared
    assert services.reviewing._llm is shared
    assert services.judging._llm is shared


def test_a_round_graph_with_the_rails_on_has_the_review_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bootstrap, "_connect_docker", lambda runner: object())
    settings = _services_settings(tmp_path, RAILS_ON)

    graph = bootstrap.build_round_graph_from_settings(settings, round_llm=FakeLLMClient())

    assert "check_repo:review_repo" in graph.get_graph(xray=True).nodes


def test_the_report_and_status_services_get_the_judge_diff_and_the_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bootstrap, "_connect_docker", lambda runner: object())

    services = bootstrap.build_graph_services(_services_settings(tmp_path, Settings()))

    # Always built: they write and read nothing without candidates (the rails off).
    assert services.reports._judge_diff is build_round_diff
    assert services.status._edits is not None
    assert services.validating is None and services.judging is None


def test_a_round_graph_with_the_rails_on_has_the_validation_judge_and_merge_nodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bootstrap, "_connect_docker", lambda runner: object())
    settings = _services_settings(tmp_path, RAILS_ON)

    graph = bootstrap.build_round_graph_from_settings(settings, round_llm=FakeLLMClient())

    nodes = graph.get_graph(xray=True).nodes
    for name in ("validate_findings", "judge_findings", "merge_findings"):
        assert f"check_repo:{name}" in nodes
    assert "write_judge_diff" in nodes


def test_the_judge_config_uses_the_judge_roles_prompt_limit() -> None:
    llm = LlmSettings(max_prompt_chars=60_000, role_max_prompt_chars={"judge": 30_000})
    rails = JudgeRailsSettings(judge_context_lines=5, reply_attempts=3)

    config = bootstrap.judge_config(Settings(judge_rails=rails, llm=llm))

    assert (config.max_prompt_chars, config.context_lines, config.reply_attempts) == (
        30_000,
        5,
        3,
    )
    assert (config.max_file_chars, config.max_context_chars, config.max_listed_files) == (
        12_000,
        20_000,
        200,
    )
    assert config.source_suffixes == rails.source_suffixes
    assert config.skip_dirs == rails.skip_dirs


def test_the_reviewer_config_uses_the_reviewer_roles_prompt_limit() -> None:
    llm = LlmSettings(max_prompt_chars=60_000, role_max_prompt_chars={"reviewer": 80_000})
    rails = JudgeRailsSettings(max_review_chars=40_000, reply_attempts=3, max_findings_per_repo=7)

    config = bootstrap.reviewer_config(Settings(judge_rails=rails, llm=llm))

    assert (config.max_prompt_chars, config.max_review_chars) == (80_000, 40_000)
    assert (config.reply_attempts, config.max_findings_per_repo) == (3, 7)
    assert config.source_suffixes == rails.source_suffixes


def _fail_on_use(*args: object, **kwargs: object) -> None:
    raise AssertionError("must not be used")


def test_the_report_edit_tools_are_built_without_docker_or_an_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("_connect_docker", "build_git_client", "open_llm_client", "open_round_llm"):
        monkeypatch.setattr(bootstrap, name, _fail_on_use)
    settings = _services_settings(tmp_path, Settings())

    tools = bootstrap.build_report_edit_services(settings)

    assert (tmp_path / "db.sqlite").exists()  # migrated
    assert {a.id for a in tools.assignments.list_assignments()}
    assert tools.edits._runs.list_runs() == ()
    first, second = bootstrap.new_edit_id(), bootstrap.new_edit_id()
    assert first != second and first.strip() == first


def test_the_status_tools_are_built_without_git_docker_or_an_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("_connect_docker", "build_git_client", "open_llm_client", "open_round_llm"):
        monkeypatch.setattr(bootstrap, name, _fail_on_use)
    settings = _services_settings(tmp_path, Settings())

    tools = bootstrap.build_status_tools(settings)

    assert (tmp_path / "db.sqlite").exists()
    assert tools.status._edits is not None
    assert tools.status._writer._path == bootstrap.status_workbook_path(settings)  # type: ignore[attr-defined]
    assert tools.assignments.list_assignments()
