"""The effective view of a repo run (made-up data)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hw_checker.domain import (
    AssignmentResult,
    EditAction,
    Finding,
    FindingSource,
    JudgedFinding,
    NotEvaluated,
    NotEvaluatedReason,
    ReportEdit,
    RepoRunResult,
    Severity,
    Verdict,
)
from hw_checker.domain.effective_run import effective_run
from hw_checker.domain.errors import ReviewError
from tests.unit.domain import builders
from tests.unit.reporting import reports_data
from tests.unit.storage import builders as storage_builders

START = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)


def llm(finding_id: str, requirement_id: str = "hw03-r2", **extra: Any) -> Finding:
    return builders.finding(
        id=finding_id, requirement_id=requirement_id, message_en=f"Text of {finding_id}.", **extra
    )


def deterministic(finding_id: str, requirement_id: str = "hw03-r1") -> Finding:
    return builders.finding(
        id=finding_id,
        requirement_id=requirement_id,
        message_en=f"Text of {finding_id}.",
        evidence=None,
        source=FindingSource.DETERMINISTIC,
    )


def verdict(finding: Finding, outcome: Verdict = Verdict.ACCEPTED, **extra: Any) -> JudgedFinding:
    return JudgedFinding(finding=finding, verdict=outcome, reason="Because.", **extra)


def run(
    findings: tuple[Finding, ...],
    judged: tuple[JudgedFinding, ...] = (),
    not_evaluated: tuple[NotEvaluated, ...] = (),
) -> RepoRunResult:
    return builders_run(
        (AssignmentResult(assignment_id="hw03", findings=findings, not_evaluated=not_evaluated),),
        judged,
    )


def builders_run(
    results: tuple[AssignmentResult, ...], judged: tuple[JudgedFinding, ...] = ()
) -> RepoRunResult:
    base = storage_builders.failed_repo_run()
    return base.model_copy(update={"assignment_results": results, "judged_findings": judged})


_counter = 0


def edit(action: EditAction, finding_id: str, **extra: Any) -> ReportEdit:
    global _counter
    _counter += 1
    return ReportEdit(
        edit_id=f"e-{_counter}",
        repo_run_id="run-1/noa__api",
        finding_id=finding_id,
        action=action,
        actor="dev",
        created_at=START + timedelta(minutes=_counter),
        **extra,
    )


def shown(result: RepoRunResult) -> list[Finding]:
    return [finding for item in result.assignment_results for finding in item.findings]


def test_a_run_with_nothing_to_apply_comes_out_equal() -> None:
    original = run((deterministic("d-1"), deterministic("d-2", "hw03-r3")))

    assert effective_run(original) == original


def deterministic_only(original: RepoRunResult) -> RepoRunResult:
    """The run as today's rounds store it: no reviewer, so no llm finding and no verdict."""
    return original.model_copy(
        update={
            "judged_findings": (),
            "assignment_results": tuple(
                AssignmentResult(
                    assignment_id=item.assignment_id,
                    findings=tuple(
                        finding.model_copy(update={"source": FindingSource.DETERMINISTIC})
                        for finding in item.findings
                    ),
                    not_evaluated=item.not_evaluated,
                )
                for item in original.assignment_results
            ),
        }
    )


@pytest.mark.parametrize(
    "original",
    [
        deterministic_only(reports_data.full_repo_run()),
        deterministic_only(storage_builders.failed_repo_run()),
        deterministic_only(storage_builders.proposal_repo_run()),
        deterministic_only(storage_builders.repo_run_with_findings()),
    ],
)
def test_the_existing_run_fixtures_with_no_llm_data_come_out_equal(
    original: RepoRunResult,
) -> None:
    assert effective_run(original) == original


def test_an_accepted_llm_finding_shows_the_judges_severity_and_message() -> None:
    finding = llm("c-1", severity=Severity.CRITICAL)
    judged = verdict(finding, adjusted_severity=Severity.MINOR, edited_message="A clearer text.")

    [item] = shown(effective_run(run((finding,), (judged,))))

    assert (item.severity, item.message_en) == (Severity.MINOR, "A clearer text.")
    assert item.id == "c-1"
    assert item.evidence == finding.evidence


def test_a_judge_rejected_finding_makes_its_requirement_pass() -> None:
    finding = llm("c-1")

    effective = effective_run(run((finding,), (verdict(finding, Verdict.REJECTED),)))

    assert shown(effective) == []
    assert effective.assignment_results[0].not_evaluated == ()


def test_a_requirement_with_only_not_judged_findings_gets_the_not_judged_reason() -> None:
    result = effective_run(run((llm("c-1"), llm("c-2"))))

    assert shown(result) == []
    assert result.assignment_results[0].not_evaluated == (
        NotEvaluated(
            requirement_id="hw03-r2",
            reason=NotEvaluatedReason.NOT_JUDGED,
            detail="2 candidate(s)",
        ),
    )


def test_a_requirement_with_a_shown_finding_gets_no_not_judged_reason() -> None:
    accepted, waiting = llm("c-1"), llm("c-2")

    result = effective_run(run((accepted, waiting), (verdict(accepted),)))

    assert [finding.id for finding in shown(result)] == ["c-1"]
    assert result.assignment_results[0].not_evaluated == ()


