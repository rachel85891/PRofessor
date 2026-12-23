"""QuoteMatches: the quoted code is at the lines the finding names."""

from hw_checker.domain import Finding
from hw_checker.judge.validators.base import Rejection, ValidationContext
from hw_checker.judge.validators.text import (
    UnreadableEvidenceError,
    collapse_whitespace,
    describe_lines,
    evidence_window,
)


class QuoteMatches:
    """Rejects a finding whose quote is not inside its lines, ignoring whitespace runs.

    Case is significant. A quote found only on other lines does not count.
    """

    name = "quote_matches"

    def validate(self, finding: Finding, context: ValidationContext) -> Rejection | None:
        """Return a rejection when the quote does not appear at the evidence's lines."""
        evidence = finding.evidence
        if evidence is None:
            return Rejection(validator=self.name, reason="the finding has no evidence")
        try:
            window = evidence_window(evidence, context)
        except UnreadableEvidenceError as error:
            return Rejection(validator=self.name, reason=str(error))
        if collapse_whitespace(evidence.quote) in window:
            return None
        return Rejection(
            validator=self.name,
            reason=f"the quote is not in {describe_lines(evidence)}",
        )
