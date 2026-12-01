"""DockerCodeRunner: prepares, builds, runs and probes one student repo in Docker (ADR 0015).

Student code never runs on the host, never has network access during build or run, and
everything created for a repo is removed in `finally`.

The app runs like `dotnet run` on the student's machine: its working directory is the Web
project's folder in a writable copy of the whole repo, on a per-repo volume of its own, so
every project's data files keep their places (`../Repository/users.txt` resolves). The
source and the published output stay read-only.
"""

import dataclasses
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from hw_checker.adapters.docker_runner.archive import (
    REPO_DIR,
    ArchiveTooLargeError,
    build_repo_archive,
    build_work_archive,
    directory_archive,
)
from hw_checker.adapters.docker_runner.body_adapter import adapt_body
from hw_checker.adapters.docker_runner.body_models import ProjectSources
from hw_checker.adapters.docker_runner.classification import RunnerStep, StepOutcome, classify
from hw_checker.adapters.docker_runner.code_facts import extract_code_facts
from hw_checker.adapters.docker_runner.database_errors import unreachable_databases_in_log
from hw_checker.adapters.docker_runner.database_plan import (
    ENVIRONMENT_PREFIX,
    DatabasePlan,
    apply_connection,
    plan_database,
)
from hw_checker.adapters.docker_runner.discovery import (
    DiscoveryFailure,
    ProjectFolder,
    WebProject,
    discover_web_project,
    is_older_framework,
)
from hw_checker.adapters.docker_runner.engine import (
    ContainerSpec,
    DockerEngine,
    EngineError,
    Mount,
    Resource,
)
from hw_checker.adapters.docker_runner.excerpt import excerpt_log
from hw_checker.adapters.docker_runner.host_lock import RoundLock
from hw_checker.adapters.docker_runner.host_paths import PathPlan, plan_path_fixes
from hw_checker.adapters.docker_runner.http_response import HttpResponse, excerpt, parse_response
from hw_checker.adapters.docker_runner.probe_variables import (
    capture_value,
    fill_body,
    fill_path,
    fill_text,
    not_sent,
)
from hw_checker.adapters.docker_runner.response_content import (
    body_rejection,
    missing_values,
    response_shape,
)
from hw_checker.adapters.docker_runner.routes import (
    ControllerChoice,
    ProbeRoute,
    choose_primary_controller,
    extract_route_table,
    resolve_probe_path,
)
from hw_checker.adapters.docker_runner.runner_config import (
    ContainerLimits,
    DockerRunnerConfig,
    FrameworkImages,
)
from hw_checker.adapters.docker_runner.schema_step import (
    NO_MARKER,
    SchemaResult,
    parse_schema_marker,
    startup_environment,
    startup_file,
    without_marker,
)
from hw_checker.adapters.docker_runner.sql_server import (
    NETWORK_KIND,
    SERVER_KIND,
    database_name,
)
from hw_checker.adapters.docker_runner.web_choice import choose_web_project
from hw_checker.adapters.docker_runner.windows_paths import windows_paths_in_log
from hw_checker.config.logging_setup import log_context
from hw_checker.domain import (
    BodyAdaptation,
    DatabaseUse,
    DatabaseUseStatus,
    ExecutionRequest,
    ExecutionResult,
    FailureKind,
    HttpProbe,
    PathRewrite,
    ProbeResult,
    ResponseShape,
    RouteResolution,
    RouteTable,
    SchemaOutcome,
    StepStatus,
    WebProjectChoice,
    WebProjectChoiceReason,
)
from hw_checker.domain.errors import ExecutionEnvironmentError
from hw_checker.domain.execution import MAX_PROBE_ERROR_CHARS
from hw_checker.ports import DatabaseProvisioner

logger = logging.getLogger(__name__)

WORK_MOUNT = "/work"
CACHE_MOUNT = "/nuget"
OUTPUT_DIR = "/work/out"
DATA_MOUNT = "/data"
DATA_REPO_DIR = f"{DATA_MOUNT}/{REPO_DIR}"
"""The writable copy of the whole repo; the app's working directory is its Web folder."""
DOTNET_ENVIRONMENT = {
    "NUGET_PACKAGES": f"{CACHE_MOUNT}/packages",
    "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
    "DOTNET_NOLOGO": "1",
}
TMPFS = {"/tmp": "size=64m"}
APP_ALIAS = "app"
"""The app's DNS name on its per-repo network. Container names can pass the 63-character
DNS label limit (they include the run and repo ids), and then cannot be resolved; each repo
has its own network, so a fixed short alias never collides."""
CACHE_KIND = "cache"
REDACTED = "***"
CURL_RESOLVE_ERROR = 6
CURL_ERRORS = {
    CURL_RESOLVE_ERROR: "could not resolve the app",
    7: "connection refused",
    28: "timed out",
}
_INVALID_NAME_CHARACTERS = re.compile(r"[^a-zA-Z0-9_.-]")

Clock = Callable[[], float]
Sleep = Callable[[float], None]


