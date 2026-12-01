"""A round for some repos only still reports the whole roster (made-up data)."""

import shutil
from pathlib import Path

from hw_checker.domain import NotEvaluatedReason, RosterStatus
from hw_checker.services.assignments import AssignmentCatalogService
from tests.fakes.git import FakeGitClient
from tests.unit.graph.harness import Harness, url
from tests.unit.graph.test_assignment_conditions_graph import PATHS
from tests.unit.services.condition_data import MARKER, REGISTRY, ConditionChecker


def round_for(tmp_path: Path, **round_input: object) -> tuple[Harness, dict[str, object]]:
    """Three students; `avigail` has the marker (hw03 applies), `batya` has not."""
    harness = Harness(tmp_path, catalog=PATHS, names=("avigail", "batya", "chana"))
    plain = tmp_path / "plain"
    plain.mkdir()
    marked = tmp_path / "marked"
    shutil.copytree(plain, marked)
    (marked / MARKER).write_text("synthetic\n", encoding="utf-8")
    harness.git = FakeGitClient(sources={url("avigail"): marked, url("batya"): plain})
    harness.checker = ConditionChecker({"hw01-build": NotEvaluatedReason.BUILD_FAILED})
    assert harness.source is not None
    graph = harness.graph(assignments=AssignmentCatalogService(harness.source, REGISTRY))
    output = harness.run(graph, assignment_id="hw03", **round_input)
    return harness, output


def statuses(output: dict[str, object]) -> dict[str, RosterStatus]:
    summary = output["summary"]
    return {row.entry.repo.repo_id: row.status for row in summary.roster_rows}  # type: ignore[attr-defined]


def test_a_filtered_round_lists_every_roster_repo(tmp_path: Path) -> None:
    harness, output = round_for(tmp_path, repo_ids=["avigail__api", "batya__api"])

    assert statuses(output) == {
        "avigail__api": RosterStatus.CHECKED,
        "batya__api": RosterStatus.NOT_STARTED,
        "chana__api": RosterStatus.NOT_IN_RUN,
    }
    written = harness.report_writer.round_reports[-1].summary
    assert [entry.repo.repo_id for entry in written.roster] == [
        "avigail__api",
        "batya__api",
        "chana__api",
    ]


def test_a_repo_not_in_the_run_is_never_fetched_and_has_no_record(tmp_path: Path) -> None:
    harness, _ = round_for(tmp_path, repo_ids=["avigail__api", "batya__api"])

    assert all("chana" not in repo_url for repo_url, _ in harness.git.cloned)
    assert {repo_run.repo.repo_id for repo_run in harness.stored().repo_runs} == {
        "avigail__api",
        "batya__api",
    }
    assert all(r.repo_run.repo.repo_id != "chana__api" for r in harness.report_writer.repo_reports)


def test_a_limit_leaves_the_rest_out_of_the_run(tmp_path: Path) -> None:
    _, output = round_for(tmp_path, limit=1)

    assert list(statuses(output).values()) == [
        RosterStatus.CHECKED,
        RosterStatus.NOT_IN_RUN,
        RosterStatus.NOT_IN_RUN,
    ]


def test_a_full_round_has_no_not_in_run_repo(tmp_path: Path) -> None:
    _, output = round_for(tmp_path)

    assert RosterStatus.NOT_IN_RUN not in statuses(output).values()