def test_a_deterministic_finding_on_the_requirement_blocks_the_not_judged_reason() -> None:
    result = effective_run(run((deterministic("d-1", "hw03-r2"), llm("c-1"))))

    assert [finding.id for finding in shown(result)] == ["d-1"]
    assert result.assignment_results[0].not_evaluated == ()


def test_an_existing_not_evaluated_entry_is_kept_and_not_doubled() -> None:
    entry = NotEvaluated(requirement_id="hw03-r2", reason=NotEvaluatedReason.BUILD_FAILED)

    result = effective_run(run((), not_evaluated=(entry,)))

    assert result.assignment_results[0].not_evaluated == (entry,)


def test_a_rejected_finding_next_to_a_not_judged_one_gets_no_not_judged_reason() -> None:
    rejected, waiting = llm("c-1"), llm("c-2")

    result = effective_run(run((rejected, waiting), (verdict(rejected, Verdict.REJECTED),)))

    assert result.assignment_results[0].not_evaluated == ()


def test_a_removed_and_a_restored_finding() -> None:
    finding = llm("c-1")
    judged = (verdict(finding, Verdict.REJECTED),)
    original = run((finding,), judged)

    gone = effective_run(run((deterministic("d-1"),)), [edit(EditAction.REMOVE, "d-1")])
    back = effective_run(original, [edit(EditAction.RESTORE, "c-1")])

    assert shown(gone) == []
    assert [item.id for item in shown(back)] == ["c-1"]
    assert shown(back)[0].severity is finding.severity


def test_a_set_severity_edit_and_a_deterministic_finding_with_an_edit() -> None:
    finding = deterministic("d-1")

    result = effective_run(
        run((finding,)),
        [
            edit(EditAction.SET_SEVERITY, "d-1", after_severity=Severity.CRITICAL),
            edit(EditAction.REWORD, "d-1", after_message="Reworded by hand."),
        ],
    )

    [item] = shown(result)
    assert (item.severity, item.message_en) == (Severity.CRITICAL, "Reworded by hand.")


def test_a_bad_edit_raises_review_error() -> None:
    with pytest.raises(ReviewError):
        effective_run(run((llm("c-1"),)), [edit(EditAction.REMOVE, "nope")])


def test_duplicate_findings_and_verdicts_are_dropped_the_first_wins() -> None:
    first = llm("c-1", severity=Severity.MAJOR)
    other_result = AssignmentResult(assignment_id="hw04", findings=(first,))
    original = builders_run(
        (AssignmentResult(assignment_id="hw03", findings=(first, first)), other_result),
        (verdict(first, adjusted_severity=Severity.MINOR), verdict(first, Verdict.REJECTED)),
    )

    result = effective_run(original)

    assert [len(item.findings) for item in result.assignment_results] == [1, 0]
    assert result.assignment_results[0].findings[0].severity is Severity.MINOR


def test_the_other_fields_are_unchanged_and_the_input_is_not_changed() -> None:
    finding = llm("c-1")
    judged = (verdict(finding, Verdict.REJECTED),)
    original = run((finding,), judged)
    snapshot = original.model_copy(deep=True)

    result = effective_run(original)

    assert original == snapshot
    assert result.judged_findings == judged
    assert result.execution == original.execution
    assert result.errors == original.errors
    assert result.repo_run_id == original.repo_run_id


def test_findings_keep_their_order_across_results() -> None:
    a, b = deterministic("d-1"), llm("c-1", "hw04-r1", assignment_id="hw04")
    original = builders_run(
        (
            AssignmentResult(assignment_id="hw03", findings=(a,)),
            AssignmentResult(assignment_id="hw04", findings=(b,)),
        ),
        (verdict(b),),
    )

    result = effective_run(original)

    assert [[f.id for f in item.findings] for item in result.assignment_results] == [
        ["d-1"],
        ["c-1"],
    ]


def test_the_effective_view_of_an_effective_view_is_the_same_view() -> None:
    """The fixer reads the effective results and the report applies `effective_run` again."""
    lowered = llm("lowered", "hw03-r1", severity=Severity.MAJOR)
    reworded = llm("reworded", "hw03-r2")
    judge_rejected = llm("judge-rejected", "hw03-r3")
    validator_rejected = llm("validator-rejected", "hw03-r4")
    not_judged = llm("not-judged", "hw03-r5")
    stored = run(
        (lowered, reworded, judge_rejected, not_judged),
        (
            verdict(lowered, adjusted_severity=Severity.MINOR),
            verdict(reworded, edited_message="Said better."),
            verdict(judge_rejected, Verdict.REJECTED),
            verdict(validator_rejected, Verdict.REJECTED),
        ),
    )

    once = effective_run(stored)
    twice = effective_run(once)

    assert twice == once
    assert once.assignment_results[0].findings[0].severity is Severity.MINOR
    assert {e.requirement_id: e.reason for e in once.assignment_results[0].not_evaluated} == {
        "hw03-r5": NotEvaluatedReason.NOT_JUDGED
    }
    assert [f.message_en for f in once.assignment_results[0].findings] == [
        "Text of lowered.",
        "Said better.",
    ]