class DockerCodeRunner:
    """`CodeRunner` that builds and runs student projects in hardened Docker containers.

    One instance is shared by every repo of a round, and `execute` may be called from
    several threads at once. Only the restore step is serialized (see `_restore_lock`).

    With a `database` provisioner (and `config.database`), the round shares one SQL Server
    (`start_round`, `finish_round`) and each repo's run that uses SQL Server gets an empty
    database of its own, dropped with the repo's containers. A repo that uses none gets none.
    Without a provisioner, no database is touched.

    With a `round_lock`, one process at a time uses the runner's Docker resources: the lock
    is taken before the first Docker call of a round (`sweep_leftovers`, `check_environment`,
    `start_round`) and given back by `finish_round`. A process that finds it taken fails
    with `RunnerBusyError` before touching anything.
    """

    def __init__(
        self,
        config: DockerRunnerConfig,
        engine: DockerEngine,
        clock: Clock = time.monotonic,
        sleep: Sleep = time.sleep,
        database: DatabaseProvisioner | None = None,
        round_lock: RoundLock | None = None,
    ) -> None:
        if database is not None and config.database is None:
            raise ValueError("a database provisioner needs the SQL Server settings")
        self._config = config
        self._engine = engine
        self._database = database
        self._round_lock = round_lock
        self._clock = clock
        self._sleep = sleep
        # NuGet's file locks protect the shared package cache between processes on one
        # machine, but not between containers sharing the volume: two restores extracting
        # the same uncached package race on its temporary files. One restore at a time.
        self._restore_lock = threading.Lock()

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        """Prepare, restore, build, run and probe one repo, and always clean up after it.

        Raises:
            ExecutionEnvironmentError: the engine cannot be reached, a pinned image is
                missing, or the package cache volume does not exist, so no step could start.
        """
        with log_context(run_id=request.run_id, repo_id=request.repo_id):
            execution = _Execution(
                self._config,
                self._engine,
                request,
                self._clock,
                self._sleep,
                self._restore_lock,
                self._database,
            )
            return execution.run()

    def check_environment(self) -> None:
        """Check that Docker answers, pull any missing pinned image, and prepare the cache.

        Raises:
            RunnerBusyError: another process holds the runner lock.
            ExecutionEnvironmentError: Docker is not running, an image cannot be pulled, or
                the package cache volume cannot be created.
        """
        self._take_round_lock()
        try:
            self._engine.ping()
        except EngineError as error:
            raise ExecutionEnvironmentError(
                f"Docker Desktop is not running or cannot be reached: {error}"
            ) from error
        for image in self._config.images:
            self._ensure_image(image)
        try:
            self._ensure_cache_volume()
        except EngineError as error:
            raise ExecutionEnvironmentError(
                f"cannot prepare the package cache volume {self._config.nuget_cache_volume}: "
                f"{error}"
            ) from error

    def start_round(self) -> None:
        """Start the round's shared SQL Server when databases are on; else do nothing.

        Raises:
            RunnerBusyError: another process holds the runner lock.
            ExecutionEnvironmentError: the server cannot start (memory, image, timeout).
        """
        self._take_round_lock()
        if self._database is not None:
            self._database.start()

    def finish_round(self) -> None:
        """Remove the round's SQL Server and give the runner lock back; never raises."""
        try:
            if self._database is not None:
                self._database.stop()
        finally:
            if self._round_lock is not None:
                self._round_lock.release()

    def sweep_leftovers(self) -> int:
        """Remove every labelled container, network and volume except the package cache.

        Raises:
            RunnerBusyError: another process holds the runner lock; nothing is removed.
            ExecutionEnvironmentError: Docker cannot be reached.
        """
        self._take_round_lock()
        return self._sweep(lambda kind: kind != CACHE_KIND)

    def sweep_database_leftovers(self) -> int:
        """Remove only the SQL Server's own containers and networks (kinds `database-server`
        and `database-network`), and nothing else: another process's round is left alone.

        Raises:
            ExecutionEnvironmentError: Docker cannot be reached.
        """
        return self._sweep(lambda kind: kind in (SERVER_KIND, NETWORK_KIND))

    def _take_round_lock(self) -> None:
        """Take the runner lock before touching Docker; nothing happens when already held."""
        if self._round_lock is not None:
            self._round_lock.acquire()

    def _sweep(self, wanted: Callable[[str | None], bool]) -> int:
        """Remove the labelled resources whose `kind` label `wanted` accepts."""
        prefix = self._config.label_prefix
        try:
            resources = self._engine.list_labelled(prefix)
        except EngineError as error:
            raise ExecutionEnvironmentError(f"cannot list leftovers in Docker: {error}") from error
        order = {"container": 0, "network": 1, "volume": 2}
        leftovers = sorted(
            (item for item in resources if wanted(item.labels.get(f"{prefix}.kind"))),
            key=lambda item: order[item.kind],
        )
        removed = sum(1 for item in leftovers if self._remove_leftover(item))
        logger.info("Swept %d leftover Docker resources", removed, extra={"removed": removed})
        return removed

    def _ensure_image(self, image: str) -> None:
        try:
            if self._engine.image_exists(image):
                return
            logger.info("Pulling missing image %s", image)
            self._engine.pull(image)
            logger.info("Pulled image %s", image)
        except EngineError as error:
            raise ExecutionEnvironmentError(f"cannot pull {image}: {error}") from error

    def _ensure_cache_volume(self) -> None:
        name = self._config.nuget_cache_volume
        if not self._engine.volume_exists(name):
            prefix = self._config.label_prefix
            self._engine.create_volume(name, {prefix: "1", f"{prefix}.kind": CACHE_KIND})
            logger.info("Created the package cache volume %s", name)
        # The packages folder must belong to the app user, or restore cannot write to it.
        helper = self._engine.create_container(
            ContainerSpec(
                name=f"{self._config.label_prefix}-cache-init-{uuid.uuid4().hex[:8]}",
                image=self._config.helper_image,
                command=("true",),
                labels={
                    self._config.label_prefix: "1",
                    f"{self._config.label_prefix}.kind": "init",
                },
                user=self._config.user,
                memory_mb=self._config.probe_limits.memory_mb,
                cpus=self._config.probe_limits.cpus,
                pids=self._config.probe_limits.pids,
                mounts=(Mount(name, CACHE_MOUNT, read_only=False),),
                network_mode="none",
            )
        )
        try:
            self._engine.put_archive(
                helper,
                CACHE_MOUNT,
                directory_archive("packages", self._config.app_uid, self._config.app_gid),
            )
        finally:
            self._engine.remove_container(helper)

    def _remove_leftover(self, resource: Resource) -> bool:
        removers = {
            "container": self._engine.remove_container,
            "network": self._engine.remove_network,
            "volume": self._engine.remove_volume,
        }
        try:
            removers[resource.kind](resource.name)
        except EngineError as error:
            logger.warning(
                "Could not remove leftover %s %s: %s", resource.kind, resource.name, error
            )
            return False
        return True


