"""The round's files list the whole roster, each repo with its round status (made-up data)."""

import csv
import io
from datetime import UTC, datetime
from pathlib import Path

from hw_checker.domain import (
    AssignmentResult,
    NotEvaluated,
    NotEvaluatedReason,
    RepoRunResult,
    RepoRunStatus,
    RepoSummary,
    RosterEntry,
    RosterStatus,
    RunStatus,
    RunSummary,
)
from hw_checker.ports.reporting import RoundReport
from hw_checker.reporting.writer import COUNTS_COLUMNS, LEGACY_COUNTS_COLUMNS, MarkdownReportWriter
from tests.unit.reporting import reports_data as data

OWNERS = ("ayala", "bracha", "chaya", "dalia", "edna")
RUN = "20261029-090000-abc123"


def entry(owner: str, in_run: bool, partner: str | None = None) -> RosterEntry:
    return RosterEntry(
        repo=data.repo(f"{owner.title()} Testman", owner), partner=partner, in_run=in_run
    )


def line(owner: str, status: RepoRunStatus = RepoRunStatus.DONE, **fields: object) -> RepoSummary:
    return RepoSummary(
        repo_id=f"{owner}__webapi",
        status=status,
        report_path=Path(f"{owner}__webapi.md"),
        **fields,  # type: ignore[arg-type]
    )


def report(entries: tuple[RosterEntry, ...], lines: tuple[RepoSummary, ...]) -> RoundReport:
    selected = tuple(item.repo for item in entries if item.in_run)
    return RoundReport(
        summary=RunSummary(
            run_id=RUN,
            assignment_id="hw05",
            status=RunStatus.COMPLETED,
            started_at=datetime(2026, 10, 29, 9, 0, tzinfo=UTC),
            repos=lines,
            roster=entries,
        ),
        repos=selected,
        partners={},
    )


def five(in_run: tuple[str, ...] = ("bracha", "dalia")) -> tuple[RosterEntry, ...]:
    return tuple(entry(owner, owner in in_run) for owner in OWNERS)


def write(tmp_path: Path, round_report: RoundReport) -> tuple[list[str], list[list[str]], str]:
    files = MarkdownReportWriter(tmp_path).write_round_report(round_report)
    text = files.round_report.read_text(encoding="utf-8")
    raw = files.counts_file.read_bytes().decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(raw)))
    table = [row for row in text.splitlines() if row.startswith("| ") and "webapi" in row]
    return table, rows, text


def test_all_five_roster_repos_are_listed_in_roster_order(tmp_path: Path) -> None:
    lines = (line("bracha", critical=1), line("dalia"))

    table, rows, _ = write(tmp_path, report(five(), lines))

    assert [row.split(" | ")[0] for row in table] == [
        f"| {owner.title()} Testman" for owner in OWNERS
    ]
    assert [row[2] for row in rows[1:]] == [f"https://github.com/{o}/webapi" for o in OWNERS]
    assert [row[-1] for row in rows[1:]] == [
        "not_in_run",
        "checked",
        "not_in_run",
        "checked",
        "not_in_run",
    ]


def test_not_in_run_rows_have_empty_columns_and_the_fixed_wording(tmp_path: Path) -> None:
    table, rows, _ = write(tmp_path, report(five(), (line("bracha"), line("dalia"))))

    assert "| Not in this run | - | - | - | - | - | - |" in table[0]
    assert rows[1][3:] == ["", "", "", "", "", "", "not_in_run"]


def test_a_repo_whose_task_is_not_applicable_is_not_started(tmp_path: Path) -> None:
    lines = (line("bracha", task_started=False), line("dalia", major=2))

    table, rows, _ = write(tmp_path, report(five(), lines))

    assert "| Task not started | done | - | - | - | - | [report](bracha__webapi.md) |" in table[1]
    assert rows[2][-1] == "not_started"
    assert rows[2][4:8] == ["", "", "", ""]
    assert "| Checked | done | 0 | 2 | 0 | 0 |" in table[3]


