"""In-memory fake for the CandidateValidator port."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from hw_checker.domain import Assignment, CandidateValidation, Finding


@dataclass(frozen=True)
class ValidatorCall:
    root: Path
    assignments: tuple[Assignment, ...]
    candidates: tuple[Finding, ...]
    accepted: tuple[Finding, ...]


class FakeCandidateValidator:
    """Returns a scripted outcome (by default every candidate is accepted) and records calls."""

    def __init__(self, outcome: CandidateValidation | None = None) -> None:
        self._outcome = outcome
        self.calls: list[ValidatorCall] = []

    def validate(
        self,
        root: Path,
        assignments: Sequence[Assignment],
        candidates: Sequence[Finding],
        accepted: Sequence[Finding] = (),
    ) -> CandidateValidation:
        self.calls.append(
            ValidatorCall(root, tuple(assignments), tuple(candidates), tuple(accepted))
        )
        return self._outcome or CandidateValidation(accepted=tuple(candidates))
