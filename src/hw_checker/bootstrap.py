"""Composition root: the only place that creates adapters and wires them into services.

Entry points (the CLI, the LangGraph Studio factory) build the round graph from here.
"""

import atexit
import functools
import hashlib
import importlib
import json
import logging
import os
import pkgutil
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
from langgraph.cache.sqlite import SqliteCache
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Checkpointer
from pydantic import BaseModel, SecretStr

import hw_checker.domain
from hw_checker.adapters.architecture_evidence.local import LocalArchitectureEvidenceReader
from hw_checker.adapters.assignments_yaml import YamlAssignmentSource
from hw_checker.adapters.assignments_yaml.authoring import YamlAuthoringFiles
from hw_checker.adapters.docker_runner.engine import EngineError, SdkDockerEngine
from hw_checker.adapters.docker_runner.host_lock import HostLock, RoundLock, lock_file_path
from hw_checker.adapters.docker_runner.runner import DockerCodeRunner
from hw_checker.adapters.docker_runner.runner_config import (
    ContainerLimits,
    DockerRunnerConfig,
    SqlServerConfig,
)
from hw_checker.adapters.docker_runner.runner_config import (
    FrameworkImages as RunnerImages,
)
from hw_checker.adapters.docker_runner.sql_server import SqlServerProvisioner
from hw_checker.adapters.git_local import LocalGitClient
from hw_checker.adapters.github_api import GitHubCodeHost, GitHubConfig
from hw_checker.adapters.jinja_templates import JinjaTextTemplates
from hw_checker.adapters.llm_copilot_sdk import CopilotClientConfig, CopilotSdkLLMClient
from hw_checker.adapters.llm_openai_compatible import LlmClientConfig, OpenAICompatibleLLMClient
from hw_checker.adapters.llm_routing import RoutingLLMClient
from hw_checker.adapters.local_files import LocalSourceFiles
from hw_checker.adapters.roster_excel import ExcelRosterReader, RosterColumns
from hw_checker.adapters.storage_sqlite import SqlStorage, migrate
from hw_checker.adapters.system_clock import SystemClock
from hw_checker.adapters.system_tls import system_tls_context
from hw_checker.checks.deterministic.builtin import builtin_checks
from hw_checker.checks.deterministic.checker import DeterministicRequirementChecker
from hw_checker.checks.registry import CheckRegistry
from hw_checker.config.errors import ConfigurationError
from hw_checker.config.logging_setup import configure_logging
from hw_checker.config.settings import (
    LLM_ROLES,
    DatabaseSettings,
    FixerSettings,
    GitHubSettings,
    LlmProvider,
    LlmRole,
    LlmSettings,
    RunnerSettings,
    Settings,
    StepLimits,
    load_settings,
)
from hw_checker.domain import JudgeReply, ReviewerReply
from hw_checker.domain.errors import ExecutionEnvironmentError
from hw_checker.graph import (
    AuthoringGraph,
    GraphServices,
    RoundGraph,
    build_authoring_graph,
    build_round_graph,
)
from hw_checker.judge.candidate_validator import RuleBasedCandidateValidator
from hw_checker.judge.diff import build_round_diff
from hw_checker.ports import LLMClient
from hw_checker.ports.llm import OutputT, TokenUsage
from hw_checker.prompts import TEMPLATES_DIR
from hw_checker.reporting.status_workbook import XlsxStatusWriter
from hw_checker.reporting.writer import MarkdownReportWriter
from hw_checker.services.assignments import AssignmentCatalogService
from hw_checker.services.authoring import AuthoringService
from hw_checker.services.authoring_validation import DraftValidator
from hw_checker.services.deterministic_checks import DeterministicCheckService
from hw_checker.services.execution import ExecutionService
from hw_checker.services.fixing import FixerConfig, FixService
from hw_checker.services.judging import JudgeConfig, JudgeService
from hw_checker.services.publishing import PublishService
from hw_checker.services.repo_fetch import RepoFetchService
from hw_checker.services.report_edits import ReportEditService
from hw_checker.services.reports import ReportService
from hw_checker.services.reviewing import ReviewerConfig, ReviewService
from hw_checker.services.roster import RosterService
from hw_checker.services.run_record import RunRecordService
from hw_checker.services.status import StatusService
from hw_checker.services.validation import ValidationService

BYTES_PER_KB = 1024
BYTES_PER_MB = 1024 * 1024
CLONES_FOLDER = "clones"
RUNS_FOLDER = "runs"
CHECKPOINTS_FILE = "checkpoints.sqlite"
FIXER_CACHE_FILE = "fixer_cache.sqlite"
JUDGE_RAILS_CACHE_FILE = "judge_rails_cache.sqlite"
"""`<workspace>/judge_rails_cache.sqlite`: the reviewer's and the judge's replies (private)."""
STATUS_FOLDER = "status"
STATUS_WORKBOOK = "hw-status.xlsx"
"""`<workspace>/status/hw-status.xlsx`: the status workbook (private, never in git)."""
AUTHORING_FOLDER = "authoring"
"""`<workspace>/authoring/<id>/`: the authoring reports and drafts (private)."""
COURSE_PROMPTS = "prompts"
"""A course's own prompt frames, used instead of the package's (ADR 0023)."""

