"""The schema's state and the round's database counts (stage HW05-DB-4); all data invented."""

import pytest

from hw_checker.adapters.docker_runner.schema_step import NO_MARKER as RUNNER_NO_MARKER
from hw_checker.domain import (
    DatabaseCounts,
    DatabaseLocation,
    DatabaseUnresolvedReason,
    DatabaseUse,
    DatabaseUseStatus,
    ExecutionResult,
    RepoRunResult,
    RepoSummary,
    RunStatus,
    RunSummary,
    SchemaOutcome,
    SchemaState,
    StepStatus,
    UnresolvedDatabaseUse,
    schema_state,
)
from hw_checker.domain.database_report import NO_MARKER
from hw_checker.domain.run import RepoRunStatus
from tests.unit.domain import builders


def used(
    outcome: SchemaOutcome = SchemaOutcome.NOT_ATTEMPTED,
    failure: str | None = None,
    unresolved: tuple[UnresolvedDatabaseUse, ...] = (),
) -> DatabaseUse:
    return DatabaseUse(
        status=DatabaseUseStatus.USED,
        connection_names=("Default",),
        rewritten_literals=(DatabaseLocation(file_path="Program.cs", line=3),),
        unresolved=unresolved,
        schema_outcome=outcome,
        schema_failure=failure,
    )


def a_repo_run(execution: ExecutionResult | None) -> RepoRunResult:
    return RepoRunResult(
        repo_run_id="run/old__webapi",
        repo=builders.repo_target(),
        status=RepoRunStatus.DONE,
        execution=execution,
    )


def test_the_marker_word_is_the_runner_s() -> None:
    assert NO_MARKER == RUNNER_NO_MARKER


@pytest.mark.parametrize(
    ("use", "state"),
    [
        (used(SchemaOutcome.CREATED), SchemaState.CREATED),
        (used(SchemaOutcome.MIGRATED), SchemaState.MIGRATED),
        (used(SchemaOutcome.NO_CONTEXT), SchemaState.NO_CONTEXT),
        (used(SchemaOutcome.FAILED, "SqlException"), SchemaState.FAILED),
        (used(SchemaOutcome.FAILED, "unknown"), SchemaState.FAILED),
        (used(SchemaOutcome.FAILED, NO_MARKER), SchemaState.UNKNOWN),
        (used(SchemaOutcome.NOT_ATTEMPTED), SchemaState.NOT_ATTEMPTED),
    ],
)
def test_the_schema_state_of_each_outcome(use: DatabaseUse, state: SchemaState) -> None:
    assert schema_state(use) is state


def test_counts_add_up_and_leave_out_repos_without_a_database() -> None:
    uses = [
        used(SchemaOutcome.CREATED),
        used(SchemaOutcome.CREATED),
        used(SchemaOutcome.MIGRATED),
        used(SchemaOutcome.NO_CONTEXT),
        used(SchemaOutcome.FAILED, "SqlException"),
        used(SchemaOutcome.FAILED, NO_MARKER),
        used(SchemaOutcome.NOT_ATTEMPTED),
        DatabaseUse(status=DatabaseUseStatus.NOT_USED_NO_DATABASE),
        DatabaseUse(status=DatabaseUseStatus.NOT_USED_OTHER_PROVIDER),
        DatabaseUse(status=DatabaseUseStatus.OFF),
        None,
    ]

    counts = DatabaseCounts.from_uses(uses)

    assert counts == DatabaseCounts(
        with_database=7,
        created=2,
        migrated=1,
        no_context=1,
        failed=1,
        unknown=1,
        not_attempted=1,
        not_rewritten=0,
    )
    assert (
        counts.created
        + counts.migrated
        + counts.no_context
        + counts.failed
        + counts.unknown
        + counts.not_attempted
        == counts.with_database
    )


def test_counts_of_places_not_rewritten_add_up_over_reasons_and_repos() -> None:
    first = used(
        unresolved=(
            UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.BUILT_LITERAL, count=2),
            UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.NAME_NOT_READ, count=1),
        )
    )
    second = used(
        unresolved=(UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.BUILT_LITERAL, count=4),)
    )

    assert DatabaseCounts.from_uses([first, second]).not_rewritten == 7


def test_no_uses_count_for_nothing() -> None:
    assert DatabaseCounts.from_uses([]) == DatabaseCounts()


def test_a_repo_summary_carries_the_database_use_and_the_run_summary_counts_it() -> None:
    use = used(SchemaOutcome.CREATED)
    execution = ExecutionResult(
        build_status=StepStatus.SUCCEEDED, run_status=StepStatus.SUCCEEDED, database_use=use
    )
    repo_run = a_repo_run(execution)
    line = RepoSummary.from_repo_run(repo_run)
    summary = RunSummary(
        run_id="20261029-090000-abc123",
        assignment_id="hw05",
        status=RunStatus.COMPLETED,
        repos=(line, RepoSummary(repo_id="other__webapi", status=RepoRunStatus.DONE)),
    )

    assert line.database_use == use
    assert summary.database_counts == DatabaseCounts(with_database=1, created=1)


def test_a_repo_without_an_execution_has_no_database_use() -> None:
    line = RepoSummary.from_repo_run(a_repo_run(None))

    assert line.database_use is None


def test_results_stored_before_these_fields_still_load() -> None:
    """A stored `DatabaseUse` without the schema fields, a stored execution without a
    database use, and a stored summary line without one."""
    use = DatabaseUse.model_validate_json('{"status": "used"}')
    execution = ExecutionResult.model_validate_json(
        '{"build_status": "succeeded", "run_status": "succeeded"}'
    )
    line = RepoSummary.model_validate_json('{"repo_id": "old__webapi", "status": "done"}')

    assert schema_state(use) is SchemaState.NOT_ATTEMPTED
    assert execution.database_use is None
    assert line.database_use is None
    assert DatabaseCounts.from_uses([line.database_use]) == DatabaseCounts()
