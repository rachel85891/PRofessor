"""The `review_repo` node (stage J2, ADR 0025): one reviewer call per repo, candidates in the
state, and a graph that is today's graph when the rails are off."""

from pathlib import Path
from typing import Any

import pytest

from hw_checker.adapters.jinja_templates import JinjaTextTemplates
from hw_checker.adapters.local_files import LocalSourceFiles
from hw_checker.domain import (
    Assignment,
    FindingSource,
    RepoRunStatus,
    RequirementKind,
    ReviewerReply,
    Severity,
)
from hw_checker.domain.errors import LLMError, LLMOutputError
from hw_checker.graph import build_repo_graph
from hw_checker.graph.assignment import assignment_node_name
from hw_checker.graph.state import RepoInput
from hw_checker.prompts import TEMPLATES_DIR
from hw_checker.services.reviewing import ReviewService
from tests.fakes.llm import FAKE_USAGE, FakeLLMClient
from tests.unit.domain import builders
from tests.unit.graph.harness import CATALOG, REPO_IDS, Harness, url
from tests.unit.services.fixer_data import COURSE
from tests.unit.services.reviewer_data import candidate, config

CODE_1 = builders.requirement(
    id="hw01-null-check", kind=RequirementKind.CODE, severity=Severity.MAJOR
)
CODE_2 = builders.requirement(id="hw02-layers", kind=RequirementKind.CODE, severity=Severity.MINOR)
TODAYS_NODES = {
    "__start__",
    "__end__",
    "fetch_repo",
    "build_and_run",
    *(assignment_node_name(a.id) for a in CATALOG),
    "hold_back_dependents",
    "record_repo",
    "write_report",
}


def _with_code(catalog: tuple[Assignment, ...]) -> tuple[Assignment, ...]:
    code = {"hw01": CODE_1, "hw02": CODE_2}
    return tuple(
        a.model_copy(update={"requirements": (*a.requirements, code[a.id])}) if a.id in code else a
        for a in catalog
    )


def _reply(*candidates: Any) -> ReviewerReply:
    return ReviewerReply(candidates=tuple(candidates), checked=("hw01-null-check", "hw02-layers"))


def _reviewing(llm: FakeLLMClient, **limits: Any) -> ReviewService:
    return ReviewService(
        llm,
        LocalSourceFiles(),
        JinjaTextTemplates(TEMPLATES_DIR),
        config(**limits),
        COURSE,
    )


def _repo_input(repo_id: str = REPO_IDS[0]) -> RepoInput:
    name = repo_id.split("__")[0]
    return RepoInput(
        run_id="run-1",
        assignment_id="hw02",
        repo=builders.repo_target(repo_id=repo_id, owner=name, url=url(name)),
        selected_assignment_ids=[a.id for a in CATALOG],
    )


def _updates(harness: Harness, llm: FakeLLMClient | None, **limits: Any) -> list[dict[str, Any]]:
    services = harness.services(reviewing=_reviewing(llm, **limits) if llm else None)
    graph = build_repo_graph(harness.catalog, services)
    return [
        update
        for update in graph.stream(_repo_input(), stream_mode="updates")
        if isinstance(update, dict)
    ]


def _node(updates: list[dict[str, Any]], name: str) -> dict[str, Any]:
    return next((u[name] or {} for u in updates if name in u), {})


def test_without_reviewing_the_repo_graph_has_exactly_todays_nodes(tmp_path: Path) -> None:
    harness = Harness(tmp_path, catalog=_with_code(CATALOG))

    graph = build_repo_graph(harness.catalog, harness.services())

    assert set(graph.get_graph().nodes) == TODAYS_NODES


def test_with_reviewing_there_is_one_more_node_between_the_assignments_and_hold_back(
    tmp_path: Path,
) -> None:
    harness = Harness(tmp_path, catalog=_with_code(CATALOG))
    services = harness.services(reviewing=_reviewing(FakeLLMClient()))

    graph = build_repo_graph(harness.catalog, services).get_graph()

    assert set(graph.nodes) == TODAYS_NODES | {"review_repo"}
    edges = {(edge.source, edge.target) for edge in graph.edges}
    assert ("review_repo", "hold_back_dependents") in edges
    assert all((assignment_node_name(a.id), "review_repo") in edges for a in CATALOG)
    assert (assignment_node_name("hw01"), "hold_back_dependents") not in edges


def test_the_node_runs_once_per_repo_for_two_assignments_and_keeps_the_candidates(
    tmp_path: Path,
) -> None:
    llm = FakeLLMClient(
        {"reviewer": [_reply(candidate(requirement_id="hw01-null-check", file="Api.cs"))]}
    )
    harness = Harness(tmp_path, catalog=_with_code(CATALOG))

    update = _node(_updates(harness, llm), "review_repo")

    assert len(llm.calls) == 1
    assert "hw01-null-check" in llm.calls[0].prompt and "hw02-layers" in llm.calls[0].prompt
    (finding,) = update["review_candidates"]
    assert (finding.requirement_id, finding.assignment_id) == ("hw01-null-check", "hw01")
    assert finding.source is FindingSource.LLM
    assert update["reviewed_ids"] == ["hw01-null-check", "hw02-layers"]
    assert update["review_dropped"] == []
    assert [u.input_tokens for u in update["llm_usage"]] == [FAKE_USAGE.input_tokens]