_STUDIO_RESOURCES = ExitStack()
"""What Studio's graph keeps open for the server's life (the round's LLM client)."""
atexit.register(_STUDIO_RESOURCES.close)

TRACING_SWITCHES = ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING")
TRACING_KEYS = ("LANGSMITH_API_KEY", "LANGCHAIN_API_KEY")
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def build_graph_services(settings: Settings, round_llm: LLMClient | None = None) -> GraphServices:
    """Create every adapter from `settings` and the services over them.

    Brings the database to the latest schema first. The fixer and the reviewer share the one
    `round_llm` (from `open_round_llm`, which is None when both are off; its caller closes
    it): the fixer runs only with `fixer.enabled`; the reviewer, the validation and the judge
    (one set, ADR 0025) only with `judge_rails.enabled`.

    Raises:
        StorageError: the database cannot be migrated.
        ExecutionEnvironmentError: Docker cannot be reached.
    """
    migrate(settings.storage.database_url)
    storage = SqlStorage(settings.storage.database_url)
    registry = CheckRegistry(builtin_checks())
    workspace = settings.workspace_dir.resolve()
    columns = settings.roster.columns
    git = settings.git
    report_writer = MarkdownReportWriter(workspace / RUNS_FOLDER)
    clock = SystemClock()
    git_client = build_git_client(settings)
    execution = build_execution(settings)
    checker = DeterministicRequirementChecker(registry)
    checks = DeterministicCheckService(checker, git_client, LocalArchitectureEvidenceReader())
    assignment_source = YamlAssignmentSource(settings.assignments_dir, settings.course_dir)
    course = assignment_source.load_course()
    templates = JinjaTextTemplates(TEMPLATES_DIR, settings.course_dir / COURSE_PROMPTS)
    fixing = (
        FixService(
            round_llm,
            git_client,
            LocalSourceFiles(),
            templates,
            storage.proposals,
            report_writer,
            clock,
            execution,
            checks,
            workspace / RUNS_FOLDER,
            fixer_config(settings),
            course,
        )
        if round_llm is not None and settings.fixer.enabled
        else None
    )
    reviewing: ReviewService | None = None
    validating: ValidationService | None = None
    judging: JudgeService | None = None
    if round_llm is not None and settings.judge_rails.enabled:
        reviewing = ReviewService(
            round_llm, LocalSourceFiles(), templates, reviewer_config(settings), course
        )
        validating = ValidationService(RuleBasedCandidateValidator(LocalSourceFiles()))
        judging = JudgeService(
            round_llm, LocalSourceFiles(), templates, judge_config(settings), course
        )
    return GraphServices(
        roster=RosterService(
            ExcelRosterReader(
                RosterColumns(
                    name=columns.name,
                    partner_name=columns.partner_name,
                    github_url=columns.github_url,
                ),
                settings.roster.sheet_name,
                settings.roster.header_row,
            )
        ),
        assignments=AssignmentCatalogService(assignment_source, registry),
        fetch=RepoFetchService(git_client, workspace / CLONES_FOLDER, checker),
        execution=execution,
        checks=checks,
        run_records=RunRecordService(storage.runs, clock),
        reports=ReportService(report_writer, build_round_diff),
        status=StatusService(
            storage.runs,
            storage.proposals,
            XlsxStatusWriter(status_workbook_path(settings)),
            clock,
            storage.report_edits,
        ),
        publishing=PublishService(
            storage.proposals,
            build_code_host(settings),
            build_publishing_git(settings),
            report_writer,
            clock,
            commit_author_configured=bool(git.commit_author_name and git.commit_author_email),
        ),
        fixing=fixing,
        reviewing=reviewing,
        validating=validating,
        judging=judging,
    )


@dataclass(frozen=True)
class ReportEditTools:
    """What the `report` commands use: the edit service, the report writer service and the
    catalog that gives the requirements their titles."""

    edits: ReportEditService
    reports: ReportService
    assignments: AssignmentCatalogService


@dataclass(frozen=True)
class StatusTools:
    """What the `status` command uses: the roster, the catalog and the status service."""

    roster: RosterService
    assignments: AssignmentCatalogService
    status: StatusService


def new_edit_id() -> str:
    """A new id for a report edit."""
    return uuid4().hex


def build_report_edit_services(settings: Settings) -> ReportEditTools:
    """The tools of the `report` commands over the stored runs and the round's report writer.

    Brings the database to the latest schema first. No LLM and no Docker.

    Raises:
        StorageError: the database cannot be migrated.
    """
    migrate(settings.storage.database_url)
    storage = SqlStorage(settings.storage.database_url)
    return ReportEditTools(
        edits=ReportEditService(storage.runs, storage.report_edits, SystemClock(), new_edit_id),
        reports=ReportService(MarkdownReportWriter(settings.workspace_dir.resolve() / RUNS_FOLDER)),
        assignments=_catalog_service(settings),
    )


