"""The reviewer's loose reply models."""

from typing import Any

import pytest
from pydantic import ValidationError

from hw_checker.domain import ReviewerCandidate, ReviewerOutcome, ReviewerReply

CANDIDATE: dict[str, Any] = {
    "requirement_id": "r1",
    "file": "A.cs",
    "line_start": 3,
    "line_end": 2,
    "quote": "",
    "severity": "whatever",
    "message": "A.cs is odd.",
    "confidence": 7.5,
}


def test_a_candidate_is_loose_so_one_bad_one_does_not_fail_the_reply() -> None:
    reply = ReviewerReply(candidates=(ReviewerCandidate(**CANDIDATE),), checked=("r1",))

    assert reply.candidates[0].confidence == 7.5


def test_a_candidate_with_a_missing_field_is_refused() -> None:
    with pytest.raises(ValidationError):
        ReviewerCandidate(**{k: v for k, v in CANDIDATE.items() if k != "quote"})


def test_an_empty_outcome_has_no_usage() -> None:
    assert ReviewerOutcome().usage is None
