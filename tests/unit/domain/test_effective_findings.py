from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hw_checker.domain import (
    EditAction,
    EffectiveFindings,
    Finding,
    FindingSource,
    JudgedFinding,
    ReportEdit,
    Severity,
    Verdict,
    compute_effective_findings,
)
from hw_checker.domain.errors import ReviewError
from tests.unit.domain import builders

START = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)


def llm(finding_id: str, severity: Severity = Severity.MAJOR) -> Finding:
    return builders.finding(
        id=finding_id,
        severity=severity,
        message_en=f"Original text of {finding_id}.",
    )


def deterministic(finding_id: str, severity: Severity = Severity.MAJOR) -> Finding:
    return builders.finding(
        id=finding_id,
        severity=severity,
        message_en=f"Original text of {finding_id}.",
        evidence=None,
        source=FindingSource.DETERMINISTIC,
    )


def verdict(finding: Finding, outcome: Verdict = Verdict.ACCEPTED, **extra: Any) -> JudgedFinding:
    return JudgedFinding(finding=finding, verdict=outcome, reason="Judge's reason", **extra)


class Edits:
    """Builds edits with a rising clock, so the saved order is the order built."""

    def __init__(self) -> None:
        self._count = 0

    def make(self, action: EditAction, finding_id: str, **extra: Any) -> ReportEdit:
        self._count += 1
        return ReportEdit(
            edit_id=f"e-{self._count}",
            repo_run_id="run-1/dana__api",
            finding_id=finding_id,
            action=action,
            actor="dev",
            created_at=START + timedelta(minutes=self._count),
            **extra,
        )

    def remove(self, finding_id: str) -> ReportEdit:
        return self.make(EditAction.REMOVE, finding_id)

    def restore(self, finding_id: str) -> ReportEdit:
        return self.make(EditAction.RESTORE, finding_id)

    def undo(self, finding_id: str) -> ReportEdit:
        return self.make(EditAction.UNDO, finding_id)

    def severity(self, finding_id: str, after: Severity) -> ReportEdit:
        return self.make(EditAction.SET_SEVERITY, finding_id, after_severity=after)

    def reword(self, finding_id: str, text: str) -> ReportEdit:
        return self.make(EditAction.REWORD, finding_id, after_message=text)


def shown_ids(result: EffectiveFindings) -> list[str]:
    return [item.finding.id for item in result.shown]


@pytest.fixture
def edits() -> Edits:
    return Edits()


# ---------------------------------------------------------------- base


def test_no_findings_gives_empty_buckets() -> None:
    assert compute_effective_findings([], [], []) == EffectiveFindings()


def test_a_deterministic_finding_is_shown_as_it_is() -> None:
    finding = deterministic("d-1", Severity.CRITICAL)

    result = compute_effective_findings([finding], [], [])

    (item,) = result.shown
    assert item.finding is finding
    assert (item.severity, item.message) == (Severity.CRITICAL, "Original text of d-1.")
    assert item.judged is None
    assert item.lowered_from is None
    assert item.original_message is None
    assert item.edited_by_user is False


def test_a_verdict_for_a_deterministic_finding_is_ignored() -> None:
    finding = deterministic("d-1")
    ignored = verdict(finding, Verdict.REJECTED)

    result = compute_effective_findings([finding], [ignored], [])

    assert shown_ids(result) == ["d-1"]
    assert result.rejected == ()


def test_an_accepted_llm_finding_is_shown() -> None:
    finding = llm("l-1")

    result = compute_effective_findings([finding], [verdict(finding)], [])

    (item,) = result.shown
    assert item.judged == verdict(finding)
    assert (item.severity, item.message) == (Severity.MAJOR, "Original text of l-1.")
    assert item.lowered_from is None
    assert item.original_message is None


def test_a_rejected_llm_finding_goes_to_the_rejected_bucket_with_the_reason() -> None:
    finding = llm("l-1")

    result = compute_effective_findings([finding], [verdict(finding, Verdict.REJECTED)], [])

    assert result.shown == ()
    (rejected,) = result.rejected
    assert rejected.finding is finding
    assert rejected.reason == "Judge's reason"


def test_an_llm_finding_without_a_verdict_is_not_judged() -> None:
    finding = llm("l-1")

    result = compute_effective_findings([finding], [], [])

    assert result.shown == ()
    assert result.not_judged == (finding,)


def test_verdicts_are_matched_by_finding_id_not_by_position() -> None:
    first, second = llm("l-1"), llm("l-2")

    result = compute_effective_findings([first, second], [verdict(second)], [])

    assert shown_ids(result) == ["l-2"]
    assert result.not_judged == (first,)


