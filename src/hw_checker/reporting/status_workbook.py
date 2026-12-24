"""XlsxStatusWriter: the status workbook as an `.xlsx` file, replaced whole on each update."""

import contextlib
import os
import tempfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from hw_checker.domain import AssignmentCell, AssignmentStatus, StatusAssignment, StatusReport
from hw_checker.domain.errors import StorageError
from hw_checker.reporting.status_wording import (
    ASSIGNMENTS_HEADERS,
    COLUMN_MEANING,
    HOW_TO_READ_HEADERS,
    MOVED_ON_LAST,
    NOT_STARTED_HEADERS,
    SHEET_ASSIGNMENTS,
    SHEET_HOW_TO_READ,
    SHEET_NOT_STARTED,
    SHEET_STATUS,
    STATUS_CANDIDATE_HEADERS,
    STATUS_COUNT_HEADERS,
    STATUS_FIXED_HEADERS,
    STATUS_LAST_HEADERS,
    STATUS_MEANING,
    STATUS_TEXT,
)

DATE_FORMAT = "%Y-%m-%d %H:%M"
TEMP_SUFFIX = ".tmp"


class XlsxStatusWriter:
    """`StatusWriter` that writes the workbook next to its final place and replaces the
    file in one step, so a reader never sees half a file."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def write(self, report: StatusReport) -> None:
        """Write the four sheets and replace the workbook.

        Raises:
            StorageError: the file cannot be written or replaced.
        """
        workbook = _workbook(report)
        temp: Path | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(
                prefix=f"{self._path.stem}-", suffix=TEMP_SUFFIX, dir=self._path.parent
            )
            os.close(handle)
            temp = Path(name)
            workbook.save(temp)
            os.replace(temp, self._path)
        except OSError as error:
            if temp is not None:
                with contextlib.suppress(OSError):
                    temp.unlink()
            raise StorageError(f"Cannot write the status workbook {self._path}: {error}") from error


def _workbook(report: StatusReport) -> Workbook:
    workbook = Workbook()
    status = workbook.active
    assert status is not None
    status.title = SHEET_STATUS
    _fill_status(status, report)
    _fill_not_started(workbook.create_sheet(SHEET_NOT_STARTED), report)
    _fill_assignments(workbook.create_sheet(SHEET_ASSIGNMENTS), report)
    _fill_how_to_read(workbook.create_sheet(SHEET_HOW_TO_READ))
    return workbook


def _fill_status(sheet: Worksheet, report: StatusReport) -> None:
    headers = list(STATUS_FIXED_HEADERS)
    for item in report.assignments:
        headers.append(f"{item.name} status")
        headers.extend(f"{item.name} {name.lower()}" for name in STATUS_COUNT_HEADERS)
    headers.extend(STATUS_CANDIDATE_HEADERS)
    headers.extend(STATUS_LAST_HEADERS)
    sheet.append(headers)
    by_id = {item.assignment_id: item for item in report.assignments}
    for row in report.rows:
        values: list[object] = [row.student, row.partner or "", row.repo_url]
        for cell in row.cells:
            values.extend(_cell_values(cell, by_id[cell.assignment_id]))
        values.extend(
            [
                "" if row.candidates_removed is None else row.candidates_removed,
                "" if row.candidates_not_judged is None else row.candidates_not_judged,
                row.last_run_id or "",
                row.last_run_at.strftime(DATE_FORMAT) if row.last_run_at else "",
                row.review_pr_url or "",
            ]
        )
        sheet.append(values)
    sheet.freeze_panes = "D2"


def _cell_values(cell: AssignmentCell, assignment: StatusAssignment) -> list[object]:
    counts = [cell.critical, cell.major, cell.minor, cell.not_evaluated]
    return [_status_text(cell.status, assignment), *("" if n is None else n for n in counts)]


def _status_text(status: AssignmentStatus, assignment: StatusAssignment) -> str:
    if status is AssignmentStatus.MOVED_ON and assignment.next_name is None:
        return MOVED_ON_LAST
    return STATUS_TEXT[status].format(next=assignment.next_name)


def _fill_not_started(sheet: Worksheet, report: StatusReport) -> None:
    sheet.append(list(NOT_STARTED_HEADERS))
    for item in report.not_started:
        sheet.append([item.assignment_name, item.student, item.repo_url])


def _fill_assignments(sheet: Worksheet, report: StatusReport) -> None:
    sheet.append(list(ASSIGNMENTS_HEADERS))
    for item in report.assignments:
        sheet.append([item.assignment_id, item.title])


def _fill_how_to_read(sheet: Worksheet) -> None:
    sheet.append(list(HOW_TO_READ_HEADERS))
    for status, meaning in STATUS_MEANING.items():
        sheet.append([STATUS_TEXT[status].replace("{next}", "<next assignment>"), meaning])
    for column, meaning in COLUMN_MEANING.items():
        sheet.append([column, meaning])