def build_status_tools(settings: Settings) -> StatusTools:
    """The tools of the `status` command: they read the stored runs and edits, and the roster.

    Brings the database to the latest schema first. No git, no Docker and no LLM.

    Raises:
        StorageError: the database cannot be migrated.
    """
    migrate(settings.storage.database_url)
    storage = SqlStorage(settings.storage.database_url)
    columns = settings.roster.columns
    reader = ExcelRosterReader(
        RosterColumns(
            name=columns.name,
            partner_name=columns.partner_name,
            github_url=columns.github_url,
        ),
        settings.roster.sheet_name,
        settings.roster.header_row,
    )
    return StatusTools(
        roster=RosterService(reader),
        assignments=_catalog_service(settings),
        status=StatusService(
            storage.runs,
            storage.proposals,
            XlsxStatusWriter(status_workbook_path(settings)),
            SystemClock(),
            storage.report_edits,
        ),
    )


def _catalog_service(settings: Settings) -> AssignmentCatalogService:
    return AssignmentCatalogService(
        YamlAssignmentSource(settings.assignments_dir, settings.course_dir),
        CheckRegistry(builtin_checks()),
    )


def build_git_client(settings: Settings) -> LocalGitClient:
    """The git client of the round's fetches (no push token)."""
    git = settings.git
    return LocalGitClient(
        git.executable,
        git.timeout_seconds,
        git.commit_author_name,
        git.commit_author_email,
        ssl_backend=git.ssl_backend,
        network_retries=git.network_retries,
        retry_backoff_seconds=git.retry_backoff_seconds,
    )


def status_workbook_path(settings: Settings) -> Path:
    """Where the status workbook is written: the setting, else under the workspace."""
    if settings.status.workbook is not None:
        return settings.status.workbook
    return settings.workspace_dir.resolve() / STATUS_FOLDER / STATUS_WORKBOOK


def build_execution(settings: Settings) -> ExecutionService:
    """The execution service over Docker.

    Raises:
        ExecutionEnvironmentError: Docker cannot be reached.
    """
    return ExecutionService(
        build_code_runner(settings.runner, round_lock(settings)),
        settings.workspace_dir.resolve() / RUNS_FOLDER,
        settings.runner.logs_root,
        build_git_client(settings),
        settings.runner.web_project_commits,
    )


def round_lock(settings: Settings) -> HostLock:
    """The process's lock on the runner's resources: one round at a time on this machine.

    The lock file is in the workspace and is named after the package cache volume, so
    runners with other resources never wait for each other. One object per file and process,
    so the round and its cleanup are the same holder.
    """
    return _round_lock_for(settings.workspace_dir.resolve(), settings.runner.nuget_cache_volume)


@functools.cache
def _round_lock_for(directory: Path, cache_volume: str) -> HostLock:
    return HostLock(lock_file_path(directory, cache_volume))


def build_code_runner(runner: RunnerSettings, lock: RoundLock | None = None) -> DockerCodeRunner:
    """The Docker code runner, with the shared SQL Server when databases are on.

    With a `lock`, the runner takes it before its first Docker call (see `round_lock`).

    Raises:
        ExecutionEnvironmentError: Docker cannot be reached.
    """
    config = runner_config(runner)
    engine = _connect_docker(runner)
    database = (
        SqlServerProvisioner(config.database, engine, config.label_prefix)
        if config.database is not None
        else None
    )
    return DockerCodeRunner(config, engine, database=database, round_lock=lock)


def remove_round_leftovers(settings: Settings) -> None:
    """Remove the SQL Server a stopped or crashed round left in Docker, when databases are on.

    Only the shared SQL Server is started once per round, so this is the safety net behind
    the round's own cleanup. It removes the SQL Server's own container and network only, and
    only while it can take the runner lock: when another process's round holds it, nothing
    is touched. It always gives this process's lock back. Nothing else happens with databases
    off. Failures are logged, not raised: the next round's start sweeps again.
    """
    lock = round_lock(settings)
    try:
        if settings.runner.database.enabled:
            lock.acquire()
            build_code_runner(settings.runner).sweep_database_leftovers()
    except ExecutionEnvironmentError as error:
        logging.getLogger(__name__).warning("Could not remove the round's leftovers: %s", error)
    finally:
        lock.release()


