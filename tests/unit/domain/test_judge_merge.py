"""Merging the reviewer's candidates into a repo's results (made-up data)."""

import pytest

from hw_checker.domain import AssignmentResult, Finding, JudgedFinding, NotEvaluated, Verdict
from hw_checker.domain.findings import FindingSource
from hw_checker.domain.judge_merge import dedupe_judged, merge_review
from hw_checker.domain.run import NotEvaluatedReason
from tests.unit.domain import builders

AWAITING = NotEvaluatedReason.AWAITING_REVIEWER


def awaiting(requirement_id: str) -> NotEvaluated:
    return NotEvaluated(requirement_id=requirement_id, reason=AWAITING)


def candidate(
    finding_id: str, requirement_id: str = "hw03-r2", assignment_id: str = "hw03"
) -> Finding:
    return builders.finding(
        id=finding_id, requirement_id=requirement_id, assignment_id=assignment_id
    )


def deterministic(finding_id: str, requirement_id: str, assignment_id: str = "hw03") -> Finding:
    return builders.finding(
        id=finding_id,
        requirement_id=requirement_id,
        assignment_id=assignment_id,
        evidence=None,
        source=FindingSource.DETERMINISTIC,
    )


def results() -> tuple[AssignmentResult, ...]:
    return (
        AssignmentResult(
            assignment_id="hw03",
            findings=(deterministic("d-1", "hw03-r1"),),
            not_evaluated=(
                awaiting("hw03-r2"),
                awaiting("hw03-r3"),
                NotEvaluated(requirement_id="hw03-r4", reason=NotEvaluatedReason.BUILD_FAILED),
            ),
        ),
        AssignmentResult(assignment_id="hw04", not_evaluated=(awaiting("hw04-r1"),)),
    )


def reasons(result: AssignmentResult) -> dict[str, NotEvaluatedReason]:
    return {entry.requirement_id: entry.reason for entry in result.not_evaluated}


def test_a_candidate_is_placed_after_the_existing_findings() -> None:
    merged = merge_review(results(), [candidate("c-1")], checked=[])

    first = merged.results[0]
    assert [finding.id for finding in first.findings] == ["d-1", "c-1"]
    assert merged.placed == (candidate("c-1"),)
    assert merged.unplaced == ()


def test_a_placed_candidate_removes_the_awaiting_entry_of_its_requirement_only() -> None:
    merged = merge_review(results(), [candidate("c-1", "hw03-r2")], checked=[])

    assert reasons(merged.results[0]) == {
        "hw03-r3": AWAITING,
        "hw03-r4": NotEvaluatedReason.BUILD_FAILED,
    }


def test_checked_requirements_lose_the_awaiting_entry_with_or_without_candidates() -> None:
    merged = merge_review(
        results(), [candidate("c-1", "hw03-r2")], checked=["hw03-r2", "hw03-r3", "hw04-r1"]
    )

    assert reasons(merged.results[0]) == {"hw03-r4": NotEvaluatedReason.BUILD_FAILED}
    assert merged.results[1].not_evaluated == ()


def test_silence_keeps_the_awaiting_entry() -> None:
    merged = merge_review(results(), [], checked=["hw03-r2"])

    assert reasons(merged.results[0])["hw03-r3"] is AWAITING
    assert reasons(merged.results[1]) == {"hw04-r1": AWAITING}


def test_other_reasons_are_never_touched_even_when_checked() -> None:
    merged = merge_review(results(), [], checked=["hw03-r4"])

    assert reasons(merged.results[0])["hw03-r4"] is NotEvaluatedReason.BUILD_FAILED


def test_candidates_of_other_assignments_go_to_their_own_result() -> None:
    merged = merge_review(
        results(), [candidate("c-1", "hw04-r1", "hw04"), candidate("c-2", "hw03-r3")], checked=[]
    )

    assert [finding.id for finding in merged.results[1].findings] == ["c-1"]
    assert [finding.id for finding in merged.results[0].findings] == ["d-1", "c-2"]
    assert [finding.id for finding in merged.placed] == ["c-1", "c-2"]


def test_several_candidates_on_one_requirement_keep_their_order() -> None:
    merged = merge_review(results(), [candidate("c-2"), candidate("c-1")], checked=[])

    assert [finding.id for finding in merged.results[0].findings] == ["d-1", "c-2", "c-1"]


@pytest.mark.parametrize(
    "stray",
    [
        candidate("c-1", "hw03-r2", "hw09"),  # no result for the assignment
        candidate("c-1", "hw03-r4"),  # not awaiting the reviewer
        candidate("c-1", "hw03-r1"),  # already failing (passed or failed: not awaiting)
        candidate("c-1", "hw03-r9"),  # not a requirement of the result
    ],
)
def test_other_candidates_are_unplaced_and_never_added(stray: Finding) -> None:
    merged = merge_review(results(), [stray], checked=[])

    assert merged.results == results()
    assert merged.placed == ()
    assert merged.unplaced == (stray,)


def test_a_duplicate_id_is_dropped_and_the_first_wins() -> None:
    first = candidate("c-1", "hw03-r2")
    second = candidate("c-1", "hw03-r3")

    merged = merge_review(results(), [first, second], checked=[])

    assert merged.placed == (first,)
    assert merged.unplaced == ()
    assert reasons(merged.results[0])["hw03-r3"] is AWAITING


def test_a_candidate_with_the_id_of_an_existing_finding_is_unplaced() -> None:
    clash = candidate("d-1", "hw03-r2")

    merged = merge_review(results(), [clash], checked=[])

    assert merged.unplaced == (clash,)
    assert [finding.id for finding in merged.results[0].findings] == ["d-1"]


def test_the_requirement_is_never_both_failing_and_not_evaluated() -> None:
    merged = merge_review(results(), [candidate("c-1", "hw03-r2")], checked=[])

    for result in merged.results:
        failing = {finding.requirement_id for finding in result.findings}
        assert failing.isdisjoint(entry.requirement_id for entry in result.not_evaluated)


def test_results_nothing_changed_in_are_the_same_objects() -> None:
    original = results()

    merged = merge_review(original, [candidate("c-1")], checked=[])

    assert merged.results[1] is original[1]
    assert merged.results[0] is not original[0]


def test_the_inputs_are_not_changed() -> None:
    original = results()
    snapshot = [item.model_copy(deep=True) for item in original]
    candidates = [candidate("c-1"), candidate("c-1"), candidate("c-2", "hw04-r1", "hw04")]
    checked = ["hw03-r3"]

    merge_review(original, candidates, checked)

    assert list(original) == snapshot
    assert len(candidates) == 3
    assert checked == ["hw03-r3"]


def test_empty_inputs_and_an_unknown_checked_id_are_fine() -> None:
    assert merge_review((), (), ()).results == ()
    assert merge_review((), [candidate("c-1")], ["nobody"]).unplaced == (candidate("c-1"),)
    assert merge_review(results(), (), ["nobody-asked"]).results == results()


def judged(finding_id: str, reason: str) -> JudgedFinding:
    return JudgedFinding(finding=candidate(finding_id), verdict=Verdict.REJECTED, reason=reason)


def test_dedupe_judged_keeps_the_first_verdict_of_each_finding() -> None:
    verdicts = [judged("c-1", "first"), judged("c-2", "other"), judged("c-1", "second")]

    unique = dedupe_judged(verdicts)

    assert [(item.finding.id, item.reason) for item in unique] == [
        ("c-1", "first"),
        ("c-2", "other"),
    ]
    assert len(verdicts) == 3


def test_dedupe_judged_of_nothing_is_nothing() -> None:
    assert dedupe_judged(()) == ()
