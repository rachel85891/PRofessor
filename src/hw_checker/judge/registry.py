"""The default validators in order, and the runner that applies them to candidate findings."""

from collections.abc import Iterable, Sequence
from dataclasses import replace

from hw_checker.domain import Finding, JudgedFinding, Verdict
from hw_checker.domain.base import DomainModel
from hw_checker.judge.validators.base import FindingValidator, Rejection, ValidationContext
from hw_checker.judge.validators.duplicates import NotDuplicate
from hw_checker.judge.validators.evidence import EvidenceExists
from hw_checker.judge.validators.quote import QuoteMatches
from hw_checker.judge.validators.scope import RequirementInScope, SeverityWithinRequirement

REJECTION_REASON_PREFIX = "validator"
"""Start of the reason stored with a finding a validator rejected."""


class RejectedCandidate(DomainModel):
    """A candidate a validator refused, with the judged finding that records it."""

    rejection: Rejection
    judged: JudgedFinding


class ValidationOutcome(DomainModel):
    """The candidates that passed every validator, and those that did not."""

    accepted: tuple[Finding, ...] = ()
    rejected: tuple[RejectedCandidate, ...] = ()


def default_validators() -> tuple[FindingValidator, ...]:
    """The validators in the order they run; duplicates last, so only sound findings count."""
    return (
        EvidenceExists(),
        QuoteMatches(),
        RequirementInScope(),
        SeverityWithinRequirement(),
        NotDuplicate(),
    )


def rejected_judged_finding(finding: Finding, rejection: Rejection) -> JudgedFinding:
    """The judged finding that records a validator's rejection (`validator: <name>: <reason>`)."""
    return JudgedFinding(
        finding=finding,
        verdict=Verdict.REJECTED,
        reason=f"{REJECTION_REASON_PREFIX}: {rejection.validator}: {rejection.reason}",
        adjusted_severity=finding.severity,
    )


def run_validators(
    candidates: Iterable[Finding],
    context: ValidationContext,
    validators: Sequence[FindingValidator] | None = None,
) -> ValidationOutcome:
    """Apply the validators in order to each candidate, stopping at its first rejection.

    A candidate that passes joins the accepted findings the next candidates are compared
    with. `context.accepted` holds the findings accepted before this call. Unexpected errors
    in a validator are not caught.
    """
    rules = default_validators() if validators is None else validators
    accepted: list[Finding] = []
    rejected: list[RejectedCandidate] = []
    for candidate in candidates:
        current = replace(context, accepted=context.accepted + tuple(accepted))
        rejection = _first_rejection(candidate, current, rules)
        if rejection is None:
            accepted.append(candidate)
        else:
            judged = rejected_judged_finding(candidate, rejection)
            rejected.append(RejectedCandidate(rejection=rejection, judged=judged))
    return ValidationOutcome(accepted=tuple(accepted), rejected=tuple(rejected))


def _first_rejection(
    candidate: Finding, context: ValidationContext, validators: Sequence[FindingValidator]
) -> Rejection | None:
    for validator in validators:
        rejection = validator.validate(candidate, context)
        if rejection is not None:
            return rejection
    return None