def build_authoring_service(settings: Settings, author_llm: LLMClient) -> AuthoringService:
    """The authoring service over the assignments and course folders (design §8.3).

    `author_llm` (from `open_author_llm`) is the `author` role's client; its caller closes
    it. Docker is connected only when the draft is built and run (a dry run on a reference
    solution, or a preview with execution).
    """
    workspace = settings.workspace_dir.resolve()
    files = YamlAuthoringFiles(
        settings.assignments_dir,
        settings.course_dir,
        workspace / AUTHORING_FOLDER,
        workspace / CLONES_FOLDER,
    )
    registry = CheckRegistry(builtin_checks())
    checks = DeterministicCheckService(
        DeterministicRequirementChecker(registry),
        build_git_client(settings),
        LocalArchitectureEvidenceReader(),
    )
    clock = SystemClock()
    validator = DraftValidator(
        files,
        registry,
        checks,
        functools.cache(lambda: build_execution(settings)),
        clock,
        settings.authoring.preview_flag_share,
    )
    return AuthoringService(
        files,
        YamlAssignmentSource(settings.assignments_dir, settings.course_dir),
        JinjaTextTemplates(TEMPLATES_DIR, settings.course_dir / COURSE_PROMPTS),
        registry,
        author_llm,
        validator,
        clock,
    )


def build_authoring_graph_from_settings(
    settings: Settings, author_llm: LLMClient, checkpointer: Checkpointer = None
) -> AuthoringGraph:
    """Build the authoring graph (design §7); `author_llm` is from `open_author_llm`."""
    return build_authoring_graph(
        build_authoring_service(settings, author_llm),
        settings.authoring.max_attempts,
        settings.authoring.reply_attempts,
        checkpointer,
    )


@contextmanager
def open_author_llm(settings: Settings) -> Iterator[LLMClient]:
    """The `author` role's client for one command, opened on its first call (so `new`,
    `approve` and `stop` start nothing) and always closed when the block ends.

    It never needs `llm.student_code_approved`: the author sees no student code (ADR 0023).
    """
    client = LazyLLMClient(settings)
    try:
        yield client
    finally:
        client.close()


LLM_SETTINGS_NOT_SHAPING_REPLIES: dict[str, Any] = {
    "timeout_seconds": True,
    "role_timeouts": True,
    "max_retries": True,
    "retry_backoff_seconds": True,
    "student_code_approved": True,
    "student_code_roles": True,
    "student_code_providers": True,
    "api_key": True,
    "copilot_token": True,
    "copilot": {"start_timeout_seconds": True},
}
"""The `llm` settings that cannot change a reply, left out of the fixer's cache salt. Every
other setting is in it, so a setting added later is covered by default; a secret never is
(`_without_secrets` also drops one added later)."""


def fixer_config(settings: Settings) -> FixerConfig:
    """The fix service's configuration. Its cache salt changes with every setting that
    can shape an LLM reply: all the fixer's settings, and all the `llm` settings except
    `LLM_SETTINGS_NOT_SHAPING_REPLIES` and the secrets.

    An empty `llm.role_providers` is left out, so a setup with no routing keeps the salt
    it had before the setting existed and its cached replies stay valid; a routed role
    changes the replies, so a non-empty map stays in. The reviewer role's entries in the
    per-role maps are left out too (the fixer never calls it), so setting up the reviewer
    does not make the seat pay again for the cached fixer replies.
    """
    fixer: FixerSettings = settings.fixer
    llm = settings.llm
    llm_shaping = _reply_shaping_llm(llm, lambda role: role != NOT_THE_FIXERS_ROLE, PER_ROLE_MAPS)
    shaping = {"fixer": fixer.model_dump(mode="json"), "llm": llm_shaping}
    salt = hashlib.sha256(json.dumps(shaping, sort_keys=True, default=str).encode()).hexdigest()
    return FixerConfig(
        max_attempts=fixer.max_attempts,
        max_edits=fixer.max_edits,
        max_fix_lines=fixer.max_fix_lines,
        max_file_chars=fixer.max_file_chars,
        max_prompt_chars=llm.max_prompt_chars,
        self_review=fixer.self_review,
        source_suffixes=fixer.source_suffixes,
        config_globs=fixer.config_globs,
        data_suffixes=fixer.data_suffixes,
        ignored_globs=fixer.ignored_globs,
        skip_dirs=fixer.skip_dirs,
        reply_attempts=fixer.reply_attempts,
        cache_salt=salt,
    )


PER_ROLE_LLM_SETTINGS = (
    "role_providers",
    "role_max_prompt_chars",
    "role_max_output_tokens",
    "role_output_modes",
)
"""The `llm` settings that map a role to a value of its own."""
PER_ROLE_MAPS: tuple[tuple[str, ...], ...] = tuple((name,) for name in PER_ROLE_LLM_SETTINGS)
"""Where `PER_ROLE_LLM_SETTINGS` sit in a dump of the `llm` settings."""
MODEL_MAPS: tuple[tuple[str, ...], ...] = (("roles",), ("copilot", "roles"))
"""Where the model of each role sits in a dump of the `llm` settings (one map per provider)."""
NOT_THE_FIXERS_ROLE = "reviewer"
"""The role whose entries in `PER_ROLE_LLM_SETTINGS` never shape a fixer reply."""


