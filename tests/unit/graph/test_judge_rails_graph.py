"""The judge rails in the repo graph (stage J3c, ADR 0025): validation, judge and merge nodes,
the stored result, the effective view and every failure path (fakes only, made-up data)."""

from pathlib import Path
from typing import Any

import pytest

from hw_checker.config.errors import ConfigurationError
from hw_checker.domain import (
    Assignment,
    NotEvaluatedReason,
    RepoRunResult,
    RepoRunStatus,
    Severity,
    Verdict,
)
from hw_checker.domain.effective_run import effective_run
from hw_checker.domain.errors import LLMError, LLMOutputError, RepoUnavailableError
from hw_checker.graph import GraphServices, build_repo_graph
from hw_checker.graph.state import RepoInput
from hw_checker.judge.diff import build_round_diff
from hw_checker.services.reports import ReportService
from tests.fakes.candidate_validation import FakeCandidateValidator
from tests.fakes.llm import FAKE_USAGE, FakeLLMClient
from tests.unit.domain import builders
from tests.unit.graph.harness import CATALOG, REPO_IDS, ExplodingChecks, Harness, url
from tests.unit.graph.rails_data import (
    BAD_QUOTE,
    CA,
    CC,
    REWORDED,
    ExplodingValidator,
    QuoteRejectingValidator,
    every_kind_reply,
    every_kind_verdicts,
    rails,
    reviewer_reply,
    with_code,
)
from tests.unit.services.judge_data import item
from tests.unit.services.judge_data import reply as judge_reply

REPO = REPO_IDS[0]


class Round:
    """One round of one repo over the fakes, with the rails on."""

    def __init__(
        self,
        tmp_path: Path,
        reviewer: FakeLLMClient,
        judge: FakeLLMClient | None = None,
        validator: FakeCandidateValidator | None = None,
        catalog: tuple[Assignment, ...] | None = None,
        **limits: Any,
    ) -> None:
        self.harness = Harness(tmp_path, catalog=catalog or with_code(), names=("avigail",))
        self.reviewer = reviewer
        self.judge = judge
        self.validator = validator or QuoteRejectingValidator()
        self.output = self.harness.run(
            self.harness.graph(
                **rails(reviewer, judge, self.validator, **limits),
                reports=ReportService(self.harness.report_writer, build_round_diff),
            ),
            assignment_id="hw02",
        )

    @property
    def stored(self) -> RepoRunResult:
        return self.harness.repo_run(REPO)

    @property
    def effective(self) -> RepoRunResult:
        return effective_run(self.stored)

    def findings(self, run: RepoRunResult) -> dict[str, Any]:
        return {f.requirement_id: f for r in run.assignment_results for f in r.findings}

    def entries(self, run: RepoRunResult, reason: NotEvaluatedReason) -> set[str]:
        return {
            e.requirement_id
            for r in run.assignment_results
            for e in r.not_evaluated
            if e.reason is reason
        }


def _scripted() -> tuple[FakeLLMClient, FakeLLMClient]:
    return (
        FakeLLMClient({"reviewer": [every_kind_reply()]}),
        FakeLLMClient({"judge": [every_kind_verdicts()]}),
    )


def _baseline(tmp_path: Path) -> RepoRunResult:
    """The stored repo run of a round without the rails."""
    harness = Harness(tmp_path, catalog=with_code(), names=("avigail",))
    harness.run(assignment_id="hw02")
    return harness.repo_run(REPO)


# ---- the graph's shape


def test_the_nodes_of_the_rails_come_in_order_after_review_repo(tmp_path: Path) -> None:
    harness = Harness(tmp_path, catalog=with_code())
    services = harness.services(**rails(FakeLLMClient()))

    edges = {
        (e.source, e.target) for e in build_repo_graph(harness.catalog, services).get_graph().edges
    }

    chain = ["review_repo", "validate_findings", "judge_findings", "merge_findings"]
    for source, target in zip(chain, [*chain[1:], "hold_back_dependents"], strict=True):
        assert (source, target) in edges


@pytest.mark.parametrize("missing", ["validating", "judging"])
def test_the_reviewer_without_its_validation_or_judge_is_a_configuration_error(
    tmp_path: Path, missing: str
) -> None:
    harness = Harness(tmp_path, catalog=with_code())
    values = rails(FakeLLMClient()) | {missing: None}

    with pytest.raises(ConfigurationError, match="validation service and a judge"):
        build_repo_graph(harness.catalog, harness.services(**values))