@dataclass
class _StepRecord:
    step: RunnerStep
    outcome: StepOutcome
    log: str


@dataclass
class _Execution:
    """One `execute` call: the resources it created and the steps it ran."""

    config: DockerRunnerConfig
    engine: DockerEngine
    request: ExecutionRequest
    clock: Clock
    sleep: Sleep
    restore_lock: threading.Lock
    """Held around the restore step only; shared by every execution of the runner."""
    database: DatabaseProvisioner | None = None
    """The round's database server; None when databases are off."""
    databases: list[tuple[str, str]] = field(default_factory=list)
    """(database, network) of every database this execution created or tried to create."""
    network: str | None = None
    """The repo's internal network, once created (before the archives when the repo uses a
    database, in the run step otherwise)."""
    preflighted: bool = False
    connection: str | None = field(default=None, repr=False)
    """The run's connection string. A secret: never logged, recorded or put in a message."""
    connection_environment: dict[str, str] = field(default_factory=dict, repr=False)
    """`ConnectionStrings__<name>` for each name the app may read its connection by."""
    schema_environment: dict[str, str] = field(default_factory=dict)
    """Set only when the schema step is added to the run's copy: the app then prints a marker."""
    schema: SchemaResult | None = None
    """The schema step's answer; None when the step was not added or the run never started."""
    containers: list[str] = field(default_factory=list)
    networks: list[str] = field(default_factory=list)
    volumes: list[str] = field(default_factory=list)
    suffix: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    routes: RouteTable | None = None
    controllers: ControllerChoice = field(default_factory=lambda: ControllerChoice(None, ()))
    framework_images: FrameworkImages | None = None
    project_sources: ProjectSources | None = None
    variables: dict[str, str] = field(default_factory=dict)
    """Values captured by earlier probes of this execution, for `{name}` in later ones."""

    def run(self) -> ExecutionResult:
        self.request.logs_dir.mkdir(parents=True, exist_ok=True)
        try:
            return self._pipeline()
        finally:
            self._cleanup()

    # ------------------------------------------------------------------ pipeline

    def _pipeline(self) -> ExecutionResult:
        found = self._web_project()
        if isinstance(found, str):
            return self._prepare_failed(found, project_found=False)
        discovery, choice = found
        framework = {
            "web_project": choice,
            "target_framework": discovery.target_framework,
            "framework_outdated": is_older_framework(
                discovery.framework, self.config.course_framework
            ),
        }
        if (problem := discovery.framework_problem(self.config.framework_images)) is not None:
            result = self._prepare_failed(f"not run, flagged for review: {problem}")
            return result.model_copy(update=framework)
        assert discovery.framework is not None  # framework_problem rejects a missing one
        self.framework_images = self.config.framework_images[discovery.framework]
        plan = plan_path_fixes(self.request.working_copy, discovery.folder)
        database = plan_database(self.request.working_copy) if self.database is not None else None
        self.routes = extract_route_table(self.request.working_copy, discovery.folder)
        code_facts = extract_code_facts(self.request.working_copy, discovery.folder)
        self.controllers = choose_primary_controller(self.request.probes, self.routes)
        self.project_sources = ProjectSources.read(
            self.request.working_copy,
            ProjectFolder(discovery.folder, discovery.nullable),
            discovery.other_projects,
        )
        result = self._prepare_build_run(discovery, plan, choice, database)
        # Every result after this point records the detected paths, the database use, the
        # route table and the controller choice.
        return result.model_copy(
            update={
                "path_rewrites": plan.rewrites,
                "database_use": _database_use(database, self.schema),
                "routes": self.routes,
                "code_facts": code_facts,
                "primary_controller": self.controllers.primary,
                "serving_controllers": self.controllers.serving,
                **framework,
            }
        )

    def _web_project(self) -> tuple[WebProject, WebProjectChoice] | str:
        """The Web project to run and why, or why there is none (stage 22 rule)."""
        discovery = discover_web_project(self.request.working_copy)
        if isinstance(discovery, WebProject):
            single = WebProjectChoiceReason.SINGLE
            return discovery, WebProjectChoice(
                path=discovery.path, reason=single, candidates=(discovery.path,)
            )
        if not discovery.candidates:
            return discovery.message
        candidates = tuple(candidate.path for candidate in discovery.candidates)
        chosen = choose_web_project(
            self.request.working_copy, discovery.candidates, self.request.recent_changes
        )
        if isinstance(chosen, str):
            return _with_unreadable(chosen, discovery)
        logger.info(
            "Chose the Web project %s of %d (%s)",
            chosen.project.path,
            len(candidates),
            chosen.reason.value,
            extra={"web_project": chosen.project.path, "web_project_reason": chosen.reason.value},
        )
        return chosen.project, WebProjectChoice(
            path=chosen.project.path, reason=chosen.reason, candidates=candidates
        )

    def _prepare_build_run(
        self,
        discovery: WebProject,
        plan: PathPlan,
        choice: WebProjectChoice,
        database: DatabasePlan | None,
    ) -> ExecutionResult:
        limits = (self.config.max_archive_bytes, self.config.max_file_bytes)
        uid, gid = self.config.app_uid, self.config.app_gid
        try:
            self._provide_database(database)
        except EngineError as error:
            return self._prepare_failed(f"cannot create the repo's network: {error}", engine=True)
        overrides = plan.overrides
        if self.connection is not None and database is not None:
            overrides = apply_connection(
                database, self.request.working_copy, overrides, self.connection
            )
        added = self._plan_schema_step(database, discovery)
        try:
            archive = build_work_archive(
                self.request.working_copy, uid, gid, *limits, overrides=overrides, added=added
            )
            data_archive = build_repo_archive(
                self.request.working_copy,
                uid,
                gid,
                *limits,
                overrides=overrides,
                created=plan.created,
            )
        except ArchiveTooLargeError as error:
            return self._prepare_failed(f"not run, flagged for review: {error}")
        if archive.skipped:
            logger.warning(
                "Skipped unsafe paths in the working copy: %s", ", ".join(archive.skipped)
            )
        self._preflight()
        work_volume = self._name("work")
        data_volume = self._name("data")
        try:
            self._create_volume(work_volume, "work", WORK_MOUNT, archive.data)
            self._create_volume(data_volume, "data", DATA_MOUNT, data_archive.data)
        except EngineError as error:
            return self._prepare_failed(f"cannot copy the code into Docker: {error}", engine=True)
        self._write_log(
            RunnerStep.PREPARE,
            f"Web project: {discovery.path} ({discovery.framework})\n"
            + _describe_choice(choice)
            + _describe_paths(plan.rewrites)
            + _describe_database(_database_use(database, None))
            + _describe_routes(self.routes)
            + _describe_controllers(self.routes, self.controllers),
        )
        if plan.rewrites:
            rewritten = sum(1 for rewrite in plan.rewrites if rewrite.rewritten is not None)
            logger.info(
                "Adapted %d of %d detected paths in the temporary copy",
                rewritten,
                len(plan.rewrites),
                extra={"paths_detected": len(plan.rewrites), "paths_rewritten": rewritten},
            )
        if plan.created:
            logger.info(
                "Created %d empty data files the repo lacks, in the run's copy only",
                len(plan.created),
                extra={"data_files_created": len(plan.created)},
            )

        project = f"{WORK_MOUNT}/src/{discovery.path}"
        waiting_since = self.clock()
        with self.restore_lock:
            logger.debug(
                "Restore waited %.1f s for the package cache", self.clock() - waiting_since
            )
            restore = self._run_step(
                RunnerStep.RESTORE,
                self._step_spec(
                    "restore",
                    self._images().sdk,
                    ("dotnet", "restore", project),
                    work_volume,
                    cache_read_only=False,
                    network_mode="bridge",
                    limits=self.config.restore_limits,
                ),
                self.config.restore_timeout_seconds,
            )
        if (kind := classify(restore.outcome)) is not None:
            return self._build_failed(kind, restore.log)
        build = self._run_step(
            RunnerStep.BUILD,
            self._step_spec(
                "build",
                self._images().sdk,
                ("dotnet", "publish", project, "--no-restore", "-c", "Release", "-o", OUTPUT_DIR),
                work_volume,
                cache_read_only=True,
                network_mode="none",
                limits=self.config.build_limits,
            ),
            self.config.build_timeout_seconds,
        )
        if (kind := classify(build.outcome)) is not None:
            return self._build_failed(kind, build.log)
        return self._run_and_probe(work_volume, data_volume, discovery)

    def _plan_schema_step(
        self, plan: DatabasePlan | None, discovery: WebProject
    ) -> dict[str, bytes]:
        """The file that creates the tables, to add to the run's copy; nothing when the repo
        uses no SQL Server or no `DbContext`, databases are off, or the path is taken.

        Also sets the environment that makes the app run it.
        """
        if self.connection is None or plan is None or not plan.has_context:
            return {}
        added = startup_file(discovery.folder)
        if any((self.request.working_copy / relative).exists() for relative in added):
            return {}
        self.schema_environment = startup_environment(discovery.assembly_name)
        return added

    def _preflight(self) -> None:
        if self.preflighted:
            return
        self.preflighted = True
        try:
            self.engine.ping()
            missing = [image for image in self.config.images if not self.engine.image_exists(image)]
            cache_exists = self.engine.volume_exists(self.config.nuget_cache_volume)
        except EngineError as error:
            raise ExecutionEnvironmentError(f"Docker is not reachable: {error}") from error
        if missing:
            raise ExecutionEnvironmentError(
                f"Docker images are missing: {', '.join(missing)}; run the environment check"
            )
        if not cache_exists:
            raise ExecutionEnvironmentError(
                f"the package cache volume {self.config.nuget_cache_volume} does not exist; "
                "run the environment check"
            )

    def _create_volume(self, name: str, kind: str, mount: str, data: bytes) -> None:
        """Create a per-repo volume and copy `data` (a tar) into it through a helper."""
        self.engine.create_volume(name, self._labels(kind))
        self.volumes.append(name)
        helper = self.engine.create_container(
            ContainerSpec(
                name=self._name("copy"),
                image=self.config.helper_image,
                command=("true",),
                labels=self._labels("copy"),
                user=self.config.user,
                memory_mb=self.config.probe_limits.memory_mb,
                cpus=self.config.probe_limits.cpus,
                pids=self.config.probe_limits.pids,
                mounts=(Mount(name, mount, read_only=False),),
                network_mode="none",
            )
        )
        self.containers.append(helper)
        self.engine.put_archive(helper, mount, data)
        self._remove_container(helper)

    def _run_and_probe(
        self, work_volume: str, data_volume: str, discovery: WebProject
    ) -> ExecutionResult:
        app_name = self._name("app")
        started = self.clock()
        logger.info("Step run started")
        try:
            network = self.network or self._create_network()
            app = self._create(
                self._app_spec(app_name, network, work_volume, data_volume, discovery)
            )
            sidecar = self._create(self._probe_spec(network))
            self.engine.start(sidecar)
            self.engine.start(app)
            base_url = f"http://{APP_ALIAS}:{self.config.app_port}"
            outcome = self._wait_until_ready(app, sidecar, base_url)
            if outcome.ready and self.schema_environment:
                self._wait_for_schema(app)
            probe_results = (
                tuple(self._probe(sidecar, base_url, probe) for probe in self.request.probes)
                if outcome.ready
                else ()
            )
            log = self._redact(self.engine.logs(app))
            log = self._read_schema_answer(log)
        except EngineError as error:
            log = self._redact(str(error))
            outcome = StepOutcome(RunnerStep.RUN, engine_error=True, log_text=log)
            probe_results = ()
        if outcome.unresolved_host:
            log += (
                f"\n[runner] the probe sidecar could not resolve {APP_ALIAS!r} for more than "
                f"{self.config.resolve_grace_seconds:g} s; this is an environment problem\n"
            )
        self._log_step_end(RunnerStep.RUN, started, outcome)
        self._write_log(RunnerStep.RUN, log)
        kind = classify(dataclasses.replace(outcome, log_text=log))
        databases = unreachable_databases_in_log(log)
        if kind is not None:
            return ExecutionResult(
                build_status=StepStatus.SUCCEEDED,
                run_status=StepStatus.FAILED,
                failure_kind=kind,
                logs_excerpt=excerpt_log(log),
                logs_path=self.request.logs_dir,
                unreachable_databases=databases,
            )
        return ExecutionResult(
            build_status=StepStatus.SUCCEEDED,
            run_status=StepStatus.SUCCEEDED,
            logs_excerpt=excerpt_log(log),
            logs_path=self.request.logs_dir,
            probe_results=probe_results,
            windows_paths=windows_paths_in_log(log),
            unreachable_databases=databases,
        )

    def _wait_until_ready(self, app: str, sidecar: str, base_url: str) -> StepOutcome:
        deadline = self.clock() + self.config.readiness_timeout_seconds
        unresolved_since: float | None = None
        while True:
            response, error = self._http_request(sidecar, "GET", f"{base_url}/", None)
            if response is not None:
                return StepOutcome(RunnerStep.RUN, ready=True)
            if error == CURL_ERRORS[CURL_RESOLVE_ERROR]:
                unresolved_since = self.clock() if unresolved_since is None else unresolved_since
                if self.clock() - unresolved_since >= self.config.resolve_grace_seconds:
                    return StepOutcome(RunnerStep.RUN, unresolved_host=True)
            else:
                unresolved_since = None
            state = self.engine.state(app)
            if not state.running:
                return StepOutcome(
                    RunnerStep.RUN, exit_code=state.exit_code, oom_killed=state.oom_killed
                )
            if self.clock() >= deadline:
                return StepOutcome(RunnerStep.RUN, timed_out=True)
            self.sleep(self.config.readiness_poll_seconds)

    def _wait_for_schema(self, app: str) -> None:
        """Wait for the app's schema marker line, until it is not running or the time is up.

        Without an answer the schema is unknown, and the probes run anyway.
        """
        started = self.clock()
        deadline = started + self.config.schema_timeout_seconds
        while True:
            self.schema = parse_schema_marker(self._redact(self.engine.logs(app)))
            if self.schema is not None:
                logger.info(
                    "Schema step answered in %.1f s: %s",
                    self.clock() - started,
                    self.schema.outcome.value,
                    extra={"schema_outcome": self.schema.outcome.value},
                )
                return
            if not self.engine.state(app).running or self.clock() >= deadline:
                return
            self.sleep(self.config.readiness_poll_seconds)

    def _read_schema_answer(self, log: str) -> str:
        """Record the schema step's answer from the final log (when the wait did not find it)
        and return the log without the marker line: it is the runner's, not the app's."""
        if self.schema_environment and self.schema is None:
            self.schema = parse_schema_marker(log) or SchemaResult(SchemaOutcome.FAILED, NO_MARKER)
        return without_marker(log)

    def _probe(self, sidecar: str, base_url: str, probe: HttpProbe) -> ProbeResult:
        missing = [name for name in probe.variables_used if name not in self.variables]
        if missing:
            return ProbeResult(
                probe=probe,
                passed=False,
                error=f"needs {', '.join(missing)}, which no earlier probe captured",
                route_resolution=RouteResolution.DEPENDENCY_MISSING,
                capture=not_sent(probe.capture),
            )
        route = resolve_probe_path(probe, self.routes, self.controllers.primary)
        path, resolution = route.path, route.resolution
        if path is None:
            logger.info("Probe %s %s not sent: no declared route matches", probe.method, probe.path)
            return ProbeResult(
                probe=probe,
                passed=False,
                error="no route declared in the code matches the probe's paths",
                route_resolution=resolution,
                capture=not_sent(probe.capture),
            )
        path = fill_path(path, self.variables)
        body, adaptation = self._probe_body(probe, route)
        response, error = self._http_request(sidecar, probe.method.value, base_url + path, body)
        status = None if response is None else response.status
        shape = None if response is None else response_shape(response)
        expected = [fill_text(value, self.variables) for value in probe.expect_values]
        absent = (
            ()
            if response is None or shape is ResponseShape.CUT
            else missing_values(response.body, expected)
        )
        rejection = None if response is None else body_rejection(response)
        captured = None if probe.capture is None else capture_value(probe.capture, response)
        if captured is not None and captured.value is not None:
            self.variables[captured.name] = captured.value
        return ProbeResult(
            probe=probe,
            actual_status=status,
            passed=status in probe.allowed_statuses,
            error=error[:MAX_PROBE_ERROR_CHARS],
            sent_path=path,
            route_resolution=resolution,
            controller=route.controller,
            sent_body=body,
            body_adaptation=adaptation,
            response_excerpt="" if response is None else self._redact(excerpt(response.body)),
            capture=captured,
            response_shape=shape,
            missing_values=absent,
            body_rejected=rejection is not None,
            rejected_type=rejection or None,
        )

    def _probe_body(
        self, probe: HttpProbe, route: ProbeRoute
    ) -> tuple[str | None, BodyAdaptation | None]:
        """The body to send: the probe's intended body adapted to the action's model."""
        if probe.body is None:
            return None, None
        body = fill_body(probe.body, self.variables)
        if route.route is None or self.project_sources is None:
            return body, BodyAdaptation(
                adapted=False, reason="the probe's route was not resolved against the code"
            )
        return adapt_body(body, self.project_sources.body_model(route.route))

    def _http_request(
        self, sidecar: str, method: str, url: str, body: str | None
    ) -> tuple[HttpResponse | None, str]:
        """Send one request from the sidecar; return the response (None if no answer) and an
        error.

        curl prints the headers and then the body, cut at `max_response_bytes` by `head`, so
        a large or binary body never fails the probe. Arguments reach curl through `"$@"`, so
        nothing in them is interpreted by the shell.
        """
        curl = [
            "--silent",
            "--globoff",
            "--dump-header",
            "-",
            "--output",
            "-",
            "--max-time",
            str(self.config.probe_timeout_seconds),
            "--request",
            method,
        ]
        if body is not None:
            # --data-raw never treats a leading "@" as a file name.
            curl += ["--header", "Content-Type: application/json", "--data-raw", body]
        curl += ["--", url]
        script = f'set -o pipefail; curl "$@" | head -c {self.config.max_response_bytes}'
        result = self.engine.exec(sidecar, ("sh", "-c", script, "sh", *curl))
        response = parse_response(result.output, self.config.max_response_bytes)
        if response is not None:
            # A body cut by `head` makes curl exit with a write error; the response is fine.
            return response, ""
        return None, CURL_ERRORS.get(result.exit_code, f"no answer (curl exit {result.exit_code})")

    # ------------------------------------------------------------------ steps and specs

    def _run_step(self, step: RunnerStep, spec: ContainerSpec, timeout: float) -> _StepRecord:
        started = self.clock()
        logger.info("Step %s started", step.value)
        try:
            container = self._create(spec)
            self.engine.start(container)
            exit_code, oom_killed, timed_out = self._wait_for_exit(container, started + timeout)
            log = self._redact(self.engine.logs(container))
            self._remove_container(container)
            outcome = StepOutcome(step, exit_code, timed_out, oom_killed, log_text=log)
        except EngineError as error:
            log = self._redact(str(error))
            outcome = StepOutcome(step, engine_error=True, log_text=log)
        self._log_step_end(step, started, outcome)
        self._write_log(step, log)
        return _StepRecord(step, outcome, log)

    def _wait_for_exit(self, container: str, deadline: float) -> tuple[int | None, bool, bool]:
        while True:
            state = self.engine.state(container)
            if not state.running:
                return state.exit_code, state.oom_killed, False
            if self.clock() >= deadline:
                return None, state.oom_killed, True
            self.sleep(self.config.step_poll_seconds)

    def _step_spec(
        self,
        kind: str,
        image: str,
        command: tuple[str, ...],
        work_volume: str,
        *,
        cache_read_only: bool,
        network_mode: str,
        limits: ContainerLimits,
    ) -> ContainerSpec:
        return ContainerSpec(
            name=self._name(kind),
            image=image,
            command=command,
            labels=self._labels(kind),
            user=self.config.user,
            memory_mb=limits.memory_mb,
            cpus=limits.cpus,
            pids=limits.pids,
            mounts=(
                Mount(work_volume, WORK_MOUNT, read_only=False),
                Mount(self.config.nuget_cache_volume, CACHE_MOUNT, read_only=cache_read_only),
            ),
            network_mode=network_mode,
            environment=DOTNET_ENVIRONMENT,
        )

    def _app_spec(
        self, name: str, network: str, work_volume: str, data_volume: str, discovery: WebProject
    ) -> ContainerSpec:
        limits = self.config.run_limits
        environment = {
            **dict(self.request.environment),
            # Set after the student's environment, so it cannot change the connection the run
            # gives the app, and last for the port.
            **self.connection_environment,
            **self.schema_environment,
            # Set last, so the student's environment cannot move the app to another port.
            "ASPNETCORE_HTTP_PORTS": str(self.config.app_port),
        }
        return ContainerSpec(
            name=name,
            image=self._images().runtime,
            command=("dotnet", f"{OUTPUT_DIR}/{discovery.assembly_name}.dll"),
            labels=self._labels("app"),
            user=self.config.user,
            memory_mb=limits.memory_mb,
            cpus=limits.cpus,
            pids=limits.pids,
            mounts=(
                Mount(work_volume, WORK_MOUNT, read_only=True),
                # The only writable place: the repo's copy, discarded in cleanup.
                Mount(data_volume, DATA_MOUNT, read_only=False),
            ),
            network=network,
            network_aliases=(APP_ALIAS,),
            environment=environment,
            read_only_root=True,
            tmpfs=TMPFS,
            working_dir=app_working_dir(discovery.folder),
        )

    def _probe_spec(self, network: str) -> ContainerSpec:
        limits = self.config.probe_limits
        budget = self.config.readiness_timeout_seconds + self.config.probe_timeout_seconds * (
            len(self.request.probes) + 1
        )
        return ContainerSpec(
            name=self._name("probe"),
            image=self.config.probe_image,
            command=(str(int(budget) + 60),),
            entrypoint=("sleep",),
            labels=self._labels("probe"),
            user=self.config.user,
            memory_mb=limits.memory_mb,
            cpus=limits.cpus,
            pids=limits.pids,
            network=network,
            read_only_root=True,
        )

    # ------------------------------------------------------------------ results

    def _prepare_failed(
        self, message: str, *, project_found: bool = True, engine: bool = False
    ) -> ExecutionResult:
        message = self._redact(message)
        outcome = StepOutcome(
            RunnerStep.PREPARE,
            exit_code=0 if engine else 1,
            project_found=project_found,
            engine_error=engine,
            log_text=message,
        )
        logger.info("Step prepare failed: %s", message)
        self._write_log(RunnerStep.PREPARE, message + "\n")
        return ExecutionResult(
            prepare_status=StepStatus.FAILED,
            build_status=StepStatus.SKIPPED,
            run_status=StepStatus.SKIPPED,
            failure_kind=classify(outcome) or FailureKind.ENVIRONMENT_ERROR,
            logs_excerpt=excerpt_log(message),
            logs_path=self.request.logs_dir,
        )

    def _build_failed(self, kind: FailureKind, log: str) -> ExecutionResult:
        return ExecutionResult(
            build_status=StepStatus.FAILED,
            run_status=StepStatus.SKIPPED,
            failure_kind=kind,
            logs_excerpt=excerpt_log(log),
            logs_path=self.request.logs_dir,
        )

    # ------------------------------------------------------------------ helpers

    def _images(self) -> FrameworkImages:
        if self.framework_images is None:
            raise RuntimeError("the project's framework images are chosen during prepare")
        return self.framework_images

    def _name(self, kind: str) -> str:
        raw = f"{self.config.label_prefix}-{self.request.run_id}-{self.request.repo_id}-{kind}"
        return f"{_INVALID_NAME_CHARACTERS.sub('-', raw)}-{self.suffix}"

    def _labels(self, kind: str) -> dict[str, str]:
        prefix = self.config.label_prefix
        return {
            prefix: "1",
            f"{prefix}.run": self.request.run_id,
            f"{prefix}.repo": self.request.repo_id,
            f"{prefix}.kind": kind,
        }

    def _create(self, spec: ContainerSpec) -> str:
        container = self.engine.create_container(spec)
        self.containers.append(container)
        return container

    def _remove_container(self, container: str) -> None:
        self.engine.remove_container(container)
        self.containers.remove(container)

    def _write_log(self, step: RunnerStep, text: str) -> None:
        path: Path = self.request.logs_dir / f"{step.value}.log"
        path.write_bytes(self._redact(text).encode("utf-8"))

    def _redact(self, text: str) -> str:
        """`text` without the run's connection string or any password of the database
        server: an app can print what it was given."""
        if self.database is None:
            return text
        if self.connection is not None:
            text = text.replace(self.connection, REDACTED)
        return self.database.redact(text)

    def _log_step_end(self, step: RunnerStep, started: float, outcome: StepOutcome) -> None:
        kind = classify(outcome)
        logger.info(
            "Step %s finished in %.1f s: %s",
            step.value,
            self.clock() - started,
            "ok" if kind is None else kind.value,
            extra={"step": step.value, "outcome": "ok" if kind is None else kind.value},
        )

    def _create_network(self) -> str:
        """The repo's internal network: no route to the host or the internet."""
        network = self._name("net")
        self.engine.create_network(network, self._labels("network"), internal=True)
        self.networks.append(network)
        self.network = network
        return network

    def _provide_database(self, plan: DatabasePlan | None) -> None:
        """Create the repo's network and an empty database on it when the repo uses SQL Server
        and databases are on; otherwise do nothing. It runs before the archives are built.

        Raises:
            ExecutionEnvironmentError: the server is not running or refused the request.
            EngineError: the network cannot be created.
        """
        if self.database is None or self.config.database is None:
            return
        if plan is None or not plan.uses_database:
            return
        self._preflight()
        network = self._create_network()
        name = database_name(
            self.request.repo_id, self.request.run_id, self.config.database.max_database_name_length
        )
        # Recorded first: a failure inside `create_database` still has to be undone.
        self.databases.append((name, network))
        self.connection = self.database.create_database(name, network)
        self.connection_environment = {
            f"{ENVIRONMENT_PREFIX}{connection_name}": self.connection
            for connection_name in plan.connection_names
        }
        logger.info(
            "Created an empty database for this run",
            extra={"connection_names": len(plan.connection_names)},
        )

    def _drop_databases(self) -> None:
        if self.database is None:
            return
        for name, network in reversed(self.databases):
            try:
                self.database.drop_database(name, network)
            except ExecutionEnvironmentError as error:
                logger.warning("Cleanup could not drop the run's database: %s", error)
        self.databases.clear()

    def _cleanup(self) -> None:
        """Remove everything this execution created; never raise."""
        for container in reversed(self.containers):
            self._quietly("container", self.engine.remove_container, container)
        self._drop_databases()
        for network in reversed(self.networks):
            self._quietly("network", self.engine.remove_network, network)
        for volume in reversed(self.volumes):
            self._quietly("volume", self.engine.remove_volume, volume)
        self.containers.clear()
        self.networks.clear()
        self.volumes.clear()

    @staticmethod
    def _quietly(kind: str, remove: Callable[[str], None], name: str) -> None:
        try:
            remove(name)
        except EngineError as error:
            logger.warning("Cleanup could not remove %s %s: %s", kind, name, error)