def test_the_counts_line_and_the_csv_column(tmp_path: Path) -> None:
    lines = (line("bracha", task_started=False), line("dalia"))

    _, rows, text = write(tmp_path, report(five(), lines))

    assert "- Roster: 1 checked, 1 not started, 3 not in this run, 0 errors\n" in text
    assert tuple(rows[0]) == COUNTS_COLUMNS
    assert COUNTS_COLUMNS[-1] == "round_status"
    assert COUNTS_COLUMNS[:-1] == LEGACY_COUNTS_COLUMNS


def test_an_error_row_keeps_todays_wording(tmp_path: Path) -> None:
    lines = (line("bracha", RepoRunStatus.FAILED, critical=1), line("dalia"))

    table, rows, text = write(tmp_path, report(five(), lines))

    assert "| Error | failed | 1 | 0 | 0 | 0 |" in table[1]
    assert rows[2][-1] == "error"
    assert "1 errors" in text


def test_a_selected_repo_without_a_saved_result_is_an_error(tmp_path: Path) -> None:
    table, _, _ = write(tmp_path, report(five(), (line("dalia"),)))

    assert "| Error | not saved | - | - | - | - | not written |" in table[1]


def test_a_full_round_has_no_not_in_run_row(tmp_path: Path) -> None:
    entries = five(OWNERS)

    table, rows, text = write(tmp_path, report(entries, tuple(line(o) for o in OWNERS)))

    assert all("Not in this run" not in row for row in table)
    assert {row[-1] for row in rows[1:]} == {"checked"}
    assert "0 not in this run" in text


def test_a_summary_without_roster_data_renders_as_before(tmp_path: Path) -> None:
    old = data.round_report(tmp_path / "reports")

    table, rows, text = write(tmp_path, old)

    assert "Round status" not in text and "- Roster:" not in text
    assert tuple(rows[0]) == LEGACY_COUNTS_COLUMNS
    assert "| failed | 1 | 1 | 1 | 2 | [report](noa__webapi.md) |" in table[1]
    assert len(rows[1]) == len(LEGACY_COUNTS_COLUMNS)


def test_a_partner_pair_keeps_its_partner_in_the_table(tmp_path: Path) -> None:
    entries = (entry("ayala", True, partner="Yael Testberg"), entry("bracha", False))

    _, rows, _ = write(tmp_path, report(entries, (line("ayala"),)))

    assert rows[1][1] == "Yael Testberg"
    assert rows[2][1] == ""


def test_old_summary_data_still_loads() -> None:
    old = RunSummary.model_validate(
        {"run_id": RUN, "assignment_id": "hw01", "status": "completed", "repos": []}
    )

    assert old.roster == () and old.roster_rows == ()


def test_the_summary_marks_the_task_as_not_started_from_the_round_assignment() -> None:
    def result(assignment_id: str, reason: NotEvaluatedReason) -> AssignmentResult:
        return AssignmentResult(
            assignment_id=assignment_id,
            not_evaluated=(NotEvaluated(requirement_id=f"{assignment_id}-x", reason=reason),),
        )

    skipped = NotEvaluatedReason.ASSIGNMENT_NOT_APPLICABLE
    other = RepoRunResult(
        repo_run_id="r1",
        repo=data.repo("Ayala Testman", "ayala"),
        status=RepoRunStatus.DONE,
        assignment_results=(
            result("hw02", skipped),
            result("hw05", NotEvaluatedReason.BUILD_FAILED),
        ),
    )
    not_started = other.model_copy(update={"assignment_results": (result("hw05", skipped),)})

    assert (
        RepoSummary.from_repo_run(other, assignment_id="hw05").roster_status is RosterStatus.CHECKED
    )
    assert (
        RepoSummary.from_repo_run(not_started, assignment_id="hw05").roster_status
        is RosterStatus.NOT_STARTED
    )