def test_services_given_without_a_reviewer_add_no_node(tmp_path: Path) -> None:
    harness = Harness(tmp_path, catalog=with_code(), names=("avigail",))
    services: GraphServices = harness.services(validating=rails(FakeLLMClient())["validating"])

    nodes = set(build_repo_graph(harness.catalog, services).get_graph().nodes)

    assert not {"review_repo", "validate_findings", "judge_findings", "merge_findings"} & nodes


# ---- candidates of every kind


def test_the_stored_run_has_the_raw_findings_placed_and_the_verdicts(tmp_path: Path) -> None:
    run = Round(tmp_path, *_scripted())

    stored = run.stored

    placed = [f for r in stored.assignment_results for f in r.findings]
    assert sorted(f.requirement_id for f in placed) == ["r-a", "r-a", "r-b", "r-c"]
    assert {f.evidence.quote for f in placed if f.evidence} == {"alpha", "beta", "gamma", "epsilon"}
    by_quote = {j.finding.evidence.quote: j for j in stored.judged_findings if j.finding.evidence}
    assert set(by_quote) == {BAD_QUOTE, "alpha", "beta", "gamma"}  # none for the one left out
    assert by_quote[BAD_QUOTE].verdict is Verdict.REJECTED
    assert by_quote[BAD_QUOTE].reason.startswith("validator:")
    assert by_quote["alpha"].adjusted_severity is Severity.MINOR
    assert by_quote["beta"].edited_message == REWORDED
    assert by_quote["gamma"].verdict is Verdict.REJECTED
    assert BAD_QUOTE not in {f.evidence.quote for f in placed if f.evidence}


def test_the_awaiting_reviewer_entry_goes_for_the_checked_requirements_only(
    tmp_path: Path,
) -> None:
    baseline = _baseline(tmp_path / "base")
    run = Round(tmp_path / "rails", *_scripted())

    before = run.entries(baseline, NotEvaluatedReason.AWAITING_REVIEWER)
    after = run.entries(run.stored, NotEvaluatedReason.AWAITING_REVIEWER)

    assert before == {"r-a", "r-b", "r-c", "r-d"}
    assert after == {"r-d"}


def test_the_effective_view_and_the_report_show_what_the_judge_decided(tmp_path: Path) -> None:
    run = Round(tmp_path, *_scripted())

    effective = run.effective
    shown = {
        f.evidence.quote: f for r in effective.assignment_results for f in r.findings if f.evidence
    }
    reported = {
        f.evidence.quote: f
        for r in run.harness.report_writer.repo_reports[-1].repo_run.assignment_results
        for f in r.findings
        if f.evidence
    }

    # CA lowered, CB reworded, CC rejected, CD rejected by the validator, CE not judged.
    assert set(shown) == {"alpha", "beta"} == set(reported)
    assert shown["alpha"].severity is Severity.MINOR
    assert shown["beta"].message_en == REWORDED
    assert reported["alpha"].severity is Severity.MINOR
    assert reported["beta"].message_en == REWORDED
    assert run.entries(effective, NotEvaluatedReason.AWAITING_REVIEWER) == {"r-d"}
    assert "r-c" not in run.findings(effective)  # rejected: the requirement passes


def test_the_usage_of_the_reviewer_and_the_judge_is_in_the_round_totals(tmp_path: Path) -> None:
    reviewer, judge = _scripted()

    run = Round(tmp_path, reviewer, judge)

    summary = run.output["summary"]
    assert (summary.llm_calls, summary.llm_input_tokens, summary.llm_output_tokens) == (
        2,
        2 * FAKE_USAGE.input_tokens,
        2 * FAKE_USAGE.output_tokens,
    )
    assert [c.role for c in reviewer.calls] == ["reviewer"]
    assert [c.role for c in judge.calls] == ["judge"]


def test_the_status_of_the_repo_is_unchanged_and_there_are_no_errors(tmp_path: Path) -> None:
    run = Round(tmp_path, *_scripted())

    assert run.stored.status is RepoRunStatus.DONE
    assert run.stored.errors == ()
    assert run.output.get("round_errors", []) == []


def test_the_validator_is_called_once_with_the_candidates_and_the_judge_sees_the_accepted(
    tmp_path: Path,
) -> None:
    reviewer, judge = _scripted()

    run = Round(tmp_path, reviewer, judge)

    (call,) = run.validator.calls
    assert len(call.candidates) == 5
    assert "alpha" in judge.calls[0].prompt and BAD_QUOTE not in judge.calls[0].prompt