def test_a_verdict_for_an_unknown_finding_is_ignored() -> None:
    result = compute_effective_findings([llm("l-1")], [verdict(llm("other"))], [])

    assert result.shown == ()
    assert [item.id for item in result.not_judged] == ["l-1"]


def test_shown_findings_keep_the_order_of_the_raw_findings() -> None:
    findings = [llm("l-1"), deterministic("d-1"), llm("l-2"), deterministic("d-2")]
    verdicts = [verdict(findings[2]), verdict(findings[0])]

    result = compute_effective_findings(findings, verdicts, [])

    assert shown_ids(result) == ["l-1", "d-1", "l-2", "d-2"]


# ---------------------------------------------------------------- judge effect


def test_the_judge_lowering_a_severity_is_marked_with_the_original() -> None:
    finding = llm("l-1", Severity.CRITICAL)

    result = compute_effective_findings(
        [finding], [verdict(finding, adjusted_severity=Severity.MINOR)], []
    )

    (item,) = result.shown
    assert item.severity is Severity.MINOR
    assert item.lowered_from is Severity.CRITICAL
    assert item.finding.severity is Severity.CRITICAL


def test_the_judge_rewording_is_marked_with_the_original_text() -> None:
    finding = llm("l-1")

    result = compute_effective_findings(
        [finding], [verdict(finding, edited_message="Clearer text.")], []
    )

    (item,) = result.shown
    assert item.message == "Clearer text."
    assert item.original_message == "Original text of l-1."
    assert item.lowered_from is None


def test_a_judge_message_equal_to_the_original_is_not_marked_as_reworded() -> None:
    finding = llm("l-1")

    result = compute_effective_findings(
        [finding], [verdict(finding, edited_message="Original text of l-1.")], []
    )

    assert result.shown[0].original_message is None


# ---------------------------------------------------------------- developer edits


@pytest.mark.parametrize("kind", ["deterministic", "accepted"])
def test_remove_moves_a_shown_finding_to_removed_by_user(edits: Edits, kind: str) -> None:
    finding = deterministic("f-1") if kind == "deterministic" else llm("f-1")
    verdicts = [] if kind == "deterministic" else [verdict(finding)]

    result = compute_effective_findings([finding], verdicts, [edits.remove("f-1")])

    assert result.shown == ()
    (removed,) = result.removed_by_user
    assert removed.finding is finding
    assert removed.edited_by_user is True


def test_the_removed_bucket_keeps_what_was_shown_before_the_removal(edits: Edits) -> None:
    finding = llm("l-1", Severity.CRITICAL)
    judged = verdict(finding, adjusted_severity=Severity.MINOR)

    result = compute_effective_findings([finding], [judged], [edits.remove("l-1")])

    assert result.removed_by_user[0].severity is Severity.MINOR


def test_restore_brings_back_a_rejected_finding_with_its_original_values(edits: Edits) -> None:
    finding = llm("l-1", Severity.CRITICAL)
    rejected = verdict(finding, Verdict.REJECTED, adjusted_severity=Severity.MINOR)

    result = compute_effective_findings([finding], [rejected], [edits.restore("l-1")])

    assert result.rejected == ()
    (item,) = result.shown
    assert (item.severity, item.message) == (Severity.CRITICAL, "Original text of l-1.")
    assert item.edited_by_user is True
    assert item.judged == rejected


def test_restore_brings_back_a_not_judged_finding(edits: Edits) -> None:
    finding = llm("l-1")

    result = compute_effective_findings([finding], [], [edits.restore("l-1")])

    assert result.not_judged == ()
    assert shown_ids(result) == ["l-1"]
    assert result.shown[0].judged is None


def test_restore_brings_back_a_removed_finding_with_its_original_values(edits: Edits) -> None:
    finding = llm("l-1", Severity.CRITICAL)
    judged = verdict(finding, adjusted_severity=Severity.MINOR, edited_message="Reworded.")

    result = compute_effective_findings(
        [finding], [judged], [edits.remove("l-1"), edits.restore("l-1")]
    )

    (item,) = result.shown
    assert (item.severity, item.message) == (Severity.CRITICAL, "Original text of l-1.")
    assert item.lowered_from is None
    assert item.original_message is None
    assert result.removed_by_user == ()


def test_a_restored_finding_keeps_its_place_in_the_raw_order(edits: Edits) -> None:
    findings = [deterministic("d-1"), llm("l-1"), deterministic("d-2")]

    result = compute_effective_findings(findings, [], [edits.restore("l-1")])

    assert shown_ids(result) == ["d-1", "l-1", "d-2"]


