import pytest

from hw_checker.domain import RequirementKind, Severity
from hw_checker.judge.validators.scope import RequirementInScope, SeverityWithinRequirement
from tests.unit.judge.builders import context, finding, round_requirement


def test_a_code_requirement_of_its_assignment_is_in_scope() -> None:
    assert RequirementInScope().validate(finding(), context()) is None


SCOPE_FAILURES = {
    "unknown requirement": (finding(requirement_id="hw03-r9"), "hw03-r9 is not in this round"),
    "other assignment": (
        finding(assignment_id="hw04"),
        "belongs to assignment hw03, not hw04",
    ),
}


@pytest.mark.parametrize("name", SCOPE_FAILURES)
def test_requirement_out_of_scope_is_rejected(name: str) -> None:
    candidate, expected = SCOPE_FAILURES[name]

    rejection = RequirementInScope().validate(candidate, context())

    assert rejection is not None
    assert rejection.validator == "requirement_in_scope"
    assert expected in rejection.reason


@pytest.mark.parametrize(
    "kind", [kind for kind in RequirementKind if kind is not RequirementKind.CODE]
)
def test_a_requirement_of_another_kind_is_rejected(kind: RequirementKind) -> None:
    rounds = (round_requirement(kind=kind),)

    rejection = RequirementInScope().validate(finding(), context(requirements=rounds))

    assert rejection is not None
    assert f"is of kind {kind.value}" in rejection.reason


SEVERITIES = [
    (Severity.MINOR, Severity.MINOR, True),
    (Severity.MINOR, Severity.MAJOR, True),
    (Severity.MINOR, Severity.CRITICAL, True),
    (Severity.MAJOR, Severity.MAJOR, True),
    (Severity.MAJOR, Severity.CRITICAL, True),
    (Severity.CRITICAL, Severity.CRITICAL, True),
    (Severity.MAJOR, Severity.MINOR, False),
    (Severity.CRITICAL, Severity.MINOR, False),
    (Severity.CRITICAL, Severity.MAJOR, False),
]


@pytest.mark.parametrize(("found", "limit", "passes"), SEVERITIES)
def test_severity_is_checked_against_the_requirement(
    found: Severity, limit: Severity, passes: bool
) -> None:
    rounds = (round_requirement(severity=limit),)

    rejection = SeverityWithinRequirement().validate(
        finding(severity=found), context(requirements=rounds)
    )

    assert (rejection is None) is passes
    if rejection is not None:
        assert rejection.validator == "severity_within_requirement"
        assert rejection.reason == (
            f"severity {found.value} is higher than the requirement's {limit.value}"
        )


def test_severity_of_an_unknown_requirement_is_rejected() -> None:
    rejection = SeverityWithinRequirement().validate(finding(requirement_id="hw03-r9"), context())

    assert rejection is not None
    assert "hw03-r9 is not in this round" in rejection.reason