def test_a_judge_that_decides_nothing_leaves_every_candidate_not_judged(tmp_path: Path) -> None:
    reviewer = FakeLLMClient({"reviewer": [every_kind_reply()]})
    judge = FakeLLMClient({"judge": [judge_reply()]})

    run = Round(tmp_path, reviewer, judge)

    assert run.entries(run.effective, NotEvaluatedReason.NOT_JUDGED) == {"r-a", "r-b", "r-c"}
    assert run.findings(run.effective) == {}
    assert [j.verdict for j in run.stored.judged_findings] == [Verdict.REJECTED]  # the validator's


# ---- failure paths


def test_a_reviewer_failure_merges_nothing_and_is_one_round_error(tmp_path: Path) -> None:
    baseline = _baseline(tmp_path / "base")
    reviewer = FakeLLMClient(errors={"reviewer": LLMError("the seat is used up")})
    judge = FakeLLMClient({"judge": [every_kind_verdicts()]})

    run = Round(tmp_path / "rails", reviewer, judge)

    assert run.stored.assignment_results == baseline.assignment_results
    assert run.stored.judged_findings == ()
    assert judge.calls == [] and run.validator.calls == []
    (error,) = run.output["round_errors"]
    assert "review_repo: the seat is used up" in error


def test_a_validation_failure_merges_nothing_and_never_accepts_a_candidate(
    tmp_path: Path,
) -> None:
    baseline = _baseline(tmp_path / "base")
    reviewer, judge = _scripted()

    run = Round(tmp_path / "rails", reviewer, judge, validator=ExplodingValidator())

    assert run.stored.assignment_results == baseline.assignment_results
    assert run.stored.judged_findings == ()
    assert judge.calls == []
    (error,) = run.output["round_errors"]
    assert "validate_findings: unexpected RuntimeError" in error
    assert run.stored.status is RepoRunStatus.DONE


def test_a_judge_failure_merges_the_candidates_as_not_judged(tmp_path: Path) -> None:
    reviewer = FakeLLMClient({"reviewer": [every_kind_reply()]})
    judge = FakeLLMClient(errors={"judge": LLMError("rate limited")})

    run = Round(tmp_path, reviewer, judge)

    (error,) = run.output["round_errors"]
    assert "judge_findings: rate limited" in error
    assert run.stored.status is RepoRunStatus.DONE and run.stored.errors == ()
    assert len([f for r in run.stored.assignment_results for f in r.findings]) == 4
    assert [j.verdict for j in run.stored.judged_findings] == [Verdict.REJECTED]
    assert run.findings(run.effective) == {}
    assert run.entries(run.effective, NotEvaluatedReason.NOT_JUDGED) == {"r-a", "r-b", "r-c"}


def test_an_unreadable_judge_reply_is_asked_again_up_to_the_reply_attempts(
    tmp_path: Path,
) -> None:
    reviewer = FakeLLMClient({"reviewer": [every_kind_reply()]})
    judge = FakeLLMClient({"judge": [LLMOutputError("not json"), every_kind_verdicts()]})

    run = Round(tmp_path, reviewer, judge, judge_limits={"reply_attempts": 2})

    assert len(judge.calls) == 2
    assert run.output.get("round_errors", []) == []
    assert set(run.findings(run.effective)) == {"r-a", "r-b"}


def test_a_judge_reply_that_stays_unreadable_is_one_round_error(tmp_path: Path) -> None:
    reviewer = FakeLLMClient({"reviewer": [every_kind_reply()]})
    judge = FakeLLMClient(errors={"judge": LLMOutputError("not json")})

    run = Round(tmp_path, reviewer, judge, judge_limits={"reply_attempts": 2})

    assert len(judge.calls) == 2
    assert len(run.output["round_errors"]) == 1
    assert run.entries(run.effective, NotEvaluatedReason.NOT_JUDGED) == {"r-a", "r-b", "r-c"}


def test_a_judge_prompt_over_its_limit_is_a_round_error_and_no_call(tmp_path: Path) -> None:
    reviewer = FakeLLMClient({"reviewer": [every_kind_reply()]})
    judge = FakeLLMClient({"judge": [every_kind_verdicts()]})

    run = Round(tmp_path, reviewer, judge, judge_limits={"max_prompt_chars": 50})

    assert judge.calls == []
    (error,) = run.output["round_errors"]
    assert "judge_findings" in error and "longer than 50 characters" in error
    assert run.entries(run.effective, NotEvaluatedReason.NOT_JUDGED) == {"r-a", "r-b", "r-c"}