def test_set_severity_can_lower_or_raise(edits: Edits) -> None:
    low, high = deterministic("d-1", Severity.MAJOR), deterministic("d-2", Severity.MINOR)

    result = compute_effective_findings(
        [low, high],
        [],
        [edits.severity("d-1", Severity.MINOR), edits.severity("d-2", Severity.CRITICAL)],
    )

    assert [item.severity for item in result.shown] == [Severity.MINOR, Severity.CRITICAL]
    assert all(item.edited_by_user for item in result.shown)


def test_the_developer_may_raise_a_severity_the_judge_lowered(edits: Edits) -> None:
    finding = llm("l-1", Severity.MAJOR)
    judged = verdict(finding, adjusted_severity=Severity.MINOR)

    result = compute_effective_findings(
        [finding], [judged], [edits.severity("l-1", Severity.CRITICAL)]
    )

    (item,) = result.shown
    assert item.severity is Severity.CRITICAL
    assert item.lowered_from is Severity.MAJOR


def test_reword_sets_the_message(edits: Edits) -> None:
    result = compute_effective_findings(
        [deterministic("d-1")], [], [edits.reword("d-1", "Developer's words.")]
    )

    (item,) = result.shown
    assert item.message == "Developer's words."
    assert item.finding.message_en == "Original text of d-1."
    assert item.edited_by_user is True


def test_the_last_edit_wins(edits: Edits) -> None:
    result = compute_effective_findings(
        [deterministic("d-1", Severity.MAJOR)],
        [],
        [edits.severity("d-1", Severity.MINOR), edits.severity("d-1", Severity.CRITICAL)],
    )

    assert result.shown[0].severity is Severity.CRITICAL


def test_edits_of_different_findings_do_not_affect_each_other(edits: Edits) -> None:
    findings = [deterministic("d-1"), deterministic("d-2")]

    result = compute_effective_findings(
        findings, [], [edits.remove("d-2"), edits.reword("d-1", "New.")]
    )

    assert shown_ids(result) == ["d-1"]
    assert result.shown[0].message == "New."
    assert result.removed_by_user[0].message == "Original text of d-2."


def test_edit_order_matters(edits: Edits) -> None:
    findings = [deterministic("d-1")]
    removed_then_restored = [edits.remove("d-1"), edits.restore("d-1")]
    restored_first = [edits.restore("d-1")]

    assert shown_ids(compute_effective_findings(findings, [], removed_then_restored)) == ["d-1"]
    with pytest.raises(ReviewError):
        compute_effective_findings(findings, [], restored_first)


# ---------------------------------------------------------------- undo


def test_undo_cancels_a_removal(edits: Edits) -> None:
    result = compute_effective_findings(
        [deterministic("d-1")], [], [edits.remove("d-1"), edits.undo("d-1")]
    )

    assert shown_ids(result) == ["d-1"]
    assert result.shown[0].edited_by_user is False
    assert result.removed_by_user == ()


def test_undo_cancels_a_severity_change(edits: Edits) -> None:
    finding = deterministic("d-1", Severity.MAJOR)

    result = compute_effective_findings(
        [finding], [], [edits.severity("d-1", Severity.CRITICAL), edits.undo("d-1")]
    )

    assert result.shown[0].severity is Severity.MAJOR


def test_undo_cancels_a_restore_and_the_finding_goes_back_to_its_bucket(edits: Edits) -> None:
    finding = llm("l-1")

    result = compute_effective_findings([finding], [], [edits.restore("l-1"), edits.undo("l-1")])

    assert result.shown == ()
    assert result.not_judged == (finding,)


def test_two_undos_cancel_two_edits_like_a_stack(edits: Edits) -> None:
    finding = deterministic("d-1", Severity.MAJOR)
    result = compute_effective_findings(
        [finding],
        [],
        [
            edits.severity("d-1", Severity.CRITICAL),
            edits.reword("d-1", "New."),
            edits.undo("d-1"),
            edits.undo("d-1"),
        ],
    )

    (item,) = result.shown
    assert (item.severity, item.message, item.edited_by_user) == (
        Severity.MAJOR,
        "Original text of d-1.",
        False,
    )


def test_one_undo_cancels_only_the_latest_edit(edits: Edits) -> None:
    result = compute_effective_findings(
        [deterministic("d-1", Severity.MAJOR)],
        [],
        [
            edits.severity("d-1", Severity.CRITICAL),
            edits.reword("d-1", "New."),
            edits.undo("d-1"),
        ],
    )

    (item,) = result.shown
    assert (item.severity, item.message, item.edited_by_user) == (
        Severity.CRITICAL,
        "Original text of d-1.",
        True,
    )


