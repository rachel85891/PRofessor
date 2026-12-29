"""The `report` and `status` commands over fakes (made-up data)."""

import getpass
from pathlib import Path

import pytest

from hw_checker import cli
from hw_checker.bootstrap import ReportEditTools, StatusTools
from hw_checker.config.settings import Settings, StatusSettings
from hw_checker.domain import EditAction, RosterRow
from hw_checker.domain.errors import InvalidAssignmentError, RosterError
from hw_checker.services.assignments import AssignmentCatalogService
from hw_checker.services.reports import ReportService
from hw_checker.services.roster import RosterService
from hw_checker.services.status import StatusService
from tests.fakes.assignments import FakeAssignmentSource
from tests.fakes.checks import FakeCheckCatalog
from tests.fakes.clock import FakeClock
from tests.fakes.reporting import FakeReportWriter, FakeStatusWriter
from tests.fakes.roster import FakeRosterReader
from tests.fakes.storage import InMemoryStorage
from tests.unit.services.report_edit_data import (
    DETERMINISTIC,
    LOWERED,
    NOT_JUDGED,
    REJECTED,
    REPO_ID,
    RUN_ID,
    edit_service,
    stored_storage,
)
from tests.unit.services.test_status import CATALOG, NAMES

BASE = [RUN_ID, REPO_ID]


class Setup:
    """The `report` command's fakes, kept so a test can look at them."""

    def __init__(self, storage: InMemoryStorage, source: FakeAssignmentSource) -> None:
        self.storage = storage
        self.writer = FakeReportWriter()
        service, _ = edit_service(storage)
        self.tools = ReportEditTools(
            edits=service,
            reports=ReportService(self.writer),
            assignments=AssignmentCatalogService(source, FakeCheckCatalog()),
        )


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> Setup:
    made = Setup(stored_storage(), FakeAssignmentSource(CATALOG))
    _install(monkeypatch)
    monkeypatch.setattr(cli, "build_report_edit_services", lambda settings: made.tools)
    monkeypatch.setattr(getpass, "getuser", lambda: "os-user")
    return made


def _install(monkeypatch: pytest.MonkeyPatch, settings: Settings | None = None) -> None:
    for name in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGCHAIN_TRACING_V2"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cli, "load_settings", lambda: settings or Settings())
    monkeypatch.setattr(cli, "configure_logging", lambda settings: None)


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_report_is_in_the_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    help_text = capsys.readouterr().out
    assert "report" in help_text and "status" in help_text
    with pytest.raises(SystemExit):
        cli.main(["report", "--help"])
    report_help = capsys.readouterr().out
    for action in ("list", "remove", "restore", "severity", "reword", "undo", "history"):
        assert action in report_help
    assert "round.md" in report_help


@pytest.mark.parametrize(
    "argv",
    [
        ["report"],
        ["report", "remove", RUN_ID, REPO_ID],
        ["report", "severity", RUN_ID, REPO_ID, LOWERED, "huge"],
        ["report", "reword", RUN_ID, REPO_ID, LOWERED],
        ["report", "undo", RUN_ID, REPO_ID, LOWERED, "--note", "x"],
        ["status"],
    ],
)
def test_the_parser_rejects_bad_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(argv)


