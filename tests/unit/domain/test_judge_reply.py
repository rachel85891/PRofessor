"""The judge's reply models: loose parsing, frozen."""

import pytest
from pydantic import ValidationError

from hw_checker.domain import JudgeOutcome, JudgeReply, JudgeVerdictItem


def test_an_item_needs_only_a_label_a_decision_and_a_reason() -> None:
    parsed = JudgeReply.model_validate(
        {"verdicts": [{"candidate": "c1", "decision": "accept", "reason": ""}]}
    )

    (item,) = parsed.verdicts
    assert (item.severity, item.message) == (None, None)


def test_an_item_accepts_any_text_for_decision_and_severity() -> None:
    item = JudgeVerdictItem(candidate="x", decision="maybe", reason="r", severity="huge")

    assert item.decision == "maybe"


def test_a_reply_without_verdicts_is_not_a_reply() -> None:
    with pytest.raises(ValidationError):
        JudgeReply.model_validate({})


def test_the_models_are_frozen() -> None:
    item = JudgeVerdictItem(candidate="c1", decision="accept", reason="ok")
    with pytest.raises(ValidationError):
        item.decision = "reject"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        JudgeOutcome().dropped = ("x",)  # type: ignore[misc]


def test_an_empty_outcome_has_no_verdicts_dropped_or_usage() -> None:
    outcome = JudgeOutcome()

    assert (outcome.verdicts, outcome.dropped, outcome.usage) == ((), (), None)
