"""The effective findings of one repo run: raw findings, the judge's verdicts and the edits.

Pure: no I/O and no clock. Nothing passed in is changed (ADR 0025, design §10).
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from hw_checker.domain.assignment import Severity
from hw_checker.domain.errors import ReviewError
from hw_checker.domain.findings import Finding, FindingSource, JudgedFinding, Verdict
from hw_checker.domain.review import (
    EditAction,
    EffectiveFinding,
    EffectiveFindings,
    RejectedFinding,
    ReportEdit,
)


class _Bucket(StrEnum):
    SHOWN = "shown"
    REJECTED = "rejected"
    NOT_JUDGED = "not_judged"
    REMOVED = "removed_by_user"


@dataclass(frozen=True)
class _State:
    """Where one finding is and what it would show, after the edits applied so far."""

    bucket: _Bucket
    severity: Severity
    message: str
    lowered_from: Severity | None = None
    original_message: str | None = None
    edited_by_user: bool = False


def compute_effective_findings(
    findings: Sequence[Finding],
    judged: Sequence[JudgedFinding],
    edits: Sequence[ReportEdit],
) -> EffectiveFindings:
    """Compute what a report shows for one repo run.

    `findings` are all raw findings (deterministic and llm, in order), `judged` the judge's
    verdicts (matched to findings by the finding's id; a verdict for a deterministic finding
    or for an unknown id is ignored) and `edits` the developer's edits in the order saved.
    The shown findings and every bucket keep the order of `findings`.

    Raises:
        ReviewError: two findings share an id, two verdicts name the same finding, an edit
            names a finding that is not in `findings`, `restore` is applied to a shown
            finding, `remove`, `set_severity` or `reword` to a finding that is not shown,
            or `undo` has nothing left to cancel.
    """
    by_id = _index_findings(findings)
    verdicts = _index_verdicts(judged)
    applied: dict[str, list[ReportEdit]] = {finding_id: [] for finding_id in by_id}
    for edit in edits:
        stack = applied.get(edit.finding_id)
        if stack is None:
            raise ReviewError(f"edit {edit.edit_id!r} names unknown finding {edit.finding_id!r}")
        if edit.action is EditAction.UNDO:
            _undo(stack, edit)
        else:
            finding = by_id[edit.finding_id]
            _apply(_replay(finding, verdicts, stack), edit, finding)
            stack.append(edit)
    return _assemble(findings, verdicts, applied)


def _index_findings(findings: Sequence[Finding]) -> dict[str, Finding]:
    by_id: dict[str, Finding] = {}
    for finding in findings:
        if finding.id in by_id:
            raise ReviewError(f"two findings have the id {finding.id!r}")
        by_id[finding.id] = finding
    return by_id


def _index_verdicts(judged: Sequence[JudgedFinding]) -> dict[str, JudgedFinding]:
    verdicts: dict[str, JudgedFinding] = {}
    for item in judged:
        if item.finding.id in verdicts:
            raise ReviewError(f"two verdicts name the finding {item.finding.id!r}")
        verdicts[item.finding.id] = item
    return verdicts


def _undo(stack: list[ReportEdit], edit: ReportEdit) -> None:
    if not stack:
        raise ReviewError(f"edit {edit.edit_id!r} undoes nothing on finding {edit.finding_id!r}")
    stack.pop()


def _base_state(finding: Finding, verdict: JudgedFinding | None) -> _State:
    if finding.source is not FindingSource.LLM:
        return _State(_Bucket.SHOWN, finding.severity, finding.message_en)
    if verdict is None:
        return _State(_Bucket.NOT_JUDGED, finding.severity, finding.message_en)
    if verdict.verdict is Verdict.REJECTED:
        return _State(_Bucket.REJECTED, finding.severity, finding.message_en)
    return _judge_effect(finding, verdict)


def _judge_effect(finding: Finding, verdict: JudgedFinding) -> _State:
    lowered = verdict.adjusted_severity < finding.severity
    reworded = verdict.edited_message not in (None, finding.message_en)
    return _State(
        _Bucket.SHOWN,
        verdict.adjusted_severity,
        verdict.edited_message or finding.message_en,
        lowered_from=finding.severity if lowered else None,
        original_message=finding.message_en if reworded else None,
    )


def _replay(
    finding: Finding, verdicts: dict[str, JudgedFinding], applied: Sequence[ReportEdit]
) -> _State:
    """The state of a finding after the edits in `applied`, from its base state."""
    state = _base_state(finding, verdicts.get(finding.id))
    for edit in applied:
        state = _apply(state, edit, finding)
    return state


def _apply(state: _State, edit: ReportEdit, finding: Finding) -> _State:
    """Apply one non-undo edit to `state`, refusing it when it does not fit."""
    shown = state.bucket is _Bucket.SHOWN
    if edit.action is EditAction.RESTORE:
        if shown:
            raise ReviewError(f"finding {edit.finding_id!r} is shown; there is nothing to restore")
        return _State(_Bucket.SHOWN, finding.severity, finding.message_en, edited_by_user=True)
    if not shown:
        raise ReviewError(
            f"cannot {edit.action} finding {edit.finding_id!r}: it is not shown ({state.bucket})"
        )
    if edit.action is EditAction.REMOVE:
        return replace(state, bucket=_Bucket.REMOVED, edited_by_user=True)
    if edit.action is EditAction.SET_SEVERITY and edit.after_severity is not None:
        return replace(state, severity=edit.after_severity, edited_by_user=True)
    if edit.action is EditAction.REWORD and edit.after_message is not None:
        return replace(state, message=edit.after_message, edited_by_user=True)
    raise ReviewError(f"edit {edit.edit_id!r} has no value to apply")


def _assemble(
    findings: Sequence[Finding],
    verdicts: dict[str, JudgedFinding],
    applied: dict[str, list[ReportEdit]],
) -> EffectiveFindings:
    shown: list[EffectiveFinding] = []
    rejected: list[RejectedFinding] = []
    not_judged: list[Finding] = []
    removed: list[EffectiveFinding] = []
    for finding in findings:
        state = _replay(finding, verdicts, applied[finding.id])
        verdict = verdicts.get(finding.id)
        if state.bucket is _Bucket.REJECTED and verdict is not None:
            rejected.append(RejectedFinding(finding=finding, judged=verdict))
        elif state.bucket is _Bucket.NOT_JUDGED:
            not_judged.append(finding)
        else:
            effective = _effective(finding, verdict, state)
            (shown if state.bucket is _Bucket.SHOWN else removed).append(effective)
    return EffectiveFindings(
        shown=tuple(shown),
        rejected=tuple(rejected),
        not_judged=tuple(not_judged),
        removed_by_user=tuple(removed),
    )


def _effective(finding: Finding, verdict: JudgedFinding | None, state: _State) -> EffectiveFinding:
    return EffectiveFinding(
        finding=finding,
        severity=state.severity,
        message=state.message,
        judged=verdict if finding.source is FindingSource.LLM else None,
        lowered_from=state.lowered_from,
        original_message=state.original_message,
        edited_by_user=state.edited_by_user,
    )
