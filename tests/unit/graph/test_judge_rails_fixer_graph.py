"""The fixer and the updated report read the effective findings (stage J3c, ADR 0025)."""

from pathlib import Path

from hw_checker.domain import FixPlan
from hw_checker.graph import build_repo_graph
from hw_checker.judge.diff import build_round_diff
from hw_checker.services.reports import ReportService
from tests.fakes.llm import FakeLLMClient
from tests.unit.graph.harness import Harness
from tests.unit.graph.rails_data import (
    CA,
    every_kind_reply,
    every_kind_verdicts,
    rails,
    reviewer_reply,
    with_code,
)
from tests.unit.services.fixer_data import NAMING_NOTE, NO_VIOLATIONS, PR_TEXT
from tests.unit.services.judge_data import item
from tests.unit.services.judge_data import reply as judge_reply

NOTE_PLAN = FixPlan(edits=(NAMING_NOTE,), files_notes=())
CANDIDATE_TEXT = "alpha problem."


def _fixer() -> FakeLLMClient:
    return FakeLLMClient({"fixer": [NOTE_PLAN], "judge": [NO_VIOLATIONS], "writer": [PR_TEXT]})


def _harness(tmp_path: Path, fixer: FakeLLMClient | None) -> Harness:
    return Harness(tmp_path, catalog=with_code(), names=("avigail",), fixer=fixer)


def _edges(harness: Harness, **overrides: object) -> set[tuple[str, str]]:
    graph = build_repo_graph(harness.catalog, harness.services(**overrides)).get_graph()
    return {(edge.source, edge.target) for edge in graph.edges}


def test_with_the_rails_and_the_fixer_the_effective_findings_come_before_the_fixer(
    tmp_path: Path,
) -> None:
    harness = _harness(tmp_path, _fixer())

    edges = _edges(harness, **rails(FakeLLMClient()))

    assert ("write_report", "effective_findings") in edges
    assert ("effective_findings", "fix_repo") in edges
    assert ("write_report", "fix_repo") not in edges
    assert ("fix_repo", "update_report") in edges


def test_with_the_fixer_and_without_the_rails_the_graph_is_todays(tmp_path: Path) -> None:
    harness = _harness(tmp_path, _fixer())

    edges = _edges(harness)

    assert ("write_report", "fix_repo") in edges
    assert not {name for edge in edges for name in edge} & {"effective_findings"}


def test_with_the_rails_and_without_the_fixer_there_is_no_effective_findings_node(
    tmp_path: Path,
) -> None:
    harness = _harness(tmp_path, None)

    edges = _edges(harness, **rails(FakeLLMClient()))

    assert "effective_findings" not in {name for edge in edges for name in edge}
    assert ("write_report", "__end__") in edges


def _fixer_prompt_with(tmp_path: Path, decision: str) -> str:
    """The fixer's plan prompt in a round where the judge answers `decision` to candidate CA."""
    fixer = _fixer()
    harness = _harness(tmp_path, fixer)
    reviewer = FakeLLMClient({"reviewer": [reviewer_reply(CA)]})
    judge = FakeLLMClient({"judge": [judge_reply(item("c1", decision, reason="Because."))]})

    harness.run(
        harness.graph(
            **rails(reviewer, judge),
            reports=ReportService(harness.report_writer, build_round_diff),
        ),
        assignment_id="hw02",
    )

    return next(call.prompt for call in fixer.calls if call.role == "fixer")


def test_the_fixer_sees_a_candidate_the_judge_accepted(tmp_path: Path) -> None:
    assert CANDIDATE_TEXT in _fixer_prompt_with(tmp_path, "accept")


def test_the_fixer_never_sees_a_candidate_the_judge_rejected(tmp_path: Path) -> None:
    assert CANDIDATE_TEXT not in _fixer_prompt_with(tmp_path, "reject")


def test_the_updated_report_shows_the_effective_findings_once_more(tmp_path: Path) -> None:
    fixer = _fixer()
    harness = _harness(tmp_path, fixer)
    reviewer = FakeLLMClient({"reviewer": [every_kind_reply()]})
    judge = FakeLLMClient({"judge": [every_kind_verdicts()]})

    harness.run(harness.graph(**rails(reviewer, judge)), assignment_id="hw02")

    first, updated = harness.report_writer.repo_reports[-2:]
    assert updated.fix is not None and first.fix is None
    assert updated.repo_run.assignment_results == first.repo_run.assignment_results