def app_working_dir(web_folder: str) -> str:
    """The app's working directory: the Web project's folder in the repo's writable copy."""
    return f"{DATA_REPO_DIR}/{web_folder}" if web_folder else DATA_REPO_DIR


CHOICE_REASONS = {
    WebProjectChoiceReason.ENTRY_POINT: "the only one with an entry point",
    WebProjectChoiceReason.REFERENCES_PROJECTS: "the only one that references other projects",
    WebProjectChoiceReason.RECENTLY_CHANGED: "the one the latest commits changed",
}


def _describe_choice(choice: WebProjectChoice) -> str:
    """Which Web project was chosen of several, and why; nothing when there was one."""
    if choice.reason is WebProjectChoiceReason.SINGLE:
        return ""
    return (
        f"chosen of the Web projects {', '.join(choice.candidates)}: "
        f"{CHOICE_REASONS[choice.reason]} ({choice.reason.value})\n"
    )


def _with_unreadable(message: str, discovery: DiscoveryFailure) -> str:
    if not discovery.unreadable:
        return message
    return f"{message}; unreadable project files: {', '.join(discovery.unreadable)}"


def _describe_paths(rewrites: tuple[PathRewrite, ...]) -> str:
    """One prepare-log line per detected path (kept in the per-repo log, not the app log)."""
    lines = []
    for rewrite in rewrites:
        if rewrite.created_path is not None:
            outcome = (
                f"not in the repo: rewritten to {rewrite.rewritten!r}, created empty at "
                f"{rewrite.created_path!r} in the run's copy"
            )
        elif rewrite.rewritten is not None:
            outcome = f"rewritten to {rewrite.rewritten!r}"
        else:
            outcome = f"not rewritten ({rewrite.not_rewritten_reason})"
        lines.append(
            f"{rewrite.kind} path {rewrite.original!r} at {rewrite.file_path}:{rewrite.line}: "
            f"{outcome}\n"
        )
    return "".join(lines)


