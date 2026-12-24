"""The outcome of validating the reviewer's candidate findings (ADR 0025, design §10)."""

from hw_checker.domain.base import DomainModel
from hw_checker.domain.findings import Finding, JudgedFinding


class CandidateValidation(DomainModel):
    """The candidates that passed the deterministic validators, and those that did not.

    Both keep the order of the candidates. A rejected candidate is a `JudgedFinding` with
    verdict `rejected` and a reason that starts with `validator:`.
    """

    accepted: tuple[Finding, ...] = ()
    rejected: tuple[JudgedFinding, ...] = ()
