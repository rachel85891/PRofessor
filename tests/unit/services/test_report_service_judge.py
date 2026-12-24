"""The report service's judge diff and the effective view of the repo report (made-up data)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from hw_checker.domain import Assignment, EditAction, NotEvaluatedReason, ReportEdit, Severity
from hw_checker.domain.errors import ReviewError
from hw_checker.judge.diff import build_round_diff
from hw_checker.services.reports import ReportService
from tests.fakes.reporting import FakeReportWriter
from tests.unit.domain import builders
from tests.unit.reporting import judge_diff_data as judged_data
from tests.unit.reporting import reports_data as data

ASSIGNMENTS = (
    Assignment(
        id="hw01",
        order=1,
        title="Users API",
        requirements=tuple(
            builders.requirement(id=requirement_id, title=title)
            for requirement_id, title in judged_data.TITLES.items()
        ),
    ),
)


def edit(action: EditAction, finding_id: str, **extra: object) -> ReportEdit:
    return ReportEdit(
        edit_id="e-1",
        repo_run_id=f"{data.RUN_ID}/dana__webapi",
        finding_id=finding_id,
        action=action,
        actor="dev",
        created_at=datetime(2026, 12, 24, 9, 0, tzinfo=UTC),
        **extra,  # type: ignore[arg-type]
    )


def test_the_judge_diff_is_written_with_the_requirement_titles() -> None:
    writer = FakeReportWriter()

    path = ReportService(writer, build_round_diff).write_judge_diff(
        data.RUN_ID, [judged_data.reviewed_repo_run()], ASSIGNMENTS
    )

    assert path == Path("reports", data.RUN_ID, "judge_diff.md")
    assert writer.judge_diffs[data.RUN_ID].requirement_titles == judged_data.TITLES
    assert writer.judge_diffs[data.RUN_ID].totals.candidates == 6


def test_nothing_is_written_when_no_repo_has_a_candidate() -> None:
    writer = FakeReportWriter()

    path = ReportService(writer, build_round_diff).write_judge_diff(
        data.RUN_ID, [data.clean_report().repo_run], ASSIGNMENTS
    )

    assert path is None
    assert writer.judge_diffs == {}


def test_nothing_is_written_when_no_diff_builder_was_given() -> None:
    writer = FakeReportWriter()

    path = ReportService(writer).write_judge_diff(data.RUN_ID, [judged_data.reviewed_repo_run()])

    assert path is None
    assert writer.judge_diffs == {}


def written_findings(writer: FakeReportWriter) -> dict[str, Severity]:
    [report] = writer.repo_reports
    return {
        finding.id: finding.severity
        for result in report.repo_run.assignment_results
        for finding in result.findings
    }


def test_the_repo_report_gets_the_effective_run() -> None:
    writer = FakeReportWriter()

    ReportService(writer).write_repo_report(
        data.RUN_ID, "hw01", judged_data.reviewed_repo_run(), ASSIGNMENTS
    )

    [report] = writer.repo_reports
    assert written_findings(writer) == {
        "d-1": Severity.MAJOR,
        "c-1": Severity.MAJOR,
        "c-2": Severity.MINOR,
        "c-3": Severity.MINOR,
    }
    reasons = {
        entry.requirement_id: entry.reason
        for result in report.repo_run.assignment_results
        for entry in result.not_evaluated
    }
    assert reasons["hw01-async"] is NotEvaluatedReason.NOT_JUDGED
    assert reasons["hw01-login"] is NotEvaluatedReason.AWAITING_REVIEWER


def test_the_repo_report_applies_the_edits() -> None:
    writer = FakeReportWriter()

    ReportService(writer).write_repo_report(
        data.RUN_ID,
        "hw01",
        judged_data.reviewed_repo_run(),
        ASSIGNMENTS,
        edits=[
            edit(EditAction.REMOVE, "c-1"),
            edit(EditAction.RESTORE, "c-4").model_copy(update={"edit_id": "e-2"}),
        ],
    )

    assert written_findings(writer)["c-4"] is Severity.MAJOR
    assert "c-1" not in written_findings(writer)


def test_a_bad_edit_raises_review_error_and_writes_nothing() -> None:
    writer = FakeReportWriter()

    with pytest.raises(ReviewError):
        ReportService(writer).write_repo_report(
            data.RUN_ID,
            "hw01",
            judged_data.reviewed_repo_run(),
            ASSIGNMENTS,
            edits=[edit(EditAction.REMOVE, "no-such-finding")],
        )

    assert writer.repo_reports == []
