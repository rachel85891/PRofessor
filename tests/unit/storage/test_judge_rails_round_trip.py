"""A repo run with reviewer candidates, verdicts of every kind and a developer edit, saved in
a real SQLite database and read back: every reader sees the same effective view (stage J3c)."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hw_checker.adapters.storage_sqlite import SqlStorage, migrate
from hw_checker.domain import (
    Assignment,
    AssignmentResult,
    EditAction,
    Finding,
    JudgedFinding,
    NotEvaluated,
    NotEvaluatedReason,
    ReportEdit,
    RepoRunResult,
    Run,
    RunStatus,
    Severity,
    StatusReport,
    Verdict,
)
from hw_checker.domain.effective_run import effective_run
from hw_checker.judge.diff import build_round_diff
from hw_checker.judge.registry import rejected_judged_finding
from hw_checker.judge.validators.base import Rejection
from hw_checker.reporting.writer import MarkdownReportWriter
from hw_checker.services.reports import ReportService
from hw_checker.services.status import StatusService
from tests.fakes.clock import FakeClock
from tests.fakes.reporting import FakeStatusWriter
from tests.unit.domain import builders
from tests.unit.services.test_status import CATALOG, ROSTER, repo_run

RUN_ID = "run-1"
JUDGE_TEXT = "The judge's clearer text."
DEVELOPER_TEXT = "The developer's own text."


def candidate(finding_id: str, requirement_id: str, severity: Severity = Severity.MAJOR) -> Finding:
    return builders.finding(
        id=finding_id,
        requirement_id=requirement_id,
        assignment_id="hw01",
        severity=severity,
        message_he=None,
        message_en=f"Message of {finding_id}.",
    )


def verdict(
    finding: Finding, outcome: Verdict = Verdict.ACCEPTED, **extra: object
) -> JudgedFinding:
    return JudgedFinding(finding=finding, verdict=outcome, reason="Because.", **extra)  # type: ignore[arg-type]


LOWERED = candidate("c-1", "hw01-r1", Severity.CRITICAL)
REJECTED = candidate("c-2", "hw01-r2")
NOT_JUDGED = candidate("c-3", "hw01-r3")
VALIDATOR_ONLY = candidate("c-4", "hw01-r4")
REWORDED = candidate("c-5", "hw01-r5")
REQUIREMENTS = ("hw01-r1", "hw01-r2", "hw01-r3", "hw01-r4", "hw01-r5")


def reviewed_run() -> RepoRunResult:
    """ayala's repo run: a lowered candidate, a judge-rejected one, one not judged, one
    reworded, and a validator rejection that is in no result."""
    result = AssignmentResult(
        assignment_id="hw01",
        findings=(LOWERED, REJECTED, NOT_JUDGED, REWORDED),
        not_evaluated=(
            NotEvaluated(requirement_id="hw01-r6", reason=NotEvaluatedReason.AWAITING_REVIEWER),
        ),
    )
    return repo_run(RUN_ID, "ayala", (result,)).model_copy(
        update={
            "judged_findings": (
                rejected_judged_finding(VALIDATOR_ONLY, Rejection(validator="quote", reason="No.")),
                verdict(LOWERED, adjusted_severity=Severity.MINOR),
                verdict(REJECTED, Verdict.REJECTED),
                verdict(REWORDED, edited_message=JUDGE_TEXT),
            )
        }
    )


def developer_edit(repo_run_id: str) -> ReportEdit:
    return ReportEdit(
        edit_id="e-1",
        repo_run_id=repo_run_id,
        finding_id="c-1",
        action=EditAction.REWORD,
        after_message=DEVELOPER_TEXT,
        actor="dev",
        created_at=datetime(2026, 12, 24, 9, 0, tzinfo=UTC),
    )


@pytest.fixture
def storage(tmp_path: Path) -> Iterator[SqlStorage]:
    url = f"sqlite:///{(tmp_path / 'rails.db').as_posix()}"
    migrate(url)
    sql = SqlStorage(url)
    sql.runs.save(
        Run(
            run_id=RUN_ID,
            assignment_id="hw01",
            started_at=datetime(2026, 12, 24, 8, 0, tzinfo=UTC),
            status=RunStatus.COMPLETED,
            repo_runs=(reviewed_run(),),
        )
    )
    sql.report_edits.save(developer_edit(reviewed_run().repo_run_id))
    yield sql
    sql.close()


def read_back(storage: SqlStorage) -> RepoRunResult:
    (stored,) = storage.runs.get(RUN_ID).repo_runs
    return stored


def test_the_run_reads_back_with_its_findings_and_every_verdict(storage: SqlStorage) -> None:
    stored = read_back(storage)

    assert stored.assignment_results == reviewed_run().assignment_results
    assert stored.judged_findings == reviewed_run().judged_findings
    # The validator's rejection is in no result, and it still reads back with its finding.
    only_verdict = {item.finding.id for item in stored.judged_findings} - {
        finding.id for result in stored.assignment_results for finding in result.findings
    }
    assert only_verdict == {"c-4"}


def test_the_effective_view_is_the_same_after_the_round_trip(storage: SqlStorage) -> None:
    edits = storage.report_edits.list_for_repo_run(reviewed_run().repo_run_id)

    stored_view = effective_run(read_back(storage), edits)

    assert stored_view == effective_run(reviewed_run(), edits)
    (result,) = stored_view.assignment_results
    shown = {finding.id: finding for finding in result.findings}
    assert set(shown) == {"c-1", "c-5"}
    assert (shown["c-1"].severity, shown["c-1"].message_en) == (Severity.MINOR, DEVELOPER_TEXT)
    assert (shown["c-5"].severity, shown["c-5"].message_en) == (Severity.MAJOR, JUDGE_TEXT)
    assert {e.requirement_id: e.reason for e in result.not_evaluated} == {
        "hw01-r6": NotEvaluatedReason.AWAITING_REVIEWER,
    } | {"hw01-r3": NotEvaluatedReason.NOT_JUDGED}


def test_the_repo_report_shows_only_what_the_effective_view_shows(
    storage: SqlStorage, tmp_path: Path
) -> None:
    reports = ReportService(MarkdownReportWriter(tmp_path / "runs"), build_round_diff)
    stored = read_back(storage)
    edits = storage.report_edits.list_for_repo_run(stored.repo_run_id)

    path = reports.write_repo_report(RUN_ID, "hw01", stored, (), None, None, edits)

    text = path.read_text(encoding="utf-8")
    assert DEVELOPER_TEXT in text and JUDGE_TEXT in text
    for hidden in ("Message of c-2.", "Message of c-3.", "Message of c-4."):
        assert hidden not in text
    assert "Message of c-1." not in text  # the developer reworded it


def build_status(storage: SqlStorage) -> StatusReport:
    return StatusService(
        storage.runs, storage.proposals, FakeStatusWriter(), FakeClock(), storage.report_edits
    ).build(ROSTER, CATALOG)


def test_the_status_cells_and_the_candidate_columns_read_the_stored_view(
    storage: SqlStorage,
) -> None:
    row = build_status(storage).rows[0]

    cell = next(c for c in row.cells if c.assignment_id == "hw01")
    # c-1 is minor and c-5 is major; c-3 (not judged) is not evaluated; c-2 and c-4 are gone.
    assert (cell.critical, cell.major, cell.minor, cell.not_evaluated) == (0, 1, 1, 2)
    assert (row.candidates_removed, row.candidates_not_judged) == (2, 1)


def test_the_judge_diff_of_the_stored_run_is_the_diff_of_the_run_that_was_saved(
    storage: SqlStorage,
) -> None:
    stored_diff = build_round_diff(RUN_ID, storage.runs.get(RUN_ID).repo_runs)

    assert stored_diff == build_round_diff(RUN_ID, (reviewed_run(),))
    totals = stored_diff.totals
    assert (
        totals.candidates,
        totals.rejected_by_validator,
        totals.rejected_by_judge,
        totals.not_judged,
    ) == (5, 1, 1, 1)


def test_the_judge_diff_is_written_from_the_stored_run(storage: SqlStorage, tmp_path: Path) -> None:
    reports = ReportService(MarkdownReportWriter(tmp_path / "runs"), build_round_diff)

    path = reports.write_judge_diff(
        RUN_ID,
        storage.runs.get(RUN_ID).repo_runs,
        (
            Assignment(
                id="hw01",
                order=1,
                title="Users",
                requirements=tuple(
                    builders.requirement(id=r, title=f"Title of {r}") for r in REQUIREMENTS
                ),
            ),
        ),
    )

    assert path is not None and path.name == "judge_diff.md"
    assert "Title of hw01-r1" in path.read_text(encoding="utf-8")
