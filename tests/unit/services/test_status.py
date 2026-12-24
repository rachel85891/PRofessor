"""The status service builds each roster repo's standing from the stored runs (made-up data)."""

from datetime import UTC, datetime

import pytest

from hw_checker.domain import (
    Assignment,
    AssignmentResult,
    AssignmentStatus,
    CheckCondition,
    FindingSource,
    NotEvaluated,
    NotEvaluatedReason,
    PublishOutcome,
    PublishRecord,
    RepoRunResult,
    RepoRunStatus,
    RosterEntry,
    Run,
    RunStatus,
    Severity,
    StatusReport,
)
from hw_checker.services.status import StatusService
from tests.fakes.clock import FakeClock
from tests.fakes.reporting import FakeStatusWriter
from tests.fakes.storage import InMemoryStorage
from tests.unit.domain import builders
from tests.unit.graph.harness import assignment

MARKER = CheckCondition(check="marker_file", params={"name": "x"})
CATALOG: tuple[Assignment, ...] = (
    assignment("_general", 0),
    assignment("hw01", 1),
    assignment("hw02", 2).model_copy(update={"skip_when": MARKER}),
    assignment("hw03", 3).model_copy(update={"applies_when": MARKER}),
)
NAMES = ("ayala", "bracha", "chaya", "dalia")
NOT_APPLICABLE = NotEvaluatedReason.ASSIGNMENT_NOT_APPLICABLE


def target(name: str) -> RosterEntry:
    url = f"https://github.com/{name}/api"
    repo = builders.repo_target(
        repo_id=f"{name}__api",
        owner=name,
        name="api",
        url=url,
        student=builders.student(name=f"{name.title()} Test", github_url=url),
        pair_id=f"{name}__api",
    )
    return RosterEntry(repo=repo, partner="Pnina Test" if name == "chaya" else None)


ROSTER = tuple(target(name) for name in NAMES)


def done(assignment_id: str, major: int = 0) -> AssignmentResult:
    findings = tuple(
        builders.finding(
            id=f"{assignment_id}-f{i}",
            assignment_id=assignment_id,
            requirement_id=f"{assignment_id}-r{i}",
            severity=Severity.MAJOR,
            evidence=None,
            source=FindingSource.DETERMINISTIC,
        )
        for i in range(major)
    )
    return AssignmentResult(assignment_id=assignment_id, findings=findings)


def skipped(assignment_id: str, reason: NotEvaluatedReason = NOT_APPLICABLE) -> AssignmentResult:
    entry = NotEvaluated(requirement_id=f"{assignment_id}-http", reason=reason, detail="d")
    return AssignmentResult(assignment_id=assignment_id, not_evaluated=(entry,))


def unchecked(assignment_id: str, reason: NotEvaluatedReason) -> AssignmentResult:
    entries = tuple(
        NotEvaluated(requirement_id=f"{assignment_id}-{kind}", reason=reason)
        for kind in ("build", "http")
    )
    return AssignmentResult(assignment_id=assignment_id, not_evaluated=entries)


def repo_run(
    run_id: str, name: str, results: tuple[AssignmentResult, ...], failed: bool = False
) -> RepoRunResult:
    return RepoRunResult(
        repo_run_id=f"{run_id}/{name}",
        repo=target(name).repo,
        status=RepoRunStatus.FAILED if failed else RepoRunStatus.DONE,
        assignment_results=results,
    )


def store(storage: InMemoryStorage, run_id: str, day: int, *repo_runs: RepoRunResult) -> Run:
    run = Run(
        run_id=run_id,
        assignment_id="hw03",
        started_at=datetime(2026, 11, day, 9, 0, tzinfo=UTC),
        status=RunStatus.COMPLETED,
        repo_runs=repo_runs,
    )
    storage.runs.save(run)
    return run


def service(storage: InMemoryStorage, writer: FakeStatusWriter | None = None) -> StatusService:
    return StatusService(storage.runs, storage.proposals, writer or FakeStatusWriter(), FakeClock())


def statuses(report: StatusReport, name: str) -> dict[str, AssignmentStatus]:
    row = next(row for row in report.rows if row.student == f"{name.title()} Test")
    return {cell.assignment_id: cell.status for cell in row.cells}


def record(run_id: str, number: int, outcome: PublishOutcome) -> PublishRecord:
    published = outcome is not PublishOutcome.STALE
    return PublishRecord(
        repo_run_id=f"{run_id}/ayala",
        repo_id="ayala__api",
        branch_name="hw-review/x",
        fork="bot/ayala" if published else None,
        pr_url=f"https://github.com/ayala/api/pull/{number}" if published else None,
        pr_number=number if published else None,
        published_at=datetime(2026, 11, 6, tzinfo=UTC),
        outcome=outcome,
    )


