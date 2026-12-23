import pytest

from hw_checker.domain import Finding, FindingSource, Severity, Verdict
from hw_checker.judge.registry import default_validators, rejected_judged_finding, run_validators
from hw_checker.judge.validators.base import Rejection, ValidationContext
from tests.unit.judge.builders import context, evidence, finding, round_requirement


class RecordingValidator:
    """Rejects the findings whose id it is told to, and remembers every call."""

    def __init__(self, name: str, reject: set[str], calls: list[tuple[str, str]]) -> None:
        self.name = name
        self.reject = reject
        self.calls = calls

    def validate(self, finding: Finding, context: ValidationContext) -> Rejection | None:
        self.calls.append((self.name, finding.id))
        if finding.id in self.reject:
            return Rejection(validator=self.name, reason=f"{finding.id} refused")
        return None


def test_default_validators_run_in_the_documented_order() -> None:
    assert [item.name for item in default_validators()] == [
        "evidence_exists",
        "quote_matches",
        "requirement_in_scope",
        "severity_within_requirement",
        "not_duplicate",
    ]


def test_a_sound_candidate_is_accepted() -> None:
    outcome = run_validators([finding()], context())

    assert outcome.accepted == (finding(),)
    assert outcome.rejected == ()


def test_no_candidates_give_an_empty_outcome() -> None:
    outcome = run_validators([], context())

    assert outcome.accepted == ()
    assert outcome.rejected == ()


def test_validators_run_in_order_and_stop_at_the_first_rejection() -> None:
    calls: list[tuple[str, str]] = []
    validators = [
        RecordingValidator("first", {"f-2"}, calls),
        RecordingValidator("second", {"f-2", "f-3"}, calls),
        RecordingValidator("third", set(), calls),
    ]

    outcome = run_validators(
        [finding(id="f-1"), finding(id="f-2"), finding(id="f-3")], context(), validators
    )

    assert calls == [
        ("first", "f-1"),
        ("second", "f-1"),
        ("third", "f-1"),
        ("first", "f-2"),
        ("first", "f-3"),
        ("second", "f-3"),
    ]
    assert [item.id for item in outcome.accepted] == ["f-1"]
    assert [(item.rejection.validator, item.judged.finding.id) for item in outcome.rejected] == [
        ("first", "f-2"),
        ("second", "f-3"),
    ]


def test_the_first_failing_default_validator_is_the_one_reported() -> None:
    both_bad = finding(requirement_id="hw03-r9", evidence=evidence(file_path="Missing.cs"))

    outcome = run_validators([both_bad], context())

    assert [item.rejection.validator for item in outcome.rejected] == ["evidence_exists"]


def test_duplicates_are_found_across_the_candidates_of_one_run() -> None:
    first = finding(id="f-1", message_en="One.", evidence=evidence(line_start=5, line_end=6))
    overlapping = finding(id="f-2", message_en="Two.", evidence=evidence(line_start=6, line_end=6))
    same_message = finding(
        id="f-3",
        message_en="ONE.",
        evidence=evidence(line_start=1, line_end=1, quote="public class ItemsController"),
    )
    other = finding(
        id="f-4",
        message_en="Four.",
        evidence=evidence(line_start=1, line_end=1, quote="public class ItemsController"),
    )

    outcome = run_validators([first, overlapping, same_message, other], context())

    assert [item.id for item in outcome.accepted] == ["f-1", "f-4"]
    assert [item.judged.finding.id for item in outcome.rejected] == ["f-2", "f-3"]
    assert all(item.rejection.validator == "not_duplicate" for item in outcome.rejected)


def test_findings_accepted_before_the_run_count_for_the_duplicate_rule() -> None:
    earlier = finding(id="f-0", source=FindingSource.DETERMINISTIC)

    outcome = run_validators([finding(id="f-1")], context(accepted=(earlier,)))

    assert outcome.accepted == ()
    assert outcome.rejected[0].rejection.validator == "not_duplicate"


def test_the_callers_context_is_not_changed_by_the_run() -> None:
    caller = context()

    run_validators([finding()], caller)

    assert caller.accepted == ()


def test_a_bad_candidate_never_raises() -> None:
    bad = [
        finding(id="f-1", evidence=evidence(file_path="Missing.cs")),
        finding(id="f-2", requirement_id="hw03-r9"),
        finding(id="f-3", assignment_id="hw04"),
    ]

    outcome = run_validators(bad, context())

    assert outcome.accepted == ()
    assert len(outcome.rejected) == 3


def test_a_validator_bug_is_not_swallowed() -> None:
    class Broken:
        name = "broken"

        def validate(self, finding: Finding, context: ValidationContext) -> Rejection | None:
            raise RuntimeError("bug")

    with pytest.raises(RuntimeError, match="bug"):
        run_validators([finding()], context(), [Broken()])


def test_a_rejection_becomes_a_rejected_judged_finding() -> None:
    candidate = finding(severity=Severity.MAJOR)
    rounds = (round_requirement(severity=Severity.MINOR),)

    outcome = run_validators([candidate], context(requirements=rounds))

    judged = outcome.rejected[0].judged
    assert judged.finding == candidate
    assert judged.verdict is Verdict.REJECTED
    assert judged.adjusted_severity is Severity.MAJOR
    assert judged.reason == (
        "validator: severity_within_requirement: severity major is higher than the "
        "requirement's minor"
    )


def test_rejected_judged_finding_uses_the_prefix_name_and_reason() -> None:
    judged = rejected_judged_finding(finding(), Rejection(validator="x", reason="why"))

    assert judged.reason == "validator: x: why"