def test_list_prints_the_shown_findings_and_the_ones_left_out(
    setup: Setup, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run(capsys, "report", "list", *BASE)

    assert code == cli.EXIT_OK
    assert f"{DETERMINISTIC}  hw01-r0  critical  Message of d-1." in out
    assert f"{LOWERED}  hw01-r1  minor  Message of c-1.  [{cli.MARK_LOWERED}]" in out
    assert "Second line" not in out
    assert "Rejected by the judge (1):" in out and f"{REJECTED}  hw01-r2  Because." in out
    assert "Not judged (1):" in out and f"{NOT_JUDGED}  hw01-r3" in out
    assert "Removed by you" not in out
    assert setup.writer.repo_reports == []  # a list writes nothing


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["remove", LOWERED], "Removed by you (1):"),
        (
            ["restore", REJECTED],
            f"{REJECTED}  hw01-r2  major  Message of c-2.  [{cli.MARK_EDITED}]",
        ),
        (
            ["severity", LOWERED, "major", "--note", "too soft"],
            f"{LOWERED}  hw01-r1  major  Message of c-1.  [{cli.MARK_LOWERED}; {cli.MARK_EDITED}]",
        ),
        (["reword", LOWERED, "  Better.  "], f"hw01-r1  minor  Better.  [{cli.MARK_LOWERED}"),
    ],
)
def test_each_change_saves_writes_the_edited_report_and_prints_the_result(
    setup: Setup, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str
) -> None:
    code, out, _ = run(capsys, "report", argv[0], *BASE, *argv[1:])

    assert code == cli.EXIT_OK
    assert expected in out
    assert "Edited report: " in out and "ayala__api.edited.md" in out
    assert out.rstrip().endswith(cli.NOT_REFRESHED_NOTE)
    [report] = setup.writer.repo_reports
    assert report.edited and report.repo_run.repo.repo_id == REPO_ID
    assert len(setup.tools.edits.history(RUN_ID, REPO_ID)) == 1


