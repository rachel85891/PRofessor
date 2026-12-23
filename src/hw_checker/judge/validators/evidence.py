"""EvidenceExists: the file and lines a finding points at are really there."""

from hw_checker.domain import Finding
from hw_checker.judge.validators.base import Rejection, ValidationContext
from hw_checker.judge.validators.text import UnreadableEvidenceError, evidence_window


class EvidenceExists:
    """Rejects a finding without evidence, or whose file or line range does not exist."""

    name = "evidence_exists"

    def validate(self, finding: Finding, context: ValidationContext) -> Rejection | None:
        """Return a rejection when the evidence cannot be found in the working copy."""
        if finding.evidence is None:
            return Rejection(validator=self.name, reason="the finding has no evidence")
        try:
            evidence_window(finding.evidence, context)
        except UnreadableEvidenceError as error:
            return Rejection(validator=self.name, reason=str(error))
        return None