def test_an_edit_after_an_undo_goes_on_the_stack_again(edits: Edits) -> None:
    result = compute_effective_findings(
        [deterministic("d-1", Severity.MAJOR)],
        [],
        [
            edits.severity("d-1", Severity.CRITICAL),
            edits.undo("d-1"),
            edits.severity("d-1", Severity.MINOR),
            edits.undo("d-1"),
        ],
    )

    assert result.shown[0].severity is Severity.MAJOR


def test_undo_of_a_removal_returns_the_judged_values(edits: Edits) -> None:
    finding = llm("l-1", Severity.CRITICAL)
    judged = verdict(finding, adjusted_severity=Severity.MINOR, edited_message="Reworded.")

    result = compute_effective_findings(
        [finding], [judged], [edits.remove("l-1"), edits.undo("l-1")]
    )

    (item,) = result.shown
    assert (item.severity, item.message) == (Severity.MINOR, "Reworded.")
    assert item.lowered_from is Severity.CRITICAL
    assert item.original_message == "Original text of l-1."


# ---------------------------------------------------------------- errors


def test_an_edit_for_an_unknown_finding_is_a_review_error(edits: Edits) -> None:
    with pytest.raises(ReviewError, match="unknown finding 'nope'"):
        compute_effective_findings([deterministic("d-1")], [], [edits.remove("nope")])


def test_restore_of_a_shown_finding_is_a_review_error(edits: Edits) -> None:
    with pytest.raises(ReviewError, match="nothing to restore"):
        compute_effective_findings([deterministic("d-1")], [], [edits.restore("d-1")])


@pytest.mark.parametrize("action", ["remove", "severity", "reword"])
def test_editing_a_finding_that_is_not_shown_is_a_review_error(edits: Edits, action: str) -> None:
    finding = llm("l-1")
    edit = {
        "remove": edits.remove("l-1"),
        "severity": edits.severity("l-1", Severity.MINOR),
        "reword": edits.reword("l-1", "Words."),
    }[action]

    with pytest.raises(ReviewError, match="not shown"):
        compute_effective_findings([finding], [], [edit])


def test_removing_a_removed_finding_is_a_review_error(edits: Edits) -> None:
    with pytest.raises(ReviewError, match="not shown"):
        compute_effective_findings(
            [deterministic("d-1")], [], [edits.remove("d-1"), edits.remove("d-1")]
        )


def test_undo_with_nothing_to_undo_is_a_review_error(edits: Edits) -> None:
    with pytest.raises(ReviewError, match="undoes nothing"):
        compute_effective_findings([deterministic("d-1")], [], [edits.undo("d-1")])


def test_one_undo_too_many_is_a_review_error(edits: Edits) -> None:
    with pytest.raises(ReviewError, match="undoes nothing"):
        compute_effective_findings(
            [deterministic("d-1")], [], [edits.remove("d-1"), edits.undo("d-1"), edits.undo("d-1")]
        )


def test_duplicate_finding_ids_are_a_review_error() -> None:
    with pytest.raises(ReviewError, match="two findings"):
        compute_effective_findings([deterministic("d-1"), deterministic("d-1")], [], [])


def test_duplicate_verdicts_for_one_finding_are_a_review_error() -> None:
    finding = llm("l-1")

    with pytest.raises(ReviewError, match="two verdicts"):
        compute_effective_findings(
            [finding], [verdict(finding), verdict(finding, Verdict.REJECTED)], []
        )


# ---------------------------------------------------------------- inputs untouched


def test_the_inputs_are_not_changed(edits: Edits) -> None:
    findings = [llm("l-1", Severity.CRITICAL), deterministic("d-1"), llm("l-2")]
    verdicts = [verdict(findings[0], adjusted_severity=Severity.MINOR, edited_message="Reworded.")]
    saved = [
        edits.severity("d-1", Severity.MINOR),
        edits.reword("d-1", "New."),
        edits.restore("l-2"),
    ]
    before = (list(findings), list(verdicts), list(saved))
    snapshot = ([f.model_dump() for f in findings], [v.model_dump() for v in verdicts])

    result = compute_effective_findings(findings, verdicts, saved)

    assert (findings, verdicts, saved) == before
    assert ([f.model_dump() for f in findings], [v.model_dump() for v in verdicts]) == snapshot
    assert result.shown[0].finding is findings[0]
    assert result.shown[0].finding.severity is Severity.CRITICAL
    assert result.shown[0].finding.message_en == "Original text of l-1."
