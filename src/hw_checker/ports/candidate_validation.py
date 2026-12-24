"""Port for the deterministic validation of the reviewer's candidate findings."""

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from hw_checker.domain import Assignment, CandidateValidation, Finding


class CandidateValidator(Protocol):
    """Decides, by fixed rules and without an LLM, which candidate findings are sound."""

    def validate(
        self,
        root: Path,
        assignments: Sequence[Assignment],
        candidates: Sequence[Finding],
        accepted: Sequence[Finding] = (),
    ) -> CandidateValidation:
        """Check each candidate against the working copy at `root` and the requirements of
        `assignments`; `accepted` are the findings the repo already has (a candidate that
        repeats one is a duplicate).

        It never raises for a bad candidate: a candidate that does not pass is returned in
        `rejected`, with the reason. The outcomes keep the order of `candidates`.
        """
        ...