def test_undo_cancels_the_last_edit(setup: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    run(capsys, "report", "remove", *BASE, LOWERED)

    code, out, _ = run(capsys, "report", "undo", *BASE, LOWERED)

    assert code == cli.EXIT_OK
    assert "Removed by you" not in out
    assert [e.action for e in setup.tools.edits.history(RUN_ID, REPO_ID)] == [
        EditAction.REMOVE,
        EditAction.UNDO,
    ]


def test_the_actor_is_the_os_user_unless_given(
    setup: Setup, capsys: pytest.CaptureFixture[str]
) -> None:
    run(capsys, "report", "remove", *BASE, LOWERED)
    run(capsys, "report", "undo", *BASE, LOWERED, "--actor", "racheli")

    actors = [e.actor for e in setup.tools.edits.history(RUN_ID, REPO_ID)]
    assert actors == ["os-user", "racheli"]


def test_a_refused_edit_changes_nothing_and_prints_the_error(
    setup: Setup, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = run(capsys, "report", "restore", *BASE, LOWERED)

    assert code == cli.EXIT_FAILED
    assert err.startswith("Error: ") and LOWERED in err
    assert out == ""
    assert setup.writer.repo_reports == []
    assert setup.tools.edits.history(RUN_ID, REPO_ID) == ()


@pytest.mark.parametrize("argv", [["list", RUN_ID, "nobody__api"], ["history", "no-run", REPO_ID]])
def test_an_unknown_run_or_repo_is_an_error(
    setup: Setup, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    code, _, err = run(capsys, "report", *argv)

    assert (code, err.startswith("Error: ")) == (cli.EXIT_FAILED, True)


def test_history_prints_each_edit(setup: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "report", "history", *BASE)
    assert (code, out.strip()) == (cli.EXIT_OK, "No edits.")
    run(capsys, "report", "severity", *BASE, LOWERED, "major", "--note", "too soft")
    run(capsys, "report", "reword", *BASE, LOWERED, "Better.")
    run(capsys, "report", "remove", *BASE, DETERMINISTIC)

    _, out, _ = run(capsys, "report", "history", *BASE)

    first, second, third = out.strip().splitlines()
    assert (
        first
        == f"2026-10-29 09:00  os-user  set_severity  {LOWERED}  minor -> major  (note: too soft)"
    )
    assert second.endswith(f'reword  {LOWERED}  "Message of c-1." -> "Better."')
    assert third.endswith(f"remove  {DETERMINISTIC}")


def test_an_assignment_that_cannot_be_loaded_keeps_the_edit_and_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    made = Setup(stored_storage(), FakeAssignmentSource(error=InvalidAssignmentError("gone")))
    _install(monkeypatch)
    monkeypatch.setattr(cli, "build_report_edit_services", lambda settings: made.tools)

    code, out, _ = run(capsys, "report", "remove", *BASE, LOWERED)

    assert code == cli.EXIT_FAILED
    assert "The edit was saved, but the edited report was not written: gone" in out
    assert len(made.tools.edits.history(RUN_ID, REPO_ID)) == 1
    assert out.rstrip().endswith(cli.NOT_REFRESHED_NOTE)


# --- status ---------------------------------------------------------------------------


def roster_rows() -> list[RosterRow]:
    return [
        RosterRow(
            row_number=i + 2,
            name=f"{name.title()} Test",
            partner_name=None,
            github_url=f"https://github.com/{name}/api",
        )
        for i, name in enumerate(NAMES)
    ]


def status_tools(
    storage: InMemoryStorage,
    writer: FakeStatusWriter,
    rows: list[RosterRow] | None = None,
    error: RosterError | None = None,
) -> StatusTools:
    return StatusTools(
        roster=RosterService(FakeRosterReader(roster_rows() if rows is None else rows, error)),
        assignments=AssignmentCatalogService(FakeAssignmentSource(CATALOG), FakeCheckCatalog()),
        status=StatusService(
            storage.runs, storage.proposals, writer, FakeClock(), storage.report_edits
        ),
    )


def refresh(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tools: StatusTools,
    tmp_path: Path,
) -> tuple[int, str, str]:
    settings = Settings(status=StatusSettings(workbook=tmp_path / "hw-status.xlsx"))
    _install(monkeypatch, settings)
    monkeypatch.setattr(cli, "build_status_tools", lambda settings: tools)
    return run(capsys, "status", "--roster", str(tmp_path / "roster.xlsx"))


def test_status_writes_the_workbook_with_the_stored_edits(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    storage = stored_storage()
    service, _ = edit_service(storage)
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REMOVE, actor="dev")
    service.apply(RUN_ID, REPO_ID, REJECTED, EditAction.RESTORE, actor="dev")
    writer = FakeStatusWriter()

    code, out, _ = refresh(monkeypatch, capsys, status_tools(storage, writer), tmp_path)

    assert code == cli.EXIT_OK
    assert str(tmp_path / "hw-status.xlsx") in out
    [report] = writer.reports
    ayala = report.rows[0]
    cell = next(c for c in ayala.cells if c.assignment_id == "hw01")
    # the deterministic critical stays, the removed one is gone, the restored major is back
    assert (cell.critical, cell.major, cell.minor) == (1, 1, 0)
    assert (ayala.candidates_removed, ayala.candidates_not_judged) == (
        1,
        1,
    )  # the judge's own record
    # every roster repo is counted as in the run; the ones without a run are not checked
    assert [row.student for row in report.rows] == [f"{n.title()} Test" for n in NAMES]
    assert next(c for c in report.rows[1].cells if c.assignment_id == "hw01").critical is None


def test_status_prints_the_roster_warnings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    rows = roster_rows()
    rows.append(rows[0].model_copy(update={"row_number": 99}))  # the same repo twice

    code, out, _ = refresh(
        monkeypatch, capsys, status_tools(stored_storage(), FakeStatusWriter(), rows), tmp_path
    )

    assert code == cli.EXIT_OK
    assert "Roster warnings (1):" in out


def test_status_fails_with_a_message_when_the_workbook_cannot_be_written(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    tools = status_tools(stored_storage(), FakeStatusWriter(fails=True))

    code, out, _ = refresh(monkeypatch, capsys, tools, tmp_path)

    assert code == cli.EXIT_FAILED
    assert out.strip() == cli.STATUS_NOT_WRITTEN


def test_status_with_an_unreadable_roster_is_an_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    tools = status_tools(stored_storage(), FakeStatusWriter(), error=RosterError("no sheet"))

    code, _, err = refresh(monkeypatch, capsys, tools, tmp_path)

    assert (code, err) == (cli.EXIT_FAILED, "Error: no sheet\n")


def test_the_status_command_changes_no_stored_data(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    storage = stored_storage()
    before = (storage.runs.list_runs(), storage.report_edits.list_for_repo_run(f"{RUN_ID}/ayala"))

    refresh(monkeypatch, capsys, status_tools(storage, FakeStatusWriter()), tmp_path)

    assert before == (
        storage.runs.list_runs(),
        storage.report_edits.list_for_repo_run(f"{RUN_ID}/ayala"),
    )
