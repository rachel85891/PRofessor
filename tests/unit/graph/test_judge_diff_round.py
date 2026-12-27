"""The round writes `judge_diff.md` once, between `finish_round` and the round report."""

from pathlib import Path
from typing import Any

from hw_checker.domain.errors import StorageError
from hw_checker.domain.judge_diff import RoundJudgeDiff
from hw_checker.judge.diff import build_round_diff
from hw_checker.services.reports import ReportService
from tests.fakes.llm import FakeLLMClient
from tests.fakes.reporting import FakeReportWriter
from tests.unit.graph.harness import CATALOG, Harness
from tests.unit.graph.rails_data import (
    QuoteRejectingValidator,
    every_kind_reply,
    every_kind_verdicts,
    rails,
    with_code,
)


class DiffFailingWriter(FakeReportWriter):
    """Cannot write the judge diff."""

    def write_judge_diff(self, run_id: str, diff: RoundJudgeDiff) -> Path:
        raise StorageError("Cannot write the file judge_diff.md: disk full")


class CountingReports(ReportService):
    """Counts the judge diffs the round asks for."""

    def __init__(self, writer: FakeReportWriter) -> None:
        super().__init__(writer, build_round_diff)
        self.asked = 0

    def write_judge_diff(self, run_id: str, repo_runs: Any, assignments: Any = ()) -> Path | None:
        self.asked += 1
        return super().write_judge_diff(run_id, repo_runs, assignments)


def _run(
    tmp_path: Path, writer: FakeReportWriter, with_candidates: bool = True
) -> tuple[dict[str, Any], CountingReports]:
    harness = Harness(
        tmp_path,
        catalog=with_code() if with_candidates else CATALOG,
        names=("avigail",),
        report_writer=writer,
    )
    reports = CountingReports(writer)
    services = rails(
        FakeLLMClient({"reviewer": [every_kind_reply()]}),
        FakeLLMClient({"judge": [every_kind_verdicts()]}),
        QuoteRejectingValidator(),
    )
    output = harness.run(harness.graph(**services, reports=reports), assignment_id="hw02")
    return output, reports


def test_the_round_has_the_node_between_finish_round_and_the_round_report(
    tmp_path: Path,
) -> None:
    graph = Harness(tmp_path).graph().get_graph()

    edges = {(e.source, e.target) for e in graph.edges}

    assert ("finish_round", "write_judge_diff") in edges
    assert ("write_judge_diff", "write_round_report") in edges
    assert ("finish_round", "write_round_report") not in edges
    assert ("publish_approved", "write_judge_diff") not in edges  # once per round


def test_a_round_with_candidates_writes_the_judge_diff_with_the_titles(tmp_path: Path) -> None:
    writer = FakeReportWriter()

    output, _ = _run(tmp_path, writer)

    diff = writer.judge_diffs["run-1"]
    assert diff.totals.candidates == 5
    assert "r-a" in diff.requirement_titles
    assert output.get("round_errors", []) == []


def test_a_round_without_candidates_writes_nothing_and_raises_nothing(tmp_path: Path) -> None:
    writer = FakeReportWriter()

    output, reports = _run(tmp_path, writer, with_candidates=False)

    assert writer.judge_diffs == {}
    assert reports.asked == 1
    assert output.get("round_errors", []) == []


def test_a_judge_diff_that_cannot_be_written_is_a_round_error_and_the_round_goes_on(
    tmp_path: Path,
) -> None:
    writer = DiffFailingWriter()

    output, _ = _run(tmp_path, writer)

    (error,) = output["round_errors"]
    assert error.startswith("write_judge_diff: ") and "disk full" in error
    assert len(writer.round_reports) == 1
    assert output["summary"].round_report is not None


def test_the_judge_diff_is_asked_once_per_round(tmp_path: Path) -> None:
    _, reports = _run(tmp_path, FakeReportWriter())

    assert reports.asked == 1


def test_a_round_with_the_rails_off_asks_for_nothing_it_can_write(tmp_path: Path) -> None:
    harness = Harness(tmp_path, names=("avigail",))

    output = harness.run()

    assert harness.report_writer.judge_diffs == {}
    assert output.get("round_errors", []) == []
