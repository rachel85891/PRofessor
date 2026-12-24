"""judge_diff.md, and the repo report's effective view (made-up data)."""

import csv
import io
from pathlib import Path

from hw_checker.domain import Assignment, RepoSummary, RunSummary, Severity
from hw_checker.domain.effective_run import effective_run
from hw_checker.domain.judge_diff import RoundJudgeDiff
from hw_checker.judge.diff import build_round_diff
from hw_checker.ports.reporting import RepoReport
from hw_checker.reporting.writer import MarkdownReportWriter
from hw_checker.services.reports import ReportService
from tests.fakes.reporting import FakeReportWriter
from tests.unit.domain import builders
from tests.unit.reporting import judge_diff_data as judged_data
from tests.unit.reporting import reports_data as data

GOLDEN = Path(__file__).parent / "golden" / "judge_diff.md"


def round_diff() -> RoundJudgeDiff:
    diff = build_round_diff(
        data.RUN_ID, [judged_data.reviewed_repo_run(), data.clean_report().repo_run]
    )
    return diff.model_copy(update={"requirement_titles": judged_data.TITLES})


def test_judge_diff_matches_the_golden_file(tmp_path: Path) -> None:
    path = MarkdownReportWriter(tmp_path).write_judge_diff(data.RUN_ID, round_diff())

    assert path == tmp_path / data.RUN_ID / "reports" / "judge_diff.md"
    assert path.read_bytes() == GOLDEN.read_bytes()


def test_judge_diff_lists_only_repos_with_candidates_and_omits_empty_sections(
    tmp_path: Path,
) -> None:
    path = MarkdownReportWriter(tmp_path).write_judge_diff(data.RUN_ID, round_diff())

    text = path.read_text(encoding="utf-8")
    assert "## dana__webapi" in text
    assert "## tamar__webapi" not in text
    assert text.count("### Rejected by the validators (1)") == 1


def repo_report(tmp_path: Path) -> str:
    assignments = (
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
    writer = FakeReportWriter()
    ReportService(writer).write_repo_report(
        data.RUN_ID, "hw01", judged_data.reviewed_repo_run(), assignments
    )
    [report] = writer.repo_reports
    path = MarkdownReportWriter(tmp_path).write_repo_report(report)
    return path.read_text(encoding="utf-8")


def test_the_repo_report_shows_effective_findings_and_never_rejected_or_not_judged(
    tmp_path: Path,
) -> None:
    text = repo_report(tmp_path)

    assert "Message of c-1." in text
    assert "A clearer message." in text
    assert "Message of c-3." not in text  # the original wording of the reworded one
    assert "### Minor (2)" in text  # the lowered critical and the reworded minor
    assert "Critical" not in text.replace("critical", "")
    for hidden in ("Message of c-4.", "Message of c-5.", "A line that is not there."):
        assert hidden not in text


def test_the_repo_report_says_a_not_judged_requirement_is_not_reported(tmp_path: Path) -> None:
    text = repo_report(tmp_path)

    assert "The code reviewer found a possible problem here, but it could not be checked" in text
    assert "Actions are async" in text


def test_a_finding_without_a_hebrew_message_reports_everywhere(tmp_path: Path) -> None:
    report = RepoReport(
        run_id=data.RUN_ID,
        assignment_id="hw01",
        repo_run=effective_run(judged_data.reviewed_repo_run()),
        requirement_titles=judged_data.TITLES,
    )
    writer = MarkdownReportWriter(tmp_path)

    path = writer.write_repo_report(report)

    assert "Message of c-1." in path.read_text(encoding="utf-8")


def test_the_counts_file_and_the_round_report_count_findings_without_a_hebrew_message(
    tmp_path: Path,
) -> None:
    repo_run = effective_run(judged_data.reviewed_repo_run())
    line = RepoSummary.from_repo_run(repo_run, Path("dana__webapi.md"), "hw01")
    base = data.round_report(tmp_path / data.RUN_ID / "reports")
    summary = RunSummary(
        run_id=data.RUN_ID,
        assignment_id="hw01",
        status=base.summary.status,
        repos=(line,),
    )
    report = base.model_copy(update={"summary": summary, "repos": (repo_run.repo,), "partners": {}})

    files = MarkdownReportWriter(tmp_path).write_round_report(report)

    rows = list(csv.reader(io.StringIO(files.counts_file.read_text(encoding="utf-8-sig"))))
    header, row = rows[0], rows[1]
    counts = dict(zip(header, row, strict=False))
    assert (counts["critical"], counts["major"], counts["minor"]) == ("0", "2", "2")
    assert "[report](dana__webapi.md)" in files.round_report.read_text(encoding="utf-8")
    assert line.findings[0].severity is Severity.MAJOR


def test_a_run_with_no_reviewer_data_gives_the_same_report_bytes_through_the_service(
    tmp_path: Path,
) -> None:
    from tests.unit.domain.test_effective_run import deterministic_only

    raw = data.full_report().model_copy(
        update={"repo_run": deterministic_only(data.full_repo_run())}
    )
    fake = FakeReportWriter()
    ReportService(fake).write_repo_report(
        raw.run_id, raw.assignment_id, raw.repo_run, (), partner=raw.partner
    )
    via_service = fake.repo_reports[0].model_copy(
        update={"requirement_titles": raw.requirement_titles}
    )

    direct = MarkdownReportWriter(tmp_path / "direct").write_repo_report(raw)
    served = MarkdownReportWriter(tmp_path / "served").write_repo_report(via_service)

    assert served.read_bytes() == direct.read_bytes()
