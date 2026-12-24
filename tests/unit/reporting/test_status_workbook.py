"""The status workbook file: sheets, headers, wording and a safe replace (made-up data)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from openpyxl import load_workbook

from hw_checker.domain import (
    AssignmentCell,
    AssignmentStatus,
    StatusAssignment,
    StatusReport,
    StatusRow,
)
from hw_checker.domain.errors import StorageError
from hw_checker.reporting.status_wording import COLUMN_MEANING
from hw_checker.reporting.status_workbook import XlsxStatusWriter

ASSIGNMENTS = (
    StatusAssignment(assignment_id="hw01", name="HW1", title="Users API", next_name="HW2"),
    StatusAssignment(assignment_id="hw02", name="HW2", title="Layers", next_name=None),
)


def cells(first: AssignmentStatus, second: AssignmentStatus) -> tuple[AssignmentCell, ...]:
    return (
        AssignmentCell(
            assignment_id="hw01", status=first, critical=0, major=2, minor=1, not_evaluated=3
        )
        if first is AssignmentStatus.DONE
        else AssignmentCell(assignment_id="hw01", status=first),
        AssignmentCell(assignment_id="hw02", status=second),
    )


def report() -> StatusReport:
    return StatusReport(
        assignments=ASSIGNMENTS,
        rows=(
            StatusRow(
                student="Ayala Test",
                partner="Bracha Test",
                repo_url="https://github.com/ayala/api",
                cells=cells(AssignmentStatus.DONE, AssignmentStatus.NOT_STARTED),
                last_run_id="run-1",
                last_run_at=datetime(2026, 11, 3, 9, 30, tzinfo=UTC),
                review_pr_url="https://github.com/ayala/api/pull/2",
            ),
            StatusRow(
                student="Chaya Test",
                repo_url="https://github.com/chaya/api",
                cells=cells(AssignmentStatus.MOVED_ON, AssignmentStatus.MOVED_ON),
            ),
        ),
    )


def rows_of(path: Path, sheet: str) -> list[list[object]]:
    workbook = load_workbook(path)
    return [
        ["" if v is None else v for v in row] for row in workbook[sheet].iter_rows(values_only=True)
    ]


def test_the_sheets_come_in_order(tmp_path: Path) -> None:
    path = tmp_path / "status" / "hw-status.xlsx"

    XlsxStatusWriter(path).write(report())

    assert load_workbook(path).sheetnames == ["Status", "Not started", "Assignments", "How to read"]


def test_the_status_sheet_has_a_row_per_repo_in_order(tmp_path: Path) -> None:
    path = tmp_path / "hw-status.xlsx"

    XlsxStatusWriter(path).write(report())

    header, first, second = rows_of(path, "Status")
    assert header[:3] == ["Student", "Partner", "Repo URL"]
    assert header[3:8] == [
        "HW1 status",
        "HW1 critical",
        "HW1 major",
        "HW1 minor",
        "HW1 not evaluated",
    ]
    assert header[-3:] == ["Last run", "Last run date", "Review PR"]
    assert first[:9] == [
        "Ayala Test",
        "Bracha Test",
        "https://github.com/ayala/api",
        "Done",
        0,
        2,
        1,
        3,
        "Not started",
    ]
    assert first[-3:] == ["run-1", "2026-11-03 09:30", "https://github.com/ayala/api/pull/2"]
    assert second[3] == "Moved on to HW2" and second[8] == "Moved on"


def test_the_not_started_sheet_lists_assignment_student_and_repo(tmp_path: Path) -> None:
    path = tmp_path / "hw-status.xlsx"

    XlsxStatusWriter(path).write(report())

    assert rows_of(path, "Not started") == [
        ["Assignment", "Student", "Repo URL"],
        ["HW2", "Ayala Test", "https://github.com/ayala/api"],
    ]


def test_the_assignments_and_how_to_read_sheets(tmp_path: Path) -> None:
    path = tmp_path / "hw-status.xlsx"

    XlsxStatusWriter(path).write(report())

    assert rows_of(path, "Assignments") == [
        ["Id", "Title"],
        ["hw01", "Users API"],
        ["hw02", "Layers"],
    ]
    meanings = rows_of(path, "How to read")
    assert meanings[0] == ["Status", "Meaning"]
    assert len(meanings) == 1 + len(AssignmentStatus) + len(COLUMN_MEANING)
    assert ["Not checked yet", "The repo is in no stored round for this assignment."] in meanings


def test_the_file_is_replaced_whole_and_no_temp_file_is_left(tmp_path: Path) -> None:
    path = tmp_path / "hw-status.xlsx"
    writer = XlsxStatusWriter(path)
    writer.write(report())

    writer.write(report().model_copy(update={"rows": report().rows[:1]}))

    assert len(rows_of(path, "Status")) == 2
    assert [item.name for item in tmp_path.iterdir()] == ["hw-status.xlsx"]


def test_an_unwritable_path_is_a_storage_error(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="utf-8")

    with pytest.raises(StorageError, match="status workbook"):
        XlsxStatusWriter(blocker / "hw-status.xlsx").write(report())


def test_a_target_that_cannot_be_replaced_keeps_the_old_file(tmp_path: Path) -> None:
    folder_in_the_way = tmp_path / "hw-status.xlsx"
    folder_in_the_way.mkdir()

    with pytest.raises(StorageError):
        XlsxStatusWriter(folder_in_the_way).write(report())

    assert folder_in_the_way.is_dir()
    assert [item.name for item in tmp_path.iterdir()] == ["hw-status.xlsx"]


def test_the_candidate_columns_come_before_the_last_run_columns(tmp_path: Path) -> None:
    path = tmp_path / "hw-status.xlsx"
    base = report()
    rows = (
        base.rows[0].model_copy(update={"candidates_removed": 3, "candidates_not_judged": 0}),
        base.rows[1],
    )

    XlsxStatusWriter(path).write(base.model_copy(update={"rows": rows}))

    header, first, second = rows_of(path, "Status")
    assert header[-5:] == [
        "Candidates removed",
        "Candidates not judged",
        "Last run",
        "Last run date",
        "Review PR",
    ]
    assert first[-5:-3] == [3, 0]
    assert second[-5:-3] == ["", ""]


def test_how_to_read_explains_the_candidate_columns(tmp_path: Path) -> None:
    path = tmp_path / "hw-status.xlsx"

    XlsxStatusWriter(path).write(report())

    meanings = {str(row[0]): str(row[1]) for row in rows_of(path, "How to read")[1:]}
    assert "rejected" in meanings["Candidates removed"]
    assert "could not check" in meanings["Candidates not judged"]
