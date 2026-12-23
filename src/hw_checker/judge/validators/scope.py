"""RequirementInScope and SeverityWithinRequirement: the finding fits the round's requirements."""

from hw_checker.domain import Finding, RequirementKind
from hw_checker.judge.validators.base import Rejection, ValidationContext


class RequirementInScope:
    """Rejects a finding whose requirement is unknown, of another assignment or not `code`."""

    name = "requirement_in_scope"

    def validate(self, finding: Finding, context: ValidationContext) -> Rejection | None:
        """Return a rejection saying which of the three conditions failed."""
        round_requirement = context.requirements.get(finding.requirement_id)
        if round_requirement is None:
            return self._reject(f"requirement {finding.requirement_id} is not in this round")
        if round_requirement.assignment_id != finding.assignment_id:
            return self._reject(
                f"requirement {finding.requirement_id} belongs to assignment "
                f"{round_requirement.assignment_id}, not {finding.assignment_id}"
            )
        kind = round_requirement.requirement.kind
        if kind is not RequirementKind.CODE:
            return self._reject(
                f"requirement {finding.requirement_id} is of kind {kind.value}, "
                f"and only code requirements are reviewed by the LLM"
            )
        return None

    def _reject(self, reason: str) -> Rejection:
        return Rejection(validator=self.name, reason=reason)


class SeverityWithinRequirement:
    """Rejects a finding whose severity is higher than its requirement's own."""

    name = "severity_within_requirement"

    def validate(self, finding: Finding, context: ValidationContext) -> Rejection | None:
        """Return a rejection when the severity is above the requirement's (or it is unknown)."""
        round_requirement = context.requirements.get(finding.requirement_id)
        if round_requirement is None:
            return Rejection(
                validator=self.name,
                reason=f"requirement {finding.requirement_id} is not in this round",
            )
        limit = round_requirement.requirement.severity
        if finding.severity > limit:
            return Rejection(
                validator=self.name,
                reason=(
                    f"severity {finding.severity.value} is higher than the "
                    f"requirement's {limit.value}"
                ),
            )
        return None
