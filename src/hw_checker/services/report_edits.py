"""Report edit service: applies the developer's edits of a report and records them (ADR 0025).

The service judges nothing and writes no report. An edit is checked against the effective
findings before anything is saved, and the stored findings and verdicts are never changed.
"""

import logging
from collections.abc import Callable

from hw_checker.domain import Finding, RepoRunResult, Severity
from hw_checker.domain.base import DomainModel, Identifier
from hw_checker.domain.effective_findings import compute_effective_findings
from hw_checker.domain.errors import NotFoundError, ReviewError
from hw_checker.domain.judge_merge import dedupe_judged
from hw_checker.domain.review import EditAction, EffectiveFindings, ReportEdit
from hw_checker.ports import Clock, ReportEditRepository, RunRepository

logger = logging.getLogger(__name__)


class ReportEditView(DomainModel):
    """One repo run with its stored edits and the findings its report shows."""

    run_id: Identifier
    assignment_id: Identifier
    repo_run: RepoRunResult
    edits: tuple[ReportEdit, ...]
    """The stored edits, in the order saved."""
    effective: EffectiveFindings


class ReportEditService:
    """Applies and records the developer's edits of one repo's report."""

    def __init__(
        self,
        runs: RunRepository,
        edits: ReportEditRepository,
        clock: Clock,
        new_edit_id: Callable[[], str],
    ) -> None:
        self._runs = runs
        self._edits = edits
        self._clock = clock
        self._new_edit_id = new_edit_id

    def view(self, run_id: str, repo_id: str) -> ReportEditView:
        """The repo run `repo_id` of the round `run_id`, its edits and its effective findings.

        Raises:
            NotFoundError: the run does not exist, or the repo is not in it.
            ReviewError: a stored edit does not fit the repo run's findings.
            StorageError: the run or its edits cannot be loaded.
        """
        run = self._runs.get(run_id)
        repo_run = next((item for item in run.repo_runs if item.repo.repo_id == repo_id), None)
        if repo_run is None:
            raise NotFoundError(f"repo {repo_id!r} is not in run {run_id!r}")
        stored = self._edits.list_for_repo_run(repo_run.repo_run_id)
        return ReportEditView(
            run_id=run.run_id,
            assignment_id=run.assignment_id,
            repo_run=repo_run,
            edits=stored,
            effective=_effective(repo_run, stored),
        )

    def history(self, run_id: str, repo_id: str) -> tuple[ReportEdit, ...]:
        """The edits of the repo run, in the order saved.

        Raises:
            NotFoundError: the run does not exist, or the repo is not in it.
            StorageError: the run or its edits cannot be loaded.
        """
        return self.view(run_id, repo_id).edits

    def apply(
        self,
        run_id: str,
        repo_id: str,
        finding_id: str,
        action: EditAction,
        *,
        severity: Severity | None = None,
        message: str | None = None,
        note: str | None = None,
        actor: str,
    ) -> ReportEditView:
        """Check one edit, save it and return the new view. A refused edit saves nothing.

        `set_severity` needs `severity` (up or down) and `reword` needs `message`; the other
        actions take neither. The edit records the value it replaced.

        Raises:
            NotFoundError: the run does not exist, or the repo is not in it.
            ReviewError: the edit does not fit the finding (unknown finding, not shown, nothing
                to restore or undo), the severity is the current one, a value is missing or
                blank, or the actor is blank.
            StorageError: the edit cannot be stored.
        """
        current = self.view(run_id, repo_id)
        candidate = self._build(current, finding_id, action, severity, message, note, actor)
        raw = _raw_findings(current.repo_run)
        judged = dedupe_judged(current.repo_run.judged_findings)
        compute_effective_findings(raw, judged, [*current.edits, candidate])
        edit = self._with_before(candidate, current)
        self._edits.save(edit)
        logger.info(
            "Report edit saved: %s",
            action,
            extra={"run_id": run_id, "repo_id": repo_id, "finding_id": finding_id},
        )
        return self.view(run_id, repo_id)

    def _build(
        self,
        current: ReportEditView,
        finding_id: str,
        action: EditAction,
        severity: Severity | None,
        message: str | None,
        note: str | None,
        actor: str,
    ) -> ReportEdit:
        """The edit without its `before_*` values."""
        if not actor.strip():
            raise ReviewError("an edit needs an actor")
        text = None if message is None else message.strip()
        if action is EditAction.REWORD and not text:
            raise ReviewError("the new message must not be blank")
        if action is EditAction.SET_SEVERITY and severity is None:
            raise ReviewError("a new severity is needed")
        return ReportEdit(
            edit_id=self._new_edit_id(),
            repo_run_id=current.repo_run.repo_run_id,
            finding_id=finding_id,
            action=action,
            after_severity=severity if action is EditAction.SET_SEVERITY else None,
            after_message=text if action is EditAction.REWORD else None,
            note=(note or "").strip() or None,
            actor=actor.strip(),
            created_at=self._clock.now(),
        )

    @staticmethod
    def _with_before(edit: ReportEdit, current: ReportEditView) -> ReportEdit:
        """Fill `before_*` from the finding's effective state; refuse a severity that is
        already the current one. The edit was checked, so a changed finding is shown."""
        if edit.action not in (EditAction.SET_SEVERITY, EditAction.REWORD):
            return edit
        shown = next(item for item in current.effective.shown if item.finding.id == edit.finding_id)
        if edit.action is EditAction.SET_SEVERITY:
            if edit.after_severity == shown.severity:
                raise ReviewError(
                    f"finding {edit.finding_id!r} already has the severity {shown.severity}"
                )
            return edit.model_copy(update={"before_severity": shown.severity})
        return edit.model_copy(update={"before_message": shown.message})


def _raw_findings(repo_run: RepoRunResult) -> list[Finding]:
    """Every raw finding in order; a repeated id is kept once (the first wins), as the
    effective run does."""
    seen: set[str] = set()
    unique: list[Finding] = []
    for result in repo_run.assignment_results:
        for finding in result.findings:
            if finding.id not in seen:
                seen.add(finding.id)
                unique.append(finding)
    return unique


def _effective(repo_run: RepoRunResult, edits: tuple[ReportEdit, ...]) -> EffectiveFindings:
    return compute_effective_findings(
        _raw_findings(repo_run), dedupe_judged(repo_run.judged_findings), edits
    )
