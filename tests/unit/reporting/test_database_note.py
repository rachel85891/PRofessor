"""What the reports say about the run's database (stage HW05-DB-4); all data invented."""

from pathlib import Path

import pytest

from hw_checker.domain import (
    AssignmentResult,
    DatabaseLocation,
    DatabaseUnresolvedReason,
    DatabaseUse,
    DatabaseUseStatus,
    ExecutionResult,
    NotEvaluated,
    NotEvaluatedReason,
    RepoSummary,
    SchemaOutcome,
    StepStatus,
    UnresolvedDatabaseUse,
)
from hw_checker.domain.database_report import NO_MARKER
from hw_checker.domain.run import RepoRunStatus
from hw_checker.ports.reporting import RepoReport, RoundReport
from hw_checker.reporting.wording import NOT_EVALUATED_REASONS
from hw_checker.reporting.writer import MarkdownReportWriter
from tests.unit.reporting import reports_data as data

SECRET = "Server=tcp:secret-host;Password=hunter2-made-up"  # pragma: allowlist secret


def used(
    outcome: SchemaOutcome = SchemaOutcome.NOT_ATTEMPTED,
    failure: str | None = None,
    names: tuple[str, ...] = ("DefaultConnection",),
    unresolved: tuple[UnresolvedDatabaseUse, ...] = (),
) -> DatabaseUse:
    return DatabaseUse(
        status=DatabaseUseStatus.USED,
        connection_names=names,
        rewritten_literals=(DatabaseLocation(file_path=f"{SECRET}.cs", line=7),),
        unresolved=unresolved,
        schema_outcome=outcome,
        schema_failure=failure,
    )


def repo_report(
    use: DatabaseUse | None,
    not_evaluated: tuple[NotEvaluated, ...] = (),
) -> RepoReport:
    report = data.clean_report()
    execution = ExecutionResult(
        build_status=StepStatus.SUCCEEDED,
        run_status=StepStatus.SUCCEEDED,
        target_framework="net9.0",
        database_use=use,
    )
    repo_run = report.repo_run.model_copy(
        update={
            "execution": execution,
            "assignment_results": (
                AssignmentResult(assignment_id="hw01", not_evaluated=not_evaluated),
            ),
        }
    )
    return report.model_copy(update={"repo_run": repo_run})


def write(tmp_path: Path, report: RepoReport) -> str:
    path = MarkdownReportWriter(tmp_path).write_repo_report(report)
    return path.read_text(encoding="utf-8")


def database_section(text: str) -> list[str]:
    """The lines of the "Database" section, without the heading."""
    lines = text.splitlines()
    start = lines.index("## Database") + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return [line for line in lines[start:end] if line]


@pytest.mark.parametrize(
    ("status", "words"),
    [
        (DatabaseUseStatus.NOT_USED_NO_DATABASE, "nothing in the repo uses one"),
        (DatabaseUseStatus.NOT_USED_OTHER_PROVIDER, "the repo uses another provider"),
    ],
)
def test_a_repo_without_sql_server_gets_its_status_only(
    tmp_path: Path, status: DatabaseUseStatus, words: str
) -> None:
    text = write(tmp_path, repo_report(DatabaseUse(status=status)))

    section = database_section(text)
    assert len(section) == 1
    assert section[0].startswith("- Status: ") and words in section[0]


def test_a_used_database_says_what_was_given_and_rewritten(tmp_path: Path) -> None:
    use = used(SchemaOutcome.CREATED, names=("DefaultConnection", "Reporting"))

    section = database_section(write(tmp_path, repo_report(use)))

    assert section == [
        "- Status: the checker created a database for this run and gave it to the app",
        "- Connections given to the app by environment: 2",
        "- Connection strings replaced in the checker's copy: 1",
        "- Tables: created from the student's model",
    ]


@pytest.mark.parametrize(
    ("use", "tables"),
    [
        (used(SchemaOutcome.CREATED), "created from the student's model"),
        (used(SchemaOutcome.MIGRATED), "created by applying the student's migrations"),
        (used(SchemaOutcome.NO_CONTEXT), "none created: the repo has no database context"),
        (
            used(SchemaOutcome.FAILED, "SqlException"),
            "could not be created (exception type: SqlException)",
        ),
        (
            used(SchemaOutcome.FAILED, NO_MARKER),
            "unknown: the app gave no answer to the tables step",
        ),
        (
            used(SchemaOutcome.NOT_ATTEMPTED),
            "not attempted: the run stopped before the app started",
        ),
    ],
)
def test_each_schema_outcome_has_its_words(tmp_path: Path, use: DatabaseUse, tables: str) -> None:
    section = database_section(write(tmp_path, repo_report(use)))

    assert section[-1] == f"- Tables: {tables}"


