"""A failing probe is not held against the student when the checker could not create the
tables of the model (`database_unavailable`, stage HW05-DB-5). All data here is made up."""

from collections.abc import Callable

import pytest

from hw_checker.checks.deterministic.http import evaluate_http
from hw_checker.domain import (
    DatabaseUse,
    DatabaseUseStatus,
    ExecutionResult,
    Finding,
    NotEvaluatedOutcome,
    NotEvaluatedReason,
    ProbeCapture,
    ProbeResult,
    RouteResolution,
    SchemaOutcome,
)
from tests.unit.checks.test_build_and_http import (
    CREATE,
    GET_ALL,
    GET_MISSING,
    HTTP_REQUIREMENT,
    check_input,
    result,
    run_ok,
)

Outcome = tuple[Finding, ...] | NotEvaluatedReason | NotEvaluatedOutcome

FAILED_DETAIL = "tables: failed (InvalidOperationException)"


def used(outcome: SchemaOutcome, failure: str | None = None) -> DatabaseUse:
    return DatabaseUse(
        status=DatabaseUseStatus.USED, schema_outcome=outcome, schema_failure=failure
    )


BLOCKING = {
    "failed": used(SchemaOutcome.FAILED, "InvalidOperationException"),
    "unknown": used(SchemaOutcome.FAILED, "no_marker"),
}
NOT_BLOCKING = {
    "created": used(SchemaOutcome.CREATED),
    "migrated": used(SchemaOutcome.MIGRATED),
    "no_context": used(SchemaOutcome.NO_CONTEXT),
    "not_attempted": used(SchemaOutcome.NOT_ATTEMPTED),
}


def with_use(execution: ExecutionResult, use: DatabaseUse | None) -> ExecutionResult:
    return execution.model_copy(update={"database_use": use})


def evaluate(execution: ExecutionResult) -> Outcome:
    return evaluate_http(check_input(HTTP_REQUIREMENT, execution))


def is_finding(outcome: Outcome) -> bool:
    return isinstance(outcome, tuple) and len(outcome) == 1


def capturing() -> tuple[ProbeResult, ProbeResult]:
    """The unsent probe that needs the id CREATE captures, and CREATE's probe."""
    creating = CREATE.model_copy(update={"capture": ProbeCapture(name="id", source="body:id")})
    reading = GET_MISSING.model_copy(update={"path": "/api/products/{id}"})
    unsent = ProbeResult(
        probe=reading, passed=False, route_resolution=RouteResolution.DEPENDENCY_MISSING
    )
    return unsent, ProbeResult(probe=creating, passed=False)


def unsent_after_a_failed_capture() -> ExecutionResult:
    """CREATE failed with a 500, so the probe that needs the id it captures was not sent."""
    unsent, creating = capturing()
    failed = creating.model_copy(update={"actual_status": 500})
    return run_ok(result(GET_ALL, 200), unsent, failed)


FAILING: list[Callable[[], ExecutionResult]] = [
    lambda: run_ok(result(GET_ALL, 200), result(GET_MISSING, 500)),
    lambda: run_ok(result(GET_ALL, 200), result(GET_MISSING, 200)),
    lambda: run_ok(result(GET_ALL, 200), result(CREATE, None)),
    unsent_after_a_failed_capture,
]
FAILING_IDS = ["5xx", "wrong-status", "no-answer", "unsent-capture-failed"]


@pytest.mark.parametrize("make", FAILING, ids=FAILING_IDS)
@pytest.mark.parametrize("state", BLOCKING)
def test_a_failing_probe_is_not_evaluated_when_the_tables_could_not_be_created(
    state: str, make: Callable[[], ExecutionResult]
) -> None:
    outcome = evaluate(with_use(make(), BLOCKING[state]))

    assert isinstance(outcome, NotEvaluatedOutcome)
    assert outcome.reason is NotEvaluatedReason.DATABASE_UNAVAILABLE


@pytest.mark.parametrize("make", FAILING, ids=FAILING_IDS)
@pytest.mark.parametrize("state", NOT_BLOCKING)
def test_other_schema_states_change_nothing(
    state: str, make: Callable[[], ExecutionResult]
) -> None:
    outcome = evaluate(with_use(make(), NOT_BLOCKING[state]))

    assert is_finding(outcome) or outcome is NotEvaluatedReason.DEPENDENCY_FAILED


@pytest.mark.parametrize("state", [*BLOCKING, *NOT_BLOCKING])
def test_a_passing_probe_still_passes(state: str) -> None:
    use = {**BLOCKING, **NOT_BLOCKING}[state]
    execution = with_use(
        run_ok(result(GET_ALL, 200), result(GET_MISSING, 404), result(CREATE, 201)), use
    )

    assert evaluate(execution) == ()


def test_the_detail_names_the_state_and_the_exception_type_only() -> None:
    execution = with_use(run_ok(result(GET_MISSING, 500)), BLOCKING["failed"])

    assert evaluate(execution) == NotEvaluatedOutcome(
        reason=NotEvaluatedReason.DATABASE_UNAVAILABLE, detail=FAILED_DETAIL
    )


def test_an_unknown_state_names_no_exception() -> None:
    execution = with_use(run_ok(result(GET_MISSING, 500)), BLOCKING["unknown"])

    outcome = evaluate(execution)

    assert isinstance(outcome, NotEvaluatedOutcome)
    assert outcome.detail == "tables: unknown"


def test_an_unsent_probe_whose_capture_passed_is_not_blamed_on_the_schema() -> None:
    unsent, creating = capturing()
    created = creating.model_copy(update={"actual_status": 201, "passed": True})
    execution = with_use(run_ok(unsent, created), BLOCKING["failed"])

    assert evaluate(execution) is NotEvaluatedReason.DEPENDENCY_FAILED


@pytest.mark.parametrize(
    "use",
    [
        pytest.param(None, id="no-use-recorded"),
        pytest.param(DatabaseUse(status=DatabaseUseStatus.NOT_USED_NO_DATABASE), id="no-database"),
        pytest.param(DatabaseUse(status=DatabaseUseStatus.OFF), id="databases-off"),
        pytest.param(
            DatabaseUse(status=DatabaseUseStatus.NOT_USED_OTHER_PROVIDER), id="other-provider"
        ),
    ],
)
def test_a_repo_without_database_use_behaves_as_before(use: DatabaseUse | None) -> None:
    assert is_finding(evaluate(with_use(run_ok(result(GET_MISSING, 500)), use)))


def test_an_unreachable_database_keeps_its_bare_reason() -> None:
    execution = with_use(run_ok(result(GET_MISSING, 500)), BLOCKING["failed"]).model_copy(
        update={"unreachable_databases": ("SQL Server",)}
    )

    assert evaluate(execution) is NotEvaluatedReason.DATABASE_UNAVAILABLE