def test_dropped_candidates_are_kept_for_the_judge_stage(tmp_path: Path) -> None:
    llm = FakeLLMClient({"reviewer": [_reply(candidate(requirement_id="nope"))]})

    update = _node(_updates(Harness(tmp_path, catalog=_with_code(CATALOG)), llm), "review_repo")

    assert update["review_candidates"] == []
    assert len(update["review_dropped"]) == 1


def test_nothing_pending_means_no_call(tmp_path: Path) -> None:
    llm = FakeLLMClient({"reviewer": [_reply()]})

    updates = _updates(Harness(tmp_path), llm)

    assert llm.calls == []
    assert _node(updates, "review_repo") == {}


def test_a_repo_that_could_not_be_fetched_is_not_reviewed(tmp_path: Path) -> None:
    from hw_checker.domain.errors import RepoUnavailableError

    llm = FakeLLMClient({"reviewer": [_reply()]})
    harness = Harness(
        tmp_path,
        catalog=_with_code(CATALOG),
        git_errors={url("avigail"): RepoUnavailableError("gone")},
    )

    updates = _updates(harness, llm)

    assert llm.calls == []
    assert "review_repo" not in {name for update in updates for name in update}


def test_the_round_makes_one_reviewer_call_per_repo(tmp_path: Path) -> None:
    llm = FakeLLMClient({"reviewer": [_reply()]})
    harness = Harness(tmp_path, catalog=_with_code(CATALOG))

    harness.run(harness.graph(reviewing=_reviewing(llm)))

    assert [call.role for call in llm.calls] == ["reviewer"] * len(REPO_IDS)


def test_the_reviewers_tokens_are_in_the_rounds_summary(tmp_path: Path) -> None:
    llm = FakeLLMClient({"reviewer": [_reply()]})
    harness = Harness(tmp_path, catalog=_with_code(CATALOG), names=("avigail",))

    output = harness.run(harness.graph(reviewing=_reviewing(llm)))

    summary = output["summary"]
    assert (summary.llm_calls, summary.llm_input_tokens, summary.llm_output_tokens) == (
        1,
        FAKE_USAGE.input_tokens,
        FAKE_USAGE.output_tokens,
    )


def test_a_reviewer_failure_leaves_the_repos_status_and_results_unchanged(
    tmp_path: Path,
) -> None:
    baseline = Harness(tmp_path / "a", catalog=_with_code(CATALOG))
    baseline.run()
    llm = FakeLLMClient(errors={"reviewer": LLMError("the seat is used up")})
    harness = Harness(tmp_path / "b", catalog=_with_code(CATALOG))

    output = harness.run(harness.graph(reviewing=_reviewing(llm)))

    for repo_id in REPO_IDS:
        run = harness.repo_run(repo_id)
        assert run.status is RepoRunStatus.DONE
        assert run.errors == ()
        assert run.assignment_results == baseline.repo_run(repo_id).assignment_results
    errors = output["round_errors"]
    assert len(errors) == len(REPO_IDS)
    assert all("review_repo: the seat is used up" in line for line in errors)


def test_an_unparseable_reply_is_asked_again_up_to_the_reply_attempts(tmp_path: Path) -> None:
    llm = FakeLLMClient({"reviewer": [LLMOutputError("not json"), _reply()]})
    harness = Harness(tmp_path, catalog=_with_code(CATALOG), names=("avigail",))

    output = harness.run(harness.graph(reviewing=_reviewing(llm, reply_attempts=2)))

    assert len(llm.calls) == 2
    assert output.get("round_errors", []) == []


def test_an_unparseable_reply_every_time_is_one_round_error(tmp_path: Path) -> None:
    llm = FakeLLMClient(errors={"reviewer": LLMOutputError("not json")})
    harness = Harness(tmp_path, catalog=_with_code(CATALOG), names=("avigail",))

    output = harness.run(harness.graph(reviewing=_reviewing(llm, reply_attempts=2)))

    assert len(llm.calls) == 2
    assert len(output["round_errors"]) == 1
    assert harness.repo_run(REPO_IDS[0]).status is RepoRunStatus.DONE


def test_a_node_that_failed_earlier_skips_the_reviewer(tmp_path: Path) -> None:
    from tests.unit.graph.harness import ExplodingChecks

    llm = FakeLLMClient({"reviewer": [_reply()]})
    harness = Harness(tmp_path, catalog=_with_code(CATALOG), names=("avigail",))
    services = harness.services(reviewing=_reviewing(llm), checks=ExplodingChecks("hw02"))

    graph = build_repo_graph(harness.catalog, services)
    list(graph.stream(_repo_input(), stream_mode="updates"))

    assert llm.calls == []


@pytest.mark.parametrize("enabled", [False, True])
def test_the_graph_runs_the_same_round_with_or_without_candidates(
    tmp_path: Path, enabled: bool
) -> None:
    llm = FakeLLMClient({"reviewer": [_reply(candidate(requirement_id="hw01-null-check"))]})
    harness = Harness(tmp_path, catalog=_with_code(CATALOG), names=("avigail",))

    harness.run(harness.graph(reviewing=_reviewing(llm) if enabled else None))

    results = harness.repo_run(REPO_IDS[0]).assignment_results
    assert all(not r.findings or r.assignment_id != "hw01" for r in results)  # J3 merges later