def reviewer_config(settings: Settings) -> ReviewerConfig:
    """The review service's configuration, from `judge_rails` and the reviewer role's prompt
    limit, with the cache salt of the reviewer's replies."""
    return replace(_reviewer_limits(settings), cache_salt=reviewer_cache_salt(settings))


def _reviewer_limits(settings: Settings) -> ReviewerConfig:
    rails = settings.judge_rails
    return ReviewerConfig(
        max_review_chars=rails.max_review_chars,
        max_file_chars=rails.max_file_chars,
        max_prompt_chars=settings.llm.role_prompt_limit("reviewer"),
        source_suffixes=rails.source_suffixes,
        ignored_globs=rails.ignored_globs,
        skip_dirs=rails.skip_dirs,
        max_findings_per_repo=rails.max_findings_per_repo,
        reply_attempts=rails.reply_attempts,
    )


def judge_config(settings: Settings) -> JudgeConfig:
    """The judge's configuration, from `judge_rails` and the judge role's prompt limit, with
    the cache salt of the judge's replies."""
    return replace(_judge_limits(settings), cache_salt=judge_cache_salt(settings))


def _judge_limits(settings: Settings) -> JudgeConfig:
    rails = settings.judge_rails
    return JudgeConfig(
        max_prompt_chars=settings.llm.role_prompt_limit("judge"),
        context_lines=rails.judge_context_lines,
        max_file_chars=rails.judge_max_file_chars,
        max_context_chars=rails.judge_max_context_chars,
        max_listed_files=rails.judge_max_listed_files,
        source_suffixes=rails.source_suffixes,
        ignored_globs=rails.ignored_globs,
        skip_dirs=rails.skip_dirs,
        reply_attempts=rails.reply_attempts,
    )


def reviewer_cache_salt(settings: Settings) -> str:
    """The salt of the reviewer's cached replies (the rails' cache): changes with the
    reviewer's configuration, the `llm` settings that shape a reply (its own entries in the
    per-role maps only) and the reply model's schema; never with a secret or the judge's
    model."""
    return _role_cache_salt(settings, "reviewer", asdict(_reviewer_limits(settings)), ReviewerReply)


def judge_cache_salt(settings: Settings) -> str:
    """The salt of the judge's cached replies: as `reviewer_cache_salt`, for the judge."""
    return _role_cache_salt(settings, "judge", asdict(_judge_limits(settings)), JudgeReply)