def _database_use(plan: DatabasePlan | None, schema: SchemaResult | None) -> DatabaseUse:
    """What the run did about the repo's database; `off` when databases are off.

    A repo that uses SQL Server but has no `DbContext` is recorded as such; otherwise the
    schema step's answer is added (none when the step was not added or never answered).
    """
    if plan is None:
        return DatabaseUse(status=DatabaseUseStatus.OFF)
    use = plan.use()
    if plan.uses_database and not plan.has_context:
        return use.model_copy(update={"schema_outcome": SchemaOutcome.NO_CONTEXT})
    if schema is None:
        return use
    return use.model_copy(
        update={"schema_outcome": schema.outcome, "schema_failure": schema.failure}
    )


def _describe_database(use: DatabaseUse) -> str:
    """The database use as prepare-log lines: names and places only, never a connection."""
    if use.status is DatabaseUseStatus.OFF:
        return ""
    lines = [f"database: {use.status.value}\n"]
    if use.connection_names:
        lines.append(f"connection given by environment as: {', '.join(use.connection_names)}\n")
    lines += [
        f"connection string replaced at {place.file_path}:{place.line}\n"
        for place in use.rewritten_literals
    ]
    lines += [
        f"not given the connection: {item.reason.value} x{item.count}\n" for item in use.unresolved
    ]
    return "".join(lines)


def _describe_routes(routes: RouteTable | None) -> str:
    """The route table, one prepare-log line per route or unsupported form."""
    if routes is None:
        return ""
    lines = [
        f"route {route.method or 'ANY'} /{route.template} "
        f"({route.controller}.{route.action}, {route.file_path}:{route.line})\n"
        for route in routes.routes
    ]
    lines += [
        f"unsupported routing: {item.form} at {item.file_path}:{item.line}\n"
        for item in routes.unsupported
    ]
    return "".join(lines)


def _describe_controllers(routes: RouteTable | None, choice: ControllerChoice) -> str:
    """The controllers that could serve probes, and the one the probes are steered to."""
    if routes is None or not routes.usable:
        return ""
    if choice.primary is None:
        return "controllers serving probes: none\n"
    return (
        f"controllers serving probes: {', '.join(choice.serving)}; "
        f"probes sent to {choice.primary} when it serves them\n"
    )
