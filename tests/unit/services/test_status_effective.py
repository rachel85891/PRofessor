"""The status workbook reads the effective view of each repo run (made-up data)."""

import logging
from datetime import UTC, datetime

import pytest

from hw_checker.domain import (
    AssignmentResult,
    EditAction,
    Finding,
    FindingSource,
    JudgedFinding,
    ReportEdit,
    Severity,
    StatusReport,
    Verdict,
)
from hw_checker.judge.registry import rejected_judged_finding
from hw_checker.judge.validators.base import Rejection
from hw_checker.services.status import StatusService
from tests.fakes.clock import FakeClock
from tests.fakes.reporting import FakeStatusWriter
from tests.fakes.storage import InMemoryStorage
from tests.unit.domain import builders
from tests.unit.services.test_status import CATALOG, ROSTER, repo_run, store


def candidate(finding_id: str, requirement_id: str, severity: Severity = Severity.MAJOR) -> Finding:
    return builders.finding(
        id=finding_id, requirement_id=requirement_id, assignment_id="hw01", severity=severity
    )


def verdict(
    finding: Finding, outcome: Verdict = Verdict.ACCEPTED, **extra: object
) -> JudgedFinding:
    return JudgedFinding(finding=finding, verdict=outcome, reason="Because.", **extra)  # type: ignore[arg-type]


def edit(action: EditAction, finding_id: str) -> ReportEdit:
    return ReportEdit(
        edit_id=f"e-{finding_id}",
        repo_run_id="run-1/ayala",
        finding_id=finding_id,
        action=action,
        actor="dev",
        created_at=datetime(2026, 12, 24, 9, 0, tzinfo=UTC),
    )


def reviewed_storage() -> InMemoryStorage:
    """ayala's run: one accepted (lowered), one judge-rejected, one not judged, one
    validator-only rejection."""
    kept = candidate("c-1", "hw01-r1", Severity.CRITICAL)
    by_judge = candidate("c-2", "hw01-r2")
    waiting = candidate("c-3", "hw01-r3")
    by_validator = candidate("c-4", "hw01-r4")
    result = AssignmentResult(assignment_id="hw01", findings=(kept, by_judge, waiting))
    run = repo_run("run-1", "ayala", (result,)).model_copy(
        update={
            "judged_findings": (
                verdict(kept, adjusted_severity=Severity.MINOR),
                verdict(by_judge, Verdict.REJECTED),
                rejected_judged_finding(by_validator, Rejection(validator="quote", reason="No.")),
            )
        }
    )
    storage = InMemoryStorage()
    store(storage, "run-1", 1, run)
    return storage


def build(storage: InMemoryStorage, *, with_edits: bool = True) -> StatusReport:
    return StatusService(
        storage.runs,
        storage.proposals,
        FakeStatusWriter(),
        FakeClock(),
        storage.report_edits if with_edits else None,
    ).build(ROSTER, CATALOG)


def hw01_counts(report: StatusReport) -> tuple[int | None, ...]:
    cell = next(c for c in report.rows[0].cells if c.assignment_id == "hw01")
    return (cell.critical, cell.major, cell.minor, cell.not_evaluated)


def test_the_counts_come_from_the_effective_view() -> None:
    report = build(reviewed_storage())

    # the lowered one is minor; the rejected is gone; the not judged one is not evaluated
    assert hw01_counts(report) == (0, 0, 1, 1)


def test_a_stored_edit_changes_the_counts() -> None:
    storage = reviewed_storage()
    storage.report_edits.save(edit(EditAction.REMOVE, "c-1"))
    storage.report_edits.save(edit(EditAction.RESTORE, "c-2"))

    assert hw01_counts(build(storage)) == (0, 1, 0, 1)


def test_without_an_edit_repository_edits_are_not_read() -> None:
    storage = reviewed_storage()
    storage.report_edits.save(edit(EditAction.REMOVE, "c-1"))

    assert hw01_counts(build(storage, with_edits=False)) == (0, 0, 1, 1)


def test_a_bad_edit_falls_back_to_the_view_without_edits_and_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    storage = reviewed_storage()
    storage.report_edits.save(edit(EditAction.REMOVE, "no-such-finding"))

    with caplog.at_level(logging.WARNING):
        report = build(storage)

    assert hw01_counts(report) == (0, 0, 1, 1)
    [warning] = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert "no-such-finding" not in warning.getMessage()
    assert "c-1" not in warning.getMessage()


def test_the_candidate_columns_count_the_latest_checked_run() -> None:
    row = build(reviewed_storage()).rows[0]

    assert row.candidates_removed == 2  # judge-rejected and validator-rejected
    assert row.candidates_not_judged == 1


def test_a_run_without_candidates_has_blank_candidate_columns() -> None:
    storage = InMemoryStorage()
    plain = builders.finding(
        id="d-1",
        requirement_id="hw01-r1",
        assignment_id="hw01",
        evidence=None,
        source=FindingSource.DETERMINISTIC,
    )
    store(
        storage,
        "run-1",
        1,
        repo_run("run-1", "ayala", (AssignmentResult(assignment_id="hw01", findings=(plain,)),)),
    )

    row = build(storage).rows[0]

    assert (row.candidates_removed, row.candidates_not_judged) == (None, None)
    assert (build(storage).rows[3].candidates_removed) is None


def test_candidates_with_no_rejections_show_zero_not_blank() -> None:
    kept = candidate("c-1", "hw01-r1")
    storage = InMemoryStorage()
    run = repo_run("run-1", "ayala", (AssignmentResult(assignment_id="hw01", findings=(kept,)),))
    store(storage, "run-1", 1, run.model_copy(update={"judged_findings": (verdict(kept),)}))

    row = build(storage).rows[0]

    assert (row.candidates_removed, row.candidates_not_judged) == (0, 0)