def _role_cache_salt(
    settings: Settings, role: LlmRole, config: dict[str, Any], reply_model: type[BaseModel]
) -> str:
    """The SHA-256 of one role's service config, the `llm` settings that shape its replies
    (this role's entries only) and its reply model's JSON schema."""
    llm = settings.llm
    shaping = {
        "role": role,
        "config": config,
        "llm": _reply_shaping_llm(llm, lambda name: name == role, (*PER_ROLE_MAPS, *MODEL_MAPS)),
        "provider": llm.role_provider(role),
        "model": llm.role_models()[role],
        "reply_schema": reply_model.model_json_schema(),
    }
    return hashlib.sha256(
        json.dumps(shaping, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()


def _reply_shaping_llm(
    llm: LlmSettings, wanted: Callable[[str], bool], role_maps: Sequence[tuple[str, ...]]
) -> object:
    """The `llm` settings that can shape a reply, no secret, with only the entries of the
    roles `wanted` keeps in `role_maps`; an empty `role_providers` is left out."""
    dumped = _without_secrets(llm.model_dump(exclude=LLM_SETTINGS_NOT_SHAPING_REPLIES))
    if isinstance(dumped, dict):
        _keep_roles(dumped, wanted, role_maps)
        if not dumped["role_providers"]:
            del dumped["role_providers"]
    return dumped


def _keep_roles(
    llm_shaping: dict[str, Any], wanted: Callable[[str], bool], role_maps: Sequence[tuple[str, ...]]
) -> None:
    """Keep only the roles `wanted` in each per-role map of the `llm` dump, in place."""
    for path in role_maps:
        holder = llm_shaping
        for step in path[:-1]:
            holder = holder[step]
        holder[path[-1]] = {role: value for role, value in holder[path[-1]].items() if wanted(role)}


def _without_secrets(value: object) -> object:
    """`value` (a settings dump) with every secret removed, at any depth."""
    if isinstance(value, dict):
        return {
            key: _without_secrets(item)
            for key, item in value.items()
            if not isinstance(item, SecretStr)
        }
    return value


def fixer_cache(settings: Settings) -> SqliteCache[object] | None:
    """The fixer's LLM reply cache, `<workspace>/fixer_cache.sqlite`; None when it is off."""
    if not settings.fixer.enabled:
        return None
    path = settings.workspace_dir / FIXER_CACHE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteCache(path=str(path), serde=checkpoint_serializer())


def judge_rails_cache(settings: Settings) -> SqliteCache[object] | None:
    """The reviewer's and the judge's reply cache, `<workspace>/judge_rails_cache.sqlite`;
    None when the rails or `judge_rails.cache_enabled` are off.

    It keeps replies that quote students' code: the file is private, never committed, and can
    be deleted at any time.
    """
    rails = settings.judge_rails
    if not (rails.enabled and rails.cache_enabled):
        return None
    path = settings.workspace_dir / JUDGE_RAILS_CACHE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteCache(path=str(path), serde=checkpoint_serializer())


def build_round_graph_from_settings(
    settings: Settings, checkpointer: Checkpointer = None, round_llm: LLMClient | None = None
) -> RoundGraph:
    """Build the round graph, with one node per assignment in the catalog as it is now.

    `round_llm` (from `open_round_llm`) turns on the fixer and the reviewer, each when its own
    setting is on; its caller closes it.

    Raises:
        InvalidAssignmentError: the assignment data cannot be loaded.
        StorageError: the database cannot be migrated.
        ExecutionEnvironmentError: Docker cannot be reached.
    """
    services = build_graph_services(settings, round_llm)
    return build_round_graph(
        services.assignments.list_assignments(),
        services,
        settings.max_parallel_repos,
        checkpointer,
        fixer_cache(settings),
        judge_rails_cache(settings),
    )


@functools.cache
def studio_authoring_graph() -> AuthoringGraph:
    """The `authoring` graph for LangGraph Studio (`langgraph.json`), next to `round`.

    It has no checkpointer: the dev server supplies its own. The author's LLM client opens
    on its first call and closes when the server process exits.

    Raises:
        ConfigurationError: the settings are invalid, or LangSmith tracing is on.
    """
    require_tracing_off()
    settings = load_settings()
    configure_logging(settings)
    author_llm = _STUDIO_RESOURCES.enter_context(open_author_llm(settings))
    return build_authoring_graph_from_settings(settings, author_llm)


@functools.cache
def studio_graph() -> RoundGraph:
    """The `round` graph for LangGraph Studio (`langgraph.json`), built once per server start.

    It has no checkpointer: the dev server supplies its own. The round's LLM client opens
    on its first call and closes when the server process exits.

    Raises:
        ConfigurationError: the settings are invalid, or LangSmith tracing is on.
    """
    require_tracing_off()
    settings = load_settings()
    configure_logging(settings)
    round_llm = _STUDIO_RESOURCES.enter_context(open_round_llm(settings))
    return build_round_graph_from_settings(settings, round_llm=round_llm)


def require_tracing_off(environ: Mapping[str, str] = os.environ) -> None:
    """Refuse to run while LangSmith tracing could send the round's state off this machine.

    The state holds students' names and findings, so no tracing switch may be on and no
    LangSmith API key may be set.

    Raises:
        ConfigurationError: a tracing switch is on or an API key is set.
    """
    switched_on = [
        name for name in TRACING_SWITCHES if environ.get(name, "").strip().lower() in _TRUE_VALUES
    ]
    keys = [name for name in TRACING_KEYS if environ.get(name, "").strip()]
    if switched_on or keys:
        raise ConfigurationError(
            "LangSmith tracing must stay off: the round's state holds students' names and "
            f"findings. Unset {', '.join(switched_on + keys)} (set LANGSMITH_TRACING=false)."
        )


@contextmanager
def open_checkpointer(settings: Settings) -> Iterator[SqliteSaver]:
    """A SQLite checkpointer in `<workspace>/checkpoints.sqlite`, apart from business data.

    Only the domain's own models and enums may be read back from it.
    """
    path = settings.workspace_dir / CHECKPOINTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, check_same_thread=False)
    try:
        yield SqliteSaver(connection, serde=checkpoint_serializer())
    finally:
        connection.close()


def checkpoint_serializer() -> JsonPlusSerializer:
    """A serializer that reads back only safe built-in types and the domain's models."""
    return JsonPlusSerializer(allowed_msgpack_modules=domain_state_types())


def domain_state_types() -> tuple[type, ...]:
    """Every Pydantic model and enum defined in `hw_checker.domain`."""
    package = hw_checker.domain
    found: list[type] = []
    for module_info in pkgutil.iter_modules(package.__path__, f"{package.__name__}."):
        module = importlib.import_module(module_info.name)
        found.extend(
            value
            for value in vars(module).values()
            if isinstance(value, type)
            and value.__module__ == module.__name__
            and issubclass(value, (BaseModel, Enum))
        )
    return tuple(found)


@contextmanager
def open_round_llm(settings: Settings) -> Iterator[LLMClient | None]:
    """The LLM client the round's fixer and reviewer share, for one round or command: None
    when neither `fixer.enabled` nor `judge_rails.enabled` is on.

    The client opens on its first call, so a command that never reaches them (such as
    `review` or `approve`) starts nothing, and it is always closed when the block ends, on
    error too, so no Copilot process is left behind.

    Raises:
        ConfigurationError: some role uses OpenRouter and `HW_CHECKER_LLM__API_KEY` is not
            set (checked here, before any repo is checked).
    """
    if not (settings.fixer.enabled or settings.judge_rails.enabled):
        yield None
        return
    if "openrouter" in settings.llm.providers_in_use():
        build_openrouter_client(settings)  # fails at once without the key
    client = LazyLLMClient(settings)
    try:
        yield client
    finally:
        client.close()


class LazyLLMClient:
    """An `LLMClient` that opens the configured clients (`open_llm_client`) on its first call.

    Thread-safe: repos are fixed in parallel, and only one client is opened. `close` closes
    it; a closed client opens a new one if it is called again.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._resources = ExitStack()
        self._client: LLMClient | None = None

    def complete(self, role: str, prompt: str, output_type: type[OutputT]) -> OutputT:
        """See `LLMClient.complete`."""
        return self._opened().complete(role, prompt, output_type)

    def complete_with_usage(
        self, role: str, prompt: str, output_type: type[OutputT]
    ) -> tuple[OutputT, TokenUsage]:
        """See `LLMClient.complete_with_usage`."""
        return self._opened().complete_with_usage(role, prompt, output_type)

    def close(self) -> None:
        """Close the client if it was opened."""
        with self._lock:
            self._client = None
            self._resources.close()

    def _opened(self) -> LLMClient:
        with self._lock:
            if self._client is None:
                self._client = self._resources.enter_context(open_llm_client(self._settings))
            return self._client


@contextmanager
def open_llm_client(settings: Settings) -> Iterator[LLMClient]:
    """The LLM client for the roles' providers, closed when the block ends; for Copilot
    that stops the Copilot CLI process (ADR 0022).

    Only the providers some role is sent to are opened (OpenRouter first, so a missing key
    fails before the Copilot process starts). With one provider in use its client is
    returned as it is; with several, a `RoutingLLMClient` over them (ADR 0026). All are
    closed when the block ends, on error too.

    Nothing in a round uses it yet, so a missing key or login only matters to its callers.

    Raises:
        ConfigurationError: some role uses OpenRouter and `HW_CHECKER_LLM__API_KEY` is not
            set.
    """
    llm = settings.llm
    providers = sorted(llm.providers_in_use(), key=lambda provider: provider != "openrouter")
    with ExitStack() as resources:
        clients: dict[str, LLMClient] = {
            provider: resources.enter_context(_open_provider_client(settings, provider))
            for provider in providers
        }
        if len(clients) == 1:
            yield next(iter(clients.values()))
            return
        role_providers = {str(role): llm.role_provider(role) for role in LLM_ROLES}
        yield RoutingLLMClient(clients, role_providers)


@contextmanager
def _open_provider_client(settings: Settings, provider: LlmProvider) -> Iterator[LLMClient]:
    llm = settings.llm
    if provider == "copilot":
        with CopilotSdkLLMClient(copilot_config(llm), llm.copilot_token) as client:
            yield client
        return
    yield build_openrouter_client(settings)


def build_openrouter_client(settings: Settings) -> OpenAICompatibleLLMClient:
    """The LLM client for the configured OpenAI-compatible endpoint and roles (ADR 0020).

    Raises:
        ConfigurationError: `HW_CHECKER_LLM__API_KEY` is not set.
    """
    api_key = settings.llm.api_key
    if api_key is None or not api_key.get_secret_value().strip():
        raise ConfigurationError(
            "The LLM API key is not set. Add HW_CHECKER_LLM__API_KEY=<your key> to .env "
            f"(see .env.example); it is the key for {settings.llm.base_url}."
        )
    return OpenAICompatibleLLMClient(
        llm_config(settings.llm), api_key, http_client=llm_http_client(settings.llm)
    )


def llm_http_client(llm: LlmSettings) -> httpx2.Client:
    """The HTTP client for LLM calls, trusting the system certificate store.

    The SDK's default trusts only certifi's bundle, which rejects a TLS-inspecting
    proxy whose root certificate is installed in the system store.
    """
    longest = max([llm.timeout_seconds, *llm.role_timeouts.values()])
    return httpx2.Client(verify=system_tls_context(), timeout=longest)


def build_code_host(settings: Settings) -> GitHubCodeHost:
    """The GitHub code host for the publishing account; a missing token fails on first use."""
    return GitHubCodeHost(github_config(settings.github), settings.github_token)


def github_config(github: GitHubSettings) -> GitHubConfig:
    """The GitHub code host's configuration from the GitHub settings."""
    return GitHubConfig(
        api_url=github.api_url,
        web_url=github.web_url,
        account=github.account,
        fork_prefix=github.fork_prefix,
        timeout_seconds=github.timeout_seconds,
        fork_wait_seconds=github.fork_wait_seconds,
        fork_poll_seconds=github.fork_poll_seconds,
    )


def build_publishing_git(settings: Settings) -> LocalGitClient:
    """The git client that pushes review branches, with the publishing account's token.

    The round's fetches use a client without the token.
    """
    git = settings.git
    return LocalGitClient(
        git.executable,
        git.timeout_seconds,
        git.commit_author_name,
        git.commit_author_email,
        ssl_backend=git.ssl_backend,
        network_retries=git.network_retries,
        retry_backoff_seconds=git.retry_backoff_seconds,
        push_token=settings.github_token,
    )


def llm_config(llm: LlmSettings) -> LlmClientConfig:
    """The LLM client's configuration from the LLM settings."""
    return LlmClientConfig(
        base_url=llm.base_url,
        models={str(role): model for role, model in llm.roles.items()},
        temperature=llm.temperature,
        max_output_tokens=llm.max_output_tokens,
        timeout_seconds=llm.timeout_seconds,
        max_retries=llm.max_retries,
        retry_backoff_seconds=llm.retry_backoff_seconds,
        max_prompt_chars=llm.max_prompt_chars,
        extra_body=llm.extra_body,
        role_timeouts={str(role): seconds for role, seconds in llm.role_timeouts.items()},
        role_max_prompt_chars={
            str(role): chars for role, chars in llm.role_max_prompt_chars.items()
        },
        role_max_output_tokens={
            str(role): tokens for role, tokens in llm.role_max_output_tokens.items()
        },
        role_output_modes={str(role): mode for role, mode in llm.role_output_modes.items()},
    )


def copilot_config(llm: LlmSettings) -> CopilotClientConfig:
    """The Copilot client's configuration from the LLM settings."""
    return CopilotClientConfig(
        models={str(role): model for role, model in llm.copilot.roles.items()},
        timeout_seconds=llm.timeout_seconds,
        start_timeout_seconds=llm.copilot.start_timeout_seconds,
        max_retries=llm.max_retries,
        retry_backoff_seconds=llm.retry_backoff_seconds,
        max_prompt_chars=llm.max_prompt_chars,
        role_timeouts={str(role): seconds for role, seconds in llm.role_timeouts.items()},
        role_max_prompt_chars={
            str(role): chars for role, chars in llm.role_max_prompt_chars.items()
        },
    )


def runner_config(runner: RunnerSettings) -> DockerRunnerConfig:
    """The Docker runner's configuration from the runner settings."""
    return DockerRunnerConfig(
        framework_images={
            framework: RunnerImages(sdk=images.sdk, runtime=images.runtime)
            for framework, images in runner.framework_images.items()
        },
        course_framework=runner.course_framework,
        probe_image=runner.probe_image,
        restore_limits=_limits(runner.restore_limits),
        build_limits=_limits(runner.build_limits),
        run_limits=_limits(runner.run_limits),
        probe_limits=_limits(runner.probe_limits),
        restore_timeout_seconds=runner.restore_timeout_seconds,
        build_timeout_seconds=runner.build_timeout_seconds,
        readiness_timeout_seconds=runner.readiness_timeout_seconds,
        probe_timeout_seconds=runner.probe_timeout_seconds,
        readiness_poll_seconds=runner.readiness_poll_seconds,
        resolve_grace_seconds=runner.resolve_grace_seconds,
        schema_timeout_seconds=runner.schema_timeout_seconds,
        app_port=runner.app_port,
        app_uid=runner.app_uid,
        app_gid=runner.app_gid,
        nuget_cache_volume=runner.nuget_cache_volume,
        label_prefix=runner.label_prefix,
        max_archive_bytes=runner.max_archive_mb * BYTES_PER_MB,
        max_file_bytes=runner.max_file_mb * BYTES_PER_MB,
        max_response_bytes=runner.max_response_kb * BYTES_PER_KB,
        database=_sql_server_config(runner.database) if runner.database.enabled else None,
    )


def _sql_server_config(database: DatabaseSettings) -> SqlServerConfig:
    return SqlServerConfig(
        image=database.image,
        edition=database.edition,
        accept_eula=database.accept_eula,
        memory_mb=database.memory_mb,
        mssql_memory_limit_mb=database.mssql_memory_limit_mb,
        cpus=database.cpus,
        pids=database.pids,
        startup_timeout_seconds=database.startup_timeout_seconds,
        readiness_poll_seconds=database.readiness_poll_seconds,
        alias=database.alias,
        user=database.login,
        container_user=database.container_user,
        sqlcmd_path=database.sqlcmd_path,
        max_database_name_length=database.max_database_name_length,
        added_capabilities=database.added_capabilities,
    )


def _limits(step: StepLimits) -> ContainerLimits:
    return ContainerLimits(memory_mb=step.memory_mb, cpus=step.cpus, pids=step.pids)


def _connect_docker(runner: RunnerSettings) -> SdkDockerEngine:
    try:
        return SdkDockerEngine.from_environment(timeout_seconds=runner.engine_timeout_seconds)
    except EngineError as error:
        raise ExecutionEnvironmentError(
            f"Cannot connect to Docker ({error}). Start Docker Desktop and try again."
        ) from error
