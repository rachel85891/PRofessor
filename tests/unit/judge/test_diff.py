"""The judge diff builder (made-up data)."""

from typing import Any

import pytest

from hw_checker.domain import AssignmentResult, Finding, JudgedFinding, Severity, Verdict
from hw_checker.domain.findings import FindingSource
from hw_checker.domain.judge_diff import CandidateChange, CandidateOutcome
from hw_checker.domain.run import RepoRunResult
from hw_checker.judge.diff import build_repo_diff, build_round_diff
from hw_checker.judge.registry import rejected_judged_finding
from hw_checker.judge.validators.base import Rejection
from tests.unit.domain import builders
from tests.unit.storage import builders as storage_builders


def llm(finding_id: str, severity: Severity = Severity.MAJOR, **extra: Any) -> Finding:
    return builders.finding(
        id=finding_id, severity=severity, message_en=f"Text of {finding_id}.", **extra
    )


def deterministic(finding_id: str) -> Finding:
    return builders.finding(
        id=finding_id, evidence=None, source=FindingSource.DETERMINISTIC, message_en="Plain."
    )


def accepted(finding: Finding, **extra: Any) -> JudgedFinding:
    return JudgedFinding(finding=finding, verdict=Verdict.ACCEPTED, reason="Fine.", **extra)


def judge_rejected(finding: Finding) -> JudgedFinding:
    return JudgedFinding(finding=finding, verdict=Verdict.REJECTED, reason="An allowed way.")


def validator_rejected(finding: Finding) -> JudgedFinding:
    return rejected_judged_finding(finding, Rejection(validator="quote", reason="no such text"))


def run(
    findings: tuple[Finding, ...] = (),
    judged: tuple[JudgedFinding, ...] = (),
    repo: str = "dana",
) -> RepoRunResult:
    base = storage_builders.failed_repo_run()
    return base.model_copy(
        update={
            "repo": builders.repo_target(repo_id=f"{repo}__api", owner=repo),
            "assignment_results": (AssignmentResult(assignment_id="hw03", findings=findings),),
            "judged_findings": judged,
        }
    )


def outcomes(changes: tuple[CandidateChange, ...]) -> dict[str, CandidateOutcome]:
    return {change.finding_id: change.outcome for change in changes}


def test_each_outcome() -> None:
    kept, waiting, by_judge = llm("c-1"), llm("c-2"), llm("c-3")
    by_validator = llm("c-4")
    diff = build_repo_diff(
        run(
            (kept, waiting),
            (accepted(kept), judge_rejected(by_judge), validator_rejected(by_validator)),
        )
    )

    assert outcomes(diff.candidates) == {
        "c-1": CandidateOutcome.ACCEPTED,
        "c-2": CandidateOutcome.NOT_JUDGED,
        "c-3": CandidateOutcome.REJECTED_BY_JUDGE,
        "c-4": CandidateOutcome.REJECTED_BY_VALIDATOR,
    }


def test_a_lowered_candidate_shows_the_new_severity() -> None:
    finding = llm("c-1", Severity.CRITICAL)

    [change] = build_repo_diff(
        run((finding,), (accepted(finding, adjusted_severity=Severity.MINOR),))
    ).candidates

    assert (change.original_severity, change.severity) == (Severity.CRITICAL, Severity.MINOR)
    assert (change.lowered, change.reworded) == (True, False)
    assert change.message == change.original_message


def test_a_reworded_candidate_keeps_the_original_message_too() -> None:
    finding = llm("c-1")

    [change] = build_repo_diff(
        run((finding,), (accepted(finding, edited_message="Clearer."),))
    ).candidates

    assert (change.message, change.original_message) == ("Clearer.", "Text of c-1.")
    assert (change.lowered, change.reworded) == (False, True)


def test_an_edited_message_equal_to_the_original_is_not_a_rewording() -> None:
    finding = llm("c-1")

    [change] = build_repo_diff(
        run((finding,), (accepted(finding, edited_message=finding.message_en),))
    ).candidates

    assert change.reworded is False


