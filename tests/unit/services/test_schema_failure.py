"""What a failed schema step does to a requirement's neighbours and to its report sentence
(stage HW05-DB-5). All data here is made up."""

from pathlib import Path

from hw_checker.domain import (
    AssignmentResult,
    DatabaseUse,
    DatabaseUseStatus,
    ExecutionResult,
    NotEvaluated,
    NotEvaluatedReason,
    ProbeResult,
    RouteResolution,
    SchemaOutcome,
    StepStatus,
)
from hw_checker.reporting.wording import NOT_EVALUATED_REASONS, SCHEMA_UNAVAILABLE
from hw_checker.services.deterministic_checks import DeterministicCheckService
from tests.unit.services.test_database_unavailable import checker
from tests.unit.services.test_windows_path import ASSIGNMENT, CREATE, LIST, READ_BACK

DETAIL = "tables: failed (InvalidOperationException)"


def failed_use() -> DatabaseUse:
    return DatabaseUse(
        status=DatabaseUseStatus.USED,
        schema_outcome=SchemaOutcome.FAILED,
        schema_failure="InvalidOperationException",
    )


def evaluate(use: DatabaseUse, list_status: int = 500) -> AssignmentResult:
    results = (
        ProbeResult(probe=CREATE, actual_status=500, passed=False, sent_path="/api/items"),
        ProbeResult(
            probe=READ_BACK, passed=False, route_resolution=RouteResolution.DEPENDENCY_MISSING
        ),
        ProbeResult(
            probe=LIST, actual_status=list_status, passed=list_status == 200, sent_path="/api/items"
        ),
    )
    execution = ExecutionResult(
        build_status=StepStatus.SUCCEEDED,
        run_status=StepStatus.SUCCEEDED,
        probe_results=results,
        database_use=use,
    )
    return DeterministicCheckService(checker()).evaluate(ASSIGNMENT, Path("repo"), execution)


def test_a_failed_schema_moves_the_probe_and_its_dependents_to_not_evaluated() -> None:
    result = evaluate(failed_use(), list_status=404)

    assert result.findings == ()
    assert result.not_evaluated == tuple(
        NotEvaluated(
            requirement_id=requirement_id,
            reason=NotEvaluatedReason.DATABASE_UNAVAILABLE,
            detail=DETAIL,
        )
        for requirement_id in ("hw05-create", "hw05-read-back", "hw05-list")
    )


def test_no_context_and_not_attempted_leave_the_findings() -> None:
    for outcome in (SchemaOutcome.NO_CONTEXT, SchemaOutcome.NOT_ATTEMPTED):
        use = DatabaseUse(status=DatabaseUseStatus.USED, schema_outcome=outcome)

        result = evaluate(use)

        assert {finding.requirement_id for finding in result.findings} >= {"hw05-create"}
        assert all(
            entry.reason is not NotEvaluatedReason.DATABASE_UNAVAILABLE
            for entry in result.not_evaluated
        )


def test_the_schema_sentence_does_not_blame_the_students_computer() -> None:
    assert "student's own computer" not in SCHEMA_UNAVAILABLE
    assert NOT_EVALUATED_REASONS[NotEvaluatedReason.DATABASE_UNAVAILABLE] != SCHEMA_UNAVAILABLE
