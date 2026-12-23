"""NotDuplicate: the same problem is not reported twice."""

from hw_checker.domain import Finding
from hw_checker.judge.validators.base import Rejection, ValidationContext
from hw_checker.judge.validators.text import collapse_whitespace, describe_lines


class NotDuplicate:
    """Rejects a finding that repeats an already accepted one; the first one wins.

    A repeat has the same requirement and either the same file with overlapping lines, or the
    same message once case and whitespace are ignored.
    """

    name = "not_duplicate"

    def validate(self, finding: Finding, context: ValidationContext) -> Rejection | None:
        """Return a rejection naming the accepted finding this one repeats."""
        for accepted in context.accepted:
            if accepted.requirement_id != finding.requirement_id:
                continue
            if _overlaps(finding, accepted):
                return self._repeat(accepted, "overlapping lines")
            if _normalized(finding.message_en) == _normalized(accepted.message_en):
                return self._repeat(accepted, "the same message")
        return None

    def _repeat(self, accepted: Finding, why: str) -> Rejection:
        where = ""
        if accepted.evidence is not None:
            where = f" at {describe_lines(accepted.evidence)}"
        return Rejection(
            validator=self.name,
            reason=f"repeats the accepted finding {accepted.id}{where} ({why})",
        )


def _normalized(message: str) -> str:
    return collapse_whitespace(message).lower()


def _overlaps(first: Finding, second: Finding) -> bool:
    one, other = first.evidence, second.evidence
    if one is None or other is None or one.file_path != other.file_path:
        return False
    return one.line_start <= other.line_end and other.line_start <= one.line_end
