"""The rule-based adapter of the CandidateValidator port, with the real validators."""

from collections.abc import Sequence

from hw_checker.domain import (
    Assignment,
    CandidateValidation,
    Finding,
    RequirementKind,
    Severity,
    Verdict,
)
from hw_checker.judge.candidate_validator import RuleBasedCandidateValidator
from tests.fakes.files import FakeSourceFiles
from tests.unit.judge.builders import (
    CONTROLLER,
    ROOT,
    controller_bytes,
    evidence,
    finding,
    round_requirement,
)

_CODE = round_requirement().requirement
_BUILD = round_requirement("hw03-build", kind=RequirementKind.BUILD).requirement
_OTHER = round_requirement("hw04-r1", "hw04", severity=Severity.MINOR).requirement
HW03 = Assignment(id="hw03", order=3, title="Items", requirements=(_CODE, _BUILD))
HW04 = Assignment(id="hw04", order=4, title="Layers", requirements=(_OTHER,))


def _validate(
    candidates: Sequence[Finding],
    accepted: Sequence[Finding] = (),
    files: dict[str, bytes] | None = None,
) -> CandidateValidation:
    tree = {CONTROLLER: controller_bytes()} if files is None else files
    validator = RuleBasedCandidateValidator(FakeSourceFiles({ROOT: tree}))
    return validator.validate(ROOT, (HW03, HW04), candidates, accepted)


def test_a_sound_candidate_is_accepted() -> None:
    outcome = _validate([finding()])

    assert outcome.accepted == (finding(),)
    assert outcome.rejected == ()


def test_a_candidate_for_a_requirement_of_another_assignment_is_in_scope() -> None:
    other = finding(
        id="f-2", requirement_id="hw04-r1", assignment_id="hw04", severity=Severity.MINOR
    )

    assert _validate([other]).accepted == (other,)


def _reason(
    candidate: Finding, accepted: Sequence[Finding] = (), files: dict[str, bytes] | None = None
) -> str:
    outcome = _validate([candidate], accepted, files)
    assert outcome.accepted == ()
    (judged,) = outcome.rejected
    assert judged.verdict is Verdict.REJECTED
    assert judged.finding == candidate
    return judged.reason


def test_a_missing_file_is_rejected() -> None:
    assert _reason(finding(), files={}).startswith("validator: evidence_exists: ")


def test_a_quote_that_is_not_at_the_lines_is_rejected() -> None:
    candidate = finding(evidence=evidence(quote="return NotFound();"))

    assert _reason(candidate).startswith("validator: quote_matches: ")


def test_an_unknown_requirement_is_rejected() -> None:
    candidate = finding(requirement_id="hw09-zz")

    assert _reason(candidate).startswith("validator: requirement_in_scope: ")


def test_a_requirement_of_another_kind_is_rejected() -> None:
    candidate = finding(requirement_id="hw03-build")

    assert _reason(candidate).startswith("validator: requirement_in_scope: ")


def test_a_repeat_of_an_accepted_finding_is_a_duplicate() -> None:
    reason = _reason(finding(id="f-2"), accepted=(finding(id="f-1"),))

    assert reason.startswith("validator: not_duplicate: ")


def test_the_outcomes_keep_the_order_of_the_candidates() -> None:
    good, bad, good2 = (
        finding(
            id="f-1",
            evidence=evidence(line_start=1, line_end=1, quote="public class ItemsController"),
        ),
        finding(id="f-2", requirement_id="hw09-zz"),
        finding(id="f-3", message_en="A different message."),
    )

    outcome = _validate([good, bad, good2])

    assert [f.id for f in outcome.accepted] == ["f-1", "f-3"]
    assert [j.finding.id for j in outcome.rejected] == ["f-2"]