def test_lowered_and_reworded_counts_in_both() -> None:
    finding = llm("c-1")
    judged = accepted(finding, adjusted_severity=Severity.MINOR, edited_message="Clearer.")

    diff = build_round_diff("run-1", [run((finding,), (judged,))])

    assert (diff.totals.lowered, diff.totals.reworded, diff.totals.accepted_unchanged) == (1, 1, 0)
    assert diff.totals.accepted == 1
    assert diff.rates.lowered == diff.rates.reworded == 1.0


def test_a_rejected_candidate_is_never_lowered_or_reworded() -> None:
    finding = llm("c-1")

    [change] = build_repo_diff(run((finding,), (judge_rejected(finding),))).candidates

    assert (change.lowered, change.reworded, change.severity) == (False, False, finding.severity)
    assert change.reason == "An allowed way."


def test_the_candidate_shows_the_evidence_of_the_finding() -> None:
    finding = llm("c-1")

    [change] = build_repo_diff(run((finding,))).candidates

    assert finding.evidence is not None
    assert (change.file_path, change.line_start, change.line_end, change.quote) == (
        finding.evidence.file_path,
        finding.evidence.line_start,
        finding.evidence.line_end,
        finding.evidence.quote,
    )
    assert change.reason is None


def test_deterministic_findings_are_never_candidates() -> None:
    plain = deterministic("d-1")
    stray = JudgedFinding(finding=plain, verdict=Verdict.REJECTED, reason="x")

    diff = build_repo_diff(run((plain,), (stray,)))

    assert diff.candidates == ()


def test_validator_only_rejections_come_after_the_findings() -> None:
    first, second = llm("c-1"), llm("c-3")
    only_verdict = llm("c-2")

    diff = build_repo_diff(
        run((first, second), (validator_rejected(only_verdict), accepted(second)))
    )

    assert [change.finding_id for change in diff.candidates] == ["c-1", "c-3", "c-2"]
    assert diff.candidates[-1].outcome is CandidateOutcome.REJECTED_BY_VALIDATOR


def test_each_id_appears_once_and_the_first_verdict_wins() -> None:
    finding = llm("c-1")

    diff = build_repo_diff(run((finding, finding), (judge_rejected(finding), accepted(finding))))

    assert [change.outcome for change in diff.candidates] == [CandidateOutcome.REJECTED_BY_JUDGE]


def test_the_totals_and_rates_of_a_round() -> None:
    a, b, c, d = llm("c-1"), llm("c-2"), llm("c-3"), llm("c-4")
    first = run((a, b), (accepted(a), validator_rejected(c)), repo="dana")
    second = run((d,), (), repo="noa")
    empty = run((deterministic("d-1"),), repo="lea")

    diff = build_round_diff("run-1", [first, second, empty])

    totals = diff.totals
    assert (totals.candidates, totals.rejected_by_validator, totals.rejected_by_judge) == (4, 1, 0)
    assert (totals.accepted, totals.accepted_unchanged, totals.not_judged) == (1, 1, 2)
    assert (totals.repos_with_candidates, totals.repos_with_not_judged) == (2, 2)
    assert diff.rates.not_judged == 0.5
    assert diff.rates.rejected_by_validator == 0.25
    assert [repo.repo_id for repo in diff.repos] == ["dana__api", "noa__api", "lea__api"]
    assert diff.run_id == "run-1"


@pytest.mark.parametrize("runs", [[], [run((deterministic("d-1"),))]])
def test_no_candidates_means_zero_totals_and_rates(runs: list[RepoRunResult]) -> None:
    diff = build_round_diff("run-1", runs)

    assert diff.totals.candidates == 0
    assert diff.totals.repos_with_candidates == 0
    assert diff.rates.not_judged == 0.0
    assert diff.rates.accepted_unchanged == 0.0


def test_the_inputs_are_not_changed() -> None:
    finding = llm("c-1")
    original = run((finding,), (accepted(finding, edited_message="Clearer."),))
    snapshot = original.model_copy(deep=True)

    build_round_diff("run-1", [original])

    assert original == snapshot
