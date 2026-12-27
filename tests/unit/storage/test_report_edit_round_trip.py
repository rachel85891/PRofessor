"""Edits saved through the service in a real SQLite database come back the same, and the
edited report from the real writer shows them; the graph's own report is untouched."""

from datetime import UTC, datetime
from itertools import count
from pathlib import Path

from hw_checker.adapters.storage_sqlite import SqlStorage, migrate
from hw_checker.domain import (
    AssignmentResult,
    EditAction,
    FindingSource,
    Run,
    RunStatus,
    Severity,
    Verdict,
)
from hw_checker.domain.effective_run import effective_run
from hw_checker.reporting.writer import MarkdownReportWriter
from hw_checker.services.report_edits import ReportEditService
from hw_checker.services.reports import ReportService
from tests.fakes.clock import FakeClock
from tests.unit.services.report_edit_data import (
    ACTOR,
    DETERMINISTIC,
    LOWERED,
    NOT_JUDGED,
    REJECTED,
    REPO_ID,
    RUN_ID,
    finding,
    verdict,
)
from tests.unit.services.test_status import CATALOG, repo_run


def sql_storage(tmp_path: Path) -> SqlStorage:
    url = f"sqlite:///{(tmp_path / 'db.sqlite').as_posix()}"
    migrate(url)
    return SqlStorage(url)


def stored_run(storage: SqlStorage) -> Run:
    fixed = finding(DETERMINISTIC, "hw01-r0", Severity.CRITICAL, FindingSource.DETERMINISTIC)
    lowered = finding(LOWERED, "hw01-r1", Severity.CRITICAL)
    rejected = finding(REJECTED, "hw01-r2")
    waiting = finding(NOT_JUDGED, "hw01-r3")
    result = AssignmentResult(assignment_id="hw01", findings=(fixed, lowered, rejected, waiting))
    run = Run(
        run_id=RUN_ID,
        assignment_id="hw01",
        started_at=datetime(2026, 11, 1, 9, 0, tzinfo=UTC),
        status=RunStatus.COMPLETED,
        repo_runs=(
            repo_run(RUN_ID, "ayala", (result,)).model_copy(
                update={
                    "judged_findings": (
                        verdict(lowered, adjusted_severity=Severity.MINOR),
                        verdict(rejected, Verdict.REJECTED),
                    )
                }
            ),
        ),
    )
    storage.runs.save(run)
    return run


def test_the_stored_edits_round_trip_into_the_effective_view_and_the_edited_report(
    tmp_path: Path,
) -> None:
    storage = sql_storage(tmp_path)
    run = stored_run(storage)
    reports = ReportService(MarkdownReportWriter(tmp_path / "runs"))
    graph_report = reports.write_repo_report(RUN_ID, "hw01", run.repo_runs[0], CATALOG)
    graph_bytes = graph_report.read_bytes()
    counter = count(1)
    service = ReportEditService(
        storage.runs, storage.report_edits, FakeClock(), lambda: f"e-{next(counter)}"
    )

    service.apply(RUN_ID, REPO_ID, DETERMINISTIC, EditAction.REMOVE, actor=ACTOR)
    service.apply(RUN_ID, REPO_ID, REJECTED, EditAction.RESTORE, note="it is real", actor=ACTOR)
    service.apply(RUN_ID, REPO_ID, REJECTED, EditAction.REWORD, message="Reworded.", actor=ACTOR)
    service.apply(
        RUN_ID, REPO_ID, LOWERED, EditAction.SET_SEVERITY, severity=Severity.CRITICAL, actor=ACTOR
    )
    view = service.view(RUN_ID, REPO_ID)

    stored = storage.report_edits.list_for_repo_run(view.repo_run.repo_run_id)
    assert stored == view.edits and [e.edit_id for e in stored] == ["e-1", "e-2", "e-3", "e-4"]
    assert stored[1].note == "it is real"
    assert stored[3].before_severity is Severity.MINOR
    assert storage.runs.get(RUN_ID) == run  # the stored findings and verdicts did not change

    shown = {item.finding.id: item for item in view.effective.shown}
    assert set(shown) == {LOWERED, REJECTED}
    assert shown[LOWERED].severity is Severity.CRITICAL and shown[LOWERED].edited_by_user
    assert shown[REJECTED].message == "Reworded."
    assert [i.finding.id for i in view.effective.removed_by_user] == [DETERMINISTIC]

    as_seen = effective_run(view.repo_run, stored)
    messages = [f.message_en for r in as_seen.assignment_results for f in r.findings]
    assert messages == ["Message of c-1.\nSecond line.", "Reworded."]

    edited = reports.write_edited_repo_report(RUN_ID, "hw01", view.repo_run, CATALOG, view.edits)

    assert edited.name == "ayala__api.edited.md"
    text = edited.read_text(encoding="utf-8")
    assert "regenerated after edits by the developer" in text
    assert "Reworded." in text and "Message of c-1." in text
    assert "Message of d-1." not in text  # removed
    assert "Message of c-2." not in text  # reworded
    assert graph_report.read_bytes() == graph_bytes  # the graph's own report is untouched
    assert edited.parent == graph_report.parent
