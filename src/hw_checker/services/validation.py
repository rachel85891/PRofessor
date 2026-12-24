"""Validation service: the deterministic filter on the reviewer's candidates (ADR 0025).

It asks the `CandidateValidator` port which candidates are sound (their evidence exists, the
quote is at the lines, the requirement is a `code` one of the round, the severity fits, and
they are not duplicates). It logs counts only, never code or quotes.
"""

import logging
from collections.abc import Sequence
from pathlib import Path

from hw_checker.domain import Assignment, AssignmentResult, CandidateValidation, Finding
from hw_checker.ports import CandidateValidator

logger = logging.getLogger(__name__)


class ValidationService:
    """Runs the validators on a repo's candidate findings."""

    def __init__(self, validator: CandidateValidator) -> None:
        self._validator = validator

    def validate(
        self,
        working_copy: Path,
        assignments: Sequence[Assignment],
        results: Sequence[AssignmentResult],
        candidates: Sequence[Finding],
    ) -> CandidateValidation:
        """The candidates that pass, and a rejected `JudgedFinding` for each that does not.

        The findings already in `results` count as accepted, so a candidate that repeats one
        is a duplicate. With no candidates the validator is not called.
        """
        if not candidates:
            return CandidateValidation()
        existing = tuple(finding for result in results for finding in result.findings)
        outcome = self._validator.validate(working_copy, assignments, candidates, existing)
        logger.info(
            "Validation: %d candidates, %d accepted, %d rejected",
            len(candidates),
            len(outcome.accepted),
            len(outcome.rejected),
        )
        return outcome
