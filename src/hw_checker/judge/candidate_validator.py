"""The rule-based adapter of the `CandidateValidator` port: the deterministic validators."""

from collections.abc import Sequence
from pathlib import Path

from hw_checker.domain import Assignment, CandidateValidation, Finding
from hw_checker.judge.registry import run_validators
from hw_checker.judge.validators.base import FindingValidator, RoundRequirement, ValidationContext
from hw_checker.ports import SourceFiles


class RuleBasedCandidateValidator:
    """Validates candidates with `run_validators` (the default validators unless given)."""

    def __init__(
        self, files: SourceFiles, validators: Sequence[FindingValidator] | None = None
    ) -> None:
        self._files = files
        self._validators = validators

    def validate(
        self,
        root: Path,
        assignments: Sequence[Assignment],
        candidates: Sequence[Finding],
        accepted: Sequence[Finding] = (),
    ) -> CandidateValidation:
        """The candidates that pass the validators and a rejected `JudgedFinding` for each
        that does not. The requirements of all the given assignments are in scope."""
        context = ValidationContext(
            root=root,
            files=self._files,
            requirements={
                requirement.id: RoundRequirement(
                    assignment_id=assignment.id, requirement=requirement
                )
                for assignment in assignments
                for requirement in assignment.requirements
            },
            accepted=tuple(accepted),
        )
        outcome = run_validators(candidates, context, self._validators)
        return CandidateValidation(
            accepted=outcome.accepted,
            rejected=tuple(item.judged for item in outcome.rejected),
        )