def test_unresolved_places_are_counted_by_reason(tmp_path: Path) -> None:
    use = used(
        SchemaOutcome.CREATED,
        unresolved=(
            UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.BUILT_LITERAL, count=2),
            UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.NAME_NOT_USABLE, count=1),
            UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.NAME_NOT_READ, count=3),
        ),
    )

    section = database_section(write(tmp_path, repo_report(use)))

    assert (
        "- Places that could not be given the connection: 6 (2 connection string built at "
        "run time, 1 connection name that cannot be a variable's name, 3 connection name "
        "not written as a string literal)"
    ) in section


def test_no_line_on_unresolved_places_when_there_are_none(tmp_path: Path) -> None:
    section = database_section(write(tmp_path, repo_report(used(SchemaOutcome.CREATED))))

    assert not any("could not be given" in line for line in section)


def test_a_failure_without_a_recorded_type_says_so(tmp_path: Path) -> None:
    use = used(SchemaOutcome.FAILED).model_copy(update={"schema_failure": None})

    section = database_section(write(tmp_path, repo_report(use)))

    assert section[-1].endswith("(exception type: not recorded)")


@pytest.mark.parametrize("use", [None, DatabaseUse(status=DatabaseUseStatus.OFF)])
def test_nothing_is_shown_when_nothing_happened(tmp_path: Path, use: DatabaseUse | None) -> None:
    text = write(tmp_path, repo_report(use))

    assert "Database" not in text
    assert text.endswith("Nothing to report: every checked requirement passed.\n")


def test_the_note_comes_after_build_and_run_and_before_the_assignments(tmp_path: Path) -> None:
    text = write(tmp_path, repo_report(used(SchemaOutcome.CREATED)))

    assert text.index("## Build and run") < text.index("## Database") < text.index("## Assignments")


def database_unavailable() -> tuple[NotEvaluated, ...]:
    return (
        NotEvaluated(
            requirement_id="hw01-create",
            reason=NotEvaluatedReason.DATABASE_UNAVAILABLE,
            detail="SQL Server",
        ),
        NotEvaluated(requirement_id="hw01-login", reason=NotEvaluatedReason.RUN_NOT_HEALTHY),
    )


def not_evaluated_lines(text: str) -> dict[str, str]:
    return {line.split("**")[1]: line for line in text.splitlines() if line.startswith("- **hw01-")}


def test_a_requirement_not_evaluated_for_the_database_says_what_the_checker_did(
    tmp_path: Path,
) -> None:
    use = used(SchemaOutcome.FAILED, "SqlException")

    lines = not_evaluated_lines(write(tmp_path, repo_report(use, database_unavailable())))

    assert NOT_EVALUATED_REASONS[NotEvaluatedReason.DATABASE_UNAVAILABLE] in lines["hw01-create"]
    assert lines["hw01-create"].endswith(
        "Database: the checker created a database for this run and gave it to the app; "
        "tables: could not be created (exception type: SqlException)."
    )


def test_only_the_database_reason_carries_the_database_sentence(tmp_path: Path) -> None:
    lines = not_evaluated_lines(
        write(tmp_path, repo_report(used(SchemaOutcome.CREATED), database_unavailable()))
    )

    assert "Database:" not in lines["hw01-login"]


@pytest.mark.parametrize(
    ("use", "ending"),
    [
        (
            DatabaseUse(status=DatabaseUseStatus.OFF),
            "Database: databases are switched off in the checker's settings.",
        ),
        (
            DatabaseUse(status=DatabaseUseStatus.NOT_USED_OTHER_PROVIDER),
            "Database: the checker created no SQL Server database: the repo uses another provider.",
        ),
        (
            used(SchemaOutcome.FAILED, NO_MARKER),
            "tables: unknown: the app gave no answer to the tables step.",
        ),
        (
            used(SchemaOutcome.NOT_ATTEMPTED),
            "tables: not attempted: the run stopped before the app started.",
        ),
    ],
)
def test_the_database_sentence_covers_every_status(
    tmp_path: Path, use: DatabaseUse, ending: str
) -> None:
    lines = not_evaluated_lines(write(tmp_path, repo_report(use, database_unavailable())))

    assert lines["hw01-create"].endswith(ending)