def test_when_every_candidate_is_rejected_by_the_validator_the_judge_is_not_asked(
    tmp_path: Path,
) -> None:
    from tests.unit.graph.rails_data import CD

    reviewer = FakeLLMClient({"reviewer": [reviewer_reply(CD)]})
    judge = FakeLLMClient({"judge": [every_kind_verdicts()]})

    run = Round(tmp_path, reviewer, judge)

    assert judge.calls == []
    assert [j.verdict for j in run.stored.judged_findings] == [Verdict.REJECTED]
    assert run.entries(run.stored, NotEvaluatedReason.AWAITING_REVIEWER) == {"r-d"}
    assert run.output.get("round_errors", []) == []


def test_nothing_pending_means_no_call_at_all(tmp_path: Path) -> None:
    reviewer, judge = _scripted()
    harness = Harness(tmp_path, catalog=CATALOG, names=("avigail",))
    validator = QuoteRejectingValidator()

    harness.run(harness.graph(**rails(reviewer, judge, validator)), assignment_id="hw02")

    assert reviewer.calls == [] and judge.calls == [] and validator.calls == []


def _stream(harness: Harness, **overrides: Any) -> set[str]:
    graph = build_repo_graph(harness.catalog, harness.services(**overrides))
    repo_input = RepoInput(
        run_id="run-1",
        assignment_id="hw02",
        repo=builders.repo_target(repo_id=REPO, owner="avigail", url=url("avigail")),
        selected_assignment_ids=[a.id for a in CATALOG],
    )
    return {
        name
        for update in graph.stream(repo_input, stream_mode="updates")
        if isinstance(update, dict)
        for name in update
    }


def test_a_repo_that_was_not_fetched_runs_none_of_the_nodes(tmp_path: Path) -> None:
    reviewer, judge = _scripted()
    harness = Harness(
        tmp_path,
        catalog=with_code(),
        names=("avigail",),
        git_errors={url("avigail"): RepoUnavailableError("gone")},
    )
    validator = QuoteRejectingValidator()

    visited = _stream(harness, **rails(reviewer, judge, validator))

    assert not {"review_repo", "validate_findings", "judge_findings", "merge_findings"} & visited
    assert reviewer.calls == [] and judge.calls == [] and validator.calls == []


def test_a_repo_whose_assignment_node_failed_runs_no_validation_judge_or_merge(
    tmp_path: Path,
) -> None:
    reviewer, judge = _scripted()
    harness = Harness(tmp_path, catalog=with_code(), names=("avigail",))
    validator = QuoteRejectingValidator()

    _stream(harness, **rails(reviewer, judge, validator), checks=ExplodingChecks("hw02"))

    assert reviewer.calls == [] and judge.calls == [] and validator.calls == []


# ---- hold-back reads the effective view


def _dependent_round(tmp_path: Path, decision: str) -> Round:
    """r-c needs r-a; both have a candidate and the judge answers `decision` for r-a's."""
    catalog = tuple(
        a.model_copy(
            update={
                "requirements": tuple(
                    r.model_copy(update={"depends_on": ("r-a",)}) if r.id == "r-c" else r
                    for r in a.requirements
                )
            }
        )
        for a in with_code()
    )
    verdicts = judge_reply(item("c1", decision, reason="Because."), item("c2", "accept"))
    return Round(
        tmp_path,
        FakeLLMClient({"reviewer": [reviewer_reply(CA, CC)]}),
        FakeLLMClient({"judge": [verdicts]}),
        catalog=catalog,
    )


def test_a_dependency_the_judge_rejected_does_not_hold_back_its_dependent(
    tmp_path: Path,
) -> None:
    run = _dependent_round(tmp_path, "reject")

    assert set(run.findings(run.stored)) == {"r-a", "r-c"}  # raw: both are placed
    assert set(run.findings(run.effective)) == {"r-c"}  # r-a was rejected; r-c is not held back


def test_a_dependency_the_judge_accepted_holds_back_its_dependent(tmp_path: Path) -> None:
    run = _dependent_round(tmp_path, "accept")

    assert set(run.findings(run.stored)) == {"r-a"}
    entry = next(
        e
        for r in run.stored.assignment_results
        for e in r.not_evaluated
        if e.requirement_id == "r-c"
    )
    assert entry.reason is NotEvaluatedReason.DEPENDENCY_FAILED
