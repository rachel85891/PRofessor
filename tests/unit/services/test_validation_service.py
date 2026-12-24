"""The validation service: what it passes to the validator and what it logs."""

import logging
from pathlib import Path

import pytest

from hw_checker.domain import AssignmentResult, CandidateValidation, JudgedFinding, Verdict
from hw_checker.services.validation import ValidationService
from tests.fakes.candidate_validation import FakeCandidateValidator
from tests.unit.domain import builders

ROOT = Path("work/repo")
QUOTE_TEXT = "STUDENT_QUOTE_TEXT"


def test_no_candidates_means_an_empty_outcome_and_no_call() -> None:
    validator = FakeCandidateValidator()

    outcome = ValidationService(validator).validate(ROOT, (), (), ())

    assert outcome == CandidateValidation()
    assert validator.calls == []


def test_the_findings_already_in_the_results_are_passed_as_accepted() -> None:
    existing = builders.finding(id="old-1")
    results = (
        AssignmentResult(assignment_id="hw03", findings=(existing,)),
        AssignmentResult(assignment_id="hw04"),
    )
    candidate = builders.finding(id="new-1", evidence=builders.evidence(line_start=1, line_end=1))
    validator = FakeCandidateValidator()

    outcome = ValidationService(validator).validate(ROOT, (), results, (candidate,))

    (call,) = validator.calls
    assert (call.root, call.candidates, call.accepted) == (ROOT, (candidate,), (existing,))
    assert outcome.accepted == (candidate,)


def test_the_validators_outcome_is_returned_as_it_is() -> None:
    candidate = builders.finding(id="new-1")
    rejected = JudgedFinding(
        finding=candidate, verdict=Verdict.REJECTED, reason="validator: not_duplicate: x"
    )
    scripted = CandidateValidation(rejected=(rejected,))

    outcome = ValidationService(FakeCandidateValidator(scripted)).validate(
        ROOT, (), (), (candidate,)
    )

    assert outcome is scripted


def test_only_counts_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    candidates = (builders.finding(id="a", evidence=builders.evidence(quote=QUOTE_TEXT)),)
    with caplog.at_level(logging.DEBUG):
        ValidationService(FakeCandidateValidator()).validate(ROOT, (), (), candidates)

    messages = [record.getMessage() for record in caplog.records]
    assert "Validation: 1 candidates, 1 accepted, 0 rejected" in messages
    assert all(QUOTE_TEXT not in message and "Controllers" not in message for message in messages)