def test_a_database_unavailable_entry_without_a_recorded_use_reads_as_before(
    tmp_path: Path,
) -> None:
    lines = not_evaluated_lines(write(tmp_path, repo_report(None, database_unavailable())))

    assert lines["hw01-create"].endswith(
        NOT_EVALUATED_REASONS[NotEvaluatedReason.DATABASE_UNAVAILABLE]
    )


def round_report(tmp_path: Path, uses: list[DatabaseUse | None]) -> RoundReport:
    base = data.round_report(tmp_path / "reports")
    lines = tuple(
        RepoSummary(repo_id=f"repo{index}__webapi", status=RepoRunStatus.DONE, database_use=use)
        for index, use in enumerate(uses)
    )
    return base.model_copy(update={"summary": base.summary.model_copy(update={"repos": lines})})


def write_round(tmp_path: Path, report: RoundReport) -> str:
    files = MarkdownReportWriter(tmp_path).write_round_report(report)
    return files.round_report.read_text(encoding="utf-8")


def test_the_round_report_counts_the_databases(tmp_path: Path) -> None:
    uses: list[DatabaseUse | None] = [
        used(SchemaOutcome.CREATED),
        used(SchemaOutcome.CREATED),
        used(SchemaOutcome.MIGRATED),
        used(SchemaOutcome.NO_CONTEXT),
        used(
            SchemaOutcome.FAILED,
            "SqlException",
            unresolved=(
                UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.BUILT_LITERAL, count=2),
            ),
        ),
        used(
            SchemaOutcome.FAILED,
            NO_MARKER,
            unresolved=(
                UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.NAME_NOT_READ, count=1),
            ),
        ),
        used(SchemaOutcome.NOT_ATTEMPTED),
        DatabaseUse(status=DatabaseUseStatus.NOT_USED_NO_DATABASE),
        None,
    ]

    text = write_round(tmp_path, round_report(tmp_path, uses))

    assert (
        "- Databases: 7 repos had a database; tables: 2 created, 1 migrated, 1 with no "
        "context, 1 failed, 1 unknown, 1 not attempted; 3 places could not be given the "
        "connection\n"
    ) in text


def test_the_round_report_has_no_database_line_when_no_repo_had_one(tmp_path: Path) -> None:
    uses: list[DatabaseUse | None] = [
        None,
        DatabaseUse(status=DatabaseUseStatus.OFF),
        DatabaseUse(status=DatabaseUseStatus.NOT_USED_OTHER_PROVIDER),
    ]

    text = write_round(tmp_path, round_report(tmp_path, uses))

    assert "Databases" not in text


def test_the_round_report_names_no_repo_in_its_database_line(tmp_path: Path) -> None:
    text = write_round(tmp_path, round_report(tmp_path, [used(SchemaOutcome.CREATED)]))

    line = next(item for item in text.splitlines() if item.startswith("- Databases:"))
    assert "repo0" not in line and "webapi" not in line


def test_a_stored_round_without_database_fields_reports_as_before(tmp_path: Path) -> None:
    report = data.round_report(tmp_path / "reports")

    text = write_round(tmp_path, report)

    assert "Databases" not in text


def test_no_secret_looking_text_reaches_any_output(tmp_path: Path) -> None:
    use = used(
        SchemaOutcome.FAILED,
        "SqlException",
        names=(SECRET,),
        unresolved=(UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.BUILT_LITERAL, count=1),),
    )
    report = repo_report(use, database_unavailable())
    texts = [
        write(tmp_path, report),
        write_round(tmp_path, round_report(tmp_path, [use])),
    ]

    for text in texts:
        assert "hunter2" not in text
        assert "secret-host" not in text
        assert "Password" not in text


def test_a_requirement_not_evaluated_for_the_schema_does_not_blame_the_students_computer(
    tmp_path: Path,
) -> None:
    use = used(SchemaOutcome.FAILED, "SqlException")
    entries = (
        NotEvaluated(
            requirement_id="hw01-create",
            reason=NotEvaluatedReason.DATABASE_UNAVAILABLE,
            detail="tables: failed (SqlException)",
        ),
    )

    line = not_evaluated_lines(write(tmp_path, repo_report(use, entries)))["hw01-create"]

    assert "student's own computer" not in line
    assert "could not create the database tables" in line
    assert line.endswith("tables: could not be created (exception type: SqlException).")
