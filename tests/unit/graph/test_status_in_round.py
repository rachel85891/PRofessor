"""The status workbook is updated after every round and every approval (made-up data)."""

from pathlib import Path
from typing import Any

from hw_checker.domain import AssignmentStatus
from tests.fakes.reporting import FakeStatusWriter
from tests.unit.graph.harness import Harness
from tests.unit.graph.test_approval_gate import (
    AVIGAIL,
    CONFIG,
    ROUND,
    answer,
    gate_graph,
)


def test_a_round_for_some_repos_writes_the_whole_roster(tmp_path: Path) -> None:
    harness = Harness(tmp_path)

    harness.run(repo_ids=["avigail__api"])

    [report] = harness.status_writer.reports
    assert [row.repo_url for row in report.rows] == [
        "https://github.com/avigail/api",
        "https://github.com/batya/api",
        "https://github.com/chana/api",
    ]
    assert [a.assignment_id for a in report.assignments] == ["hw01", "hw02"]
    assert [cell.status for cell in report.rows[0].cells] == [
        AssignmentStatus.DONE,
        AssignmentStatus.NOT_CHECKED_YET,
    ]
    assert {cell.status for cell in report.rows[1].cells} == {AssignmentStatus.NOT_CHECKED_YET}


def test_it_is_written_again_after_an_approval_that_published(tmp_path: Path) -> None:
    harness = Harness(tmp_path, propose=(AVIGAIL,))
    graph = gate_graph(harness)
    graph.invoke(ROUND, CONFIG)
    assert len(harness.status_writer.reports) == 1
    assert harness.status_writer.reports[0].rows[0].review_pr_url is None

    done = answer(graph, approve=[AVIGAIL])

    assert len(harness.status_writer.reports) == 2
    [record] = done["publish_results"]
    assert record.pr_url is not None
    assert harness.status_writer.reports[-1].rows[0].review_pr_url == record.pr_url


def test_a_failed_status_write_never_fails_the_round_or_the_approval(tmp_path: Path) -> None:
    harness = Harness(tmp_path, propose=(AVIGAIL,), status_writer=FakeStatusWriter(fails=True))
    graph = gate_graph(harness)

    first: dict[str, Any] = graph.invoke(ROUND, CONFIG)
    done = answer(graph, approve=[AVIGAIL])

    assert "__interrupt__" in first
    assert "__interrupt__" not in done
    assert [record.repo_id for record in done["publish_results"]] == [AVIGAIL]
    assert done["round_errors"] == []