def test_each_status_value_comes_from_the_stored_result() -> None:
    storage = InMemoryStorage()
    store(
        storage,
        "run-1",
        1,
        repo_run(
            "run-1",
            "ayala",
            (done("_general"), done("hw01", major=2), done("hw02"), skipped("hw03")),
        ),
        repo_run("run-1", "bracha", (done("hw01"), skipped("hw02"), done("hw03"))),
        repo_run(
            "run-1",
            "chaya",
            (
                unchecked("hw01", NotEvaluatedReason.BUILD_FAILED),
                unchecked("hw02", NotEvaluatedReason.ENVIRONMENT_ISSUE),
                skipped("hw03", NotEvaluatedReason.ASSIGNMENT_CONDITION_UNKNOWN),
            ),
        ),
    )

    report = service(storage).build(ROSTER, CATALOG)

    assert [a.assignment_id for a in report.assignments] == ["hw01", "hw02", "hw03"]
    assert statuses(report, "ayala") == {
        "hw01": AssignmentStatus.DONE,
        "hw02": AssignmentStatus.DONE,
        "hw03": AssignmentStatus.NOT_STARTED,
    }
    assert statuses(report, "bracha")["hw02"] is AssignmentStatus.MOVED_ON
    assert statuses(report, "chaya") == {
        "hw01": AssignmentStatus.NOT_CHECKED_BUILD,
        "hw02": AssignmentStatus.NOT_CHECKED_ENVIRONMENT,
        "hw03": AssignmentStatus.NOT_CHECKED_CONDITION,
    }
    counts = next(c for c in report.rows[0].cells if c.assignment_id == "hw01")
    assert (counts.critical, counts.major, counts.minor, counts.not_evaluated) == (0, 2, 0, 0)


def test_a_repo_in_no_stored_run_is_not_checked_yet() -> None:
    storage = InMemoryStorage()
    store(storage, "run-1", 1, repo_run("run-1", "ayala", (done("hw01"),)))

    report = service(storage).build(ROSTER, CATALOG)

    assert set(statuses(report, "dalia").values()) == {AssignmentStatus.NOT_CHECKED_YET}
    dalia = report.rows[3]
    assert dalia.last_run_id is None and dalia.review_pr_url is None


def test_the_later_run_overrides_the_earlier_for_the_same_repo_and_assignment() -> None:
    storage = InMemoryStorage()
    store(storage, "run-1", 1, repo_run("run-1", "ayala", (skipped("hw03"), done("hw01"))))
    store(storage, "run-2", 5, repo_run("run-2", "ayala", (done("hw03"),)))

    report = service(storage).build(ROSTER, CATALOG)

    assert statuses(report, "ayala") == {
        "hw01": AssignmentStatus.DONE,
        "hw02": AssignmentStatus.NOT_CHECKED_YET,
        "hw03": AssignmentStatus.DONE,
    }
    assert report.rows[0].last_run_id == "run-2"
    assert report.rows[0].last_run_at == datetime(2026, 11, 5, 9, 0, tzinfo=UTC)


def test_a_failed_repo_run_does_not_hide_an_older_result() -> None:
    storage = InMemoryStorage()
    store(storage, "run-1", 1, repo_run("run-1", "ayala", (done("hw01"),)))
    store(storage, "run-2", 2, repo_run("run-2", "ayala", (), failed=True))

    report = service(storage).build(ROSTER, CATALOG)

    assert statuses(report, "ayala")["hw01"] is AssignmentStatus.DONE
    assert report.rows[0].last_run_id == "run-1"


def test_the_not_started_list_has_the_right_pairs() -> None:
    storage = InMemoryStorage()
    store(
        storage,
        "run-1",
        1,
        repo_run("run-1", "ayala", (done("hw01"), skipped("hw03"))),
        repo_run("run-1", "bracha", (done("hw01"), skipped("hw03"), skipped("hw02"))),
        repo_run("run-1", "chaya", (done("hw03"),)),
    )

    pairs = [
        (item.assignment_id, item.student)
        for item in service(storage).build(ROSTER, CATALOG).not_started
    ]

    assert pairs == [("hw03", "Ayala Test"), ("hw03", "Bracha Test")]


def test_the_review_pr_is_the_latest_published_one() -> None:
    storage = InMemoryStorage()
    store(storage, "run-1", 1, repo_run("run-1", "ayala", (done("hw01"),)))
    store(storage, "run-2", 3, repo_run("run-2", "ayala", (done("hw01"),)))
    storage.proposals.save_publish_record(record("run-1", 4, PublishOutcome.PUBLISHED))
    storage.proposals.save_publish_record(record("run-2", 9, PublishOutcome.PUBLISHED))
    storage.proposals.save_publish_record(record("run-2", 10, PublishOutcome.STALE))

    row = service(storage).build(ROSTER, CATALOG).rows[0]

    assert row.review_pr_url == "https://github.com/ayala/api/pull/9"


def test_update_writes_the_report_and_returns_true() -> None:
    writer = FakeStatusWriter()

    assert service(InMemoryStorage(), writer).update(ROSTER, CATALOG) is True
    assert len(writer.reports) == 1


def test_a_failed_write_is_a_warning_not_an_error(caplog: pytest.LogCaptureFixture) -> None:
    writer = FakeStatusWriter(fails=True)

    with caplog.at_level("WARNING"):
        assert service(InMemoryStorage(), writer).update(ROSTER, CATALOG) is False

    assert "status workbook was not updated" in caplog.text
