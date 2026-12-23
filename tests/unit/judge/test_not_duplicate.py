from typing import Any

import pytest

from hw_checker.judge.validators.duplicates import NotDuplicate
from tests.unit.judge.builders import context, evidence, finding

ACCEPTED = finding(id="f-1", evidence=evidence(line_start=4, line_end=6))

DUPLICATES: dict[str, dict[str, Any]] = {
    "same range": {"evidence": evidence(line_start=4, line_end=6)},
    "inside the range": {"evidence": evidence(line_start=5, line_end=5)},
    "overlaps the end": {"evidence": evidence(line_start=6, line_end=8)},
    "overlaps the start": {"evidence": evidence(line_start=2, line_end=4)},
    "contains the range": {"evidence": evidence(line_start=1, line_end=8)},
    "same message in other case": {
        "evidence": evidence(file_path="Shop/Other.cs", line_start=1, line_end=1),
        "message_en": "THE ACTION RETURNS 200 WHEN THE ITEM IS MISSING.",
    },
    "same message with other spacing": {
        "evidence": evidence(line_start=8, line_end=8),
        "message_en": "  The action   returns 200\nwhen the item is missing. ",
    },
}


@pytest.mark.parametrize("name", DUPLICATES)
def test_a_repeat_of_an_accepted_finding_is_rejected(name: str) -> None:
    values = {"message_en": "Different words."} | DUPLICATES[name]
    candidate = finding(id="f-2", **values)

    rejection = NotDuplicate().validate(candidate, context(accepted=(ACCEPTED,)))

    assert rejection is not None
    assert rejection.validator == "not_duplicate"
    assert "f-1" in rejection.reason


NOT_DUPLICATES: dict[str, dict[str, Any]] = {
    "next line after the range": {"evidence": evidence(line_start=7, line_end=7)},
    "line before the range": {"evidence": evidence(line_start=1, line_end=3)},
    "same lines in another file": {"evidence": evidence(file_path="Shop/Other.cs")},
    "other requirement, same lines": {"requirement_id": "hw03-r3"},
    "other requirement, same message": {
        "requirement_id": "hw03-r3",
        "evidence": evidence(line_start=8, line_end=8),
        "message_en": "The action returns 200 when the item is missing.",
    },
}


@pytest.mark.parametrize("name", NOT_DUPLICATES)
def test_a_different_finding_passes(name: str) -> None:
    values = {"message_en": "Different words."} | NOT_DUPLICATES[name]
    candidate = finding(id="f-2", **values)

    assert NotDuplicate().validate(candidate, context(accepted=(ACCEPTED,))) is None


def test_nothing_accepted_means_nothing_to_repeat() -> None:
    assert NotDuplicate().validate(finding(), context()) is None


def test_the_first_accepted_finding_is_the_one_named() -> None:
    first = finding(id="f-1", message_en="One.", evidence=evidence(line_start=1, line_end=3))
    second = finding(id="f-2", message_en="Two.", evidence=evidence(line_start=1, line_end=3))
    candidate = finding(id="f-3", message_en="Three.", evidence=evidence(line_start=2, line_end=2))

    rejection = NotDuplicate().validate(candidate, context(accepted=(first, second)))

    assert rejection is not None
    assert "f-1" in rejection.reason
    assert rejection.reason.endswith("(overlapping lines)")
