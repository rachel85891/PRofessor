"""Report edits and the effective findings a report shows (ADR 0025, design §5, §10).

Findings are never overwritten. The judge's verdicts and the developer's edits sit on top of
them, and a report shows the "effective" findings computed from all three.
"""

from enum import StrEnum
from typing import Self

from pydantic import AwareDatetime, model_validator

from hw_checker.domain.assignment import Severity
from hw_checker.domain.base import DomainModel, Identifier, NonBlankStr
from hw_checker.domain.findings import Finding, JudgedFinding


class EditAction(StrEnum):
    """What a developer did to a finding in a report."""

    REMOVE = "remove"
    RESTORE = "restore"
    SET_SEVERITY = "set_severity"
    REWORD = "reword"
    UNDO = "undo"


class ReportEdit(DomainModel):
    """One developer edit of one finding. Edits are append-only: never changed, never deleted.

    `before_*` record what the value was (for the history); `after_*` are the new value and
    exist only for the actions that set one: `set_severity` needs `after_severity`, `reword`
    needs `after_message`. The other actions carry no `after_*`.
    """

    edit_id: Identifier
    repo_run_id: Identifier
    finding_id: Identifier
    action: EditAction
    before_severity: Severity | None = None
    after_severity: Severity | None = None
    before_message: NonBlankStr | None = None
    after_message: NonBlankStr | None = None
    note: NonBlankStr | None = None
    actor: NonBlankStr
    created_at: AwareDatetime

    @model_validator(mode="after")
    def _after_values_match_the_action(self) -> Self:
        wants_severity = self.action is EditAction.SET_SEVERITY
        wants_message = self.action is EditAction.REWORD
        if wants_severity != (self.after_severity is not None):
            raise ValueError(
                f"after_severity is required for {EditAction.SET_SEVERITY} "
                f"and not allowed for {self.action}"
            )
        if wants_message != (self.after_message is not None):
            raise ValueError(
                f"after_message is required for {EditAction.REWORD} "
                f"and not allowed for {self.action}"
            )
        return self


class EffectiveFinding(DomainModel):
    """A finding as the report shows it: the judge's and the developer's changes applied.

    `finding` is always the original. `judged` is the judge's verdict, when there is one.
    `lowered_from` is set when the judge lowered the severity (the original severity), and
    `original_message` when the judge reworded (the original English text); both are empty
    after the developer restored the finding, because it is then back to the original.
    """

    finding: Finding
    severity: Severity
    message: NonBlankStr
    judged: JudgedFinding | None = None
    lowered_from: Severity | None = None
    original_message: NonBlankStr | None = None
    edited_by_user: bool = False


class RejectedFinding(DomainModel):
    """An llm finding the judge rejected, with the judge's reason."""

    finding: Finding
    judged: JudgedFinding

    @property
    def reason(self) -> str:
        """Why the judge rejected it."""
        return self.judged.reason


class EffectiveFindings(DomainModel):
    """What a report shows and the buckets it lists apart; each keeps the raw findings' order."""

    shown: tuple[EffectiveFinding, ...] = ()
    rejected: tuple[RejectedFinding, ...] = ()
    not_judged: tuple[Finding, ...] = ()
    removed_by_user: tuple[EffectiveFinding, ...] = ()
    """The removed findings, as they were shown just before the developer removed them."""
