"""Status service: keeps the status workbook current from the stored runs.

For each roster repo and each assignment it takes the latest stored result. It never checks,
builds or fetches anything, and a failed write never fails a round or an approval.
"""

import logging
from collections.abc import Callable, Sequence

from hw_checker.domain import (
    CONDITION_REASONS,
    Assignment,
    AssignmentResult,
    AssignmentStatus,
    NotEvaluatedReason,
    PublishOutcome,
    RepoRunResult,
    RepoRunStatus,
    RosterEntry,
    Run,
    Severity,
    StatusReport,
)
from hw_checker.domain.assignment import ConditionKind
from hw_checker.domain.effective_run import effective_run
from hw_checker.domain.errors import HwCheckerError, ReviewError
from hw_checker.domain.judge_diff import count_candidates
from hw_checker.domain.status import AssignmentCell, StatusAssignment, StatusRow
from hw_checker.ports import (
    Clock,
    ProposalRepository,
    ReportEditRepository,
    RunRepository,
    StatusWriter,
)

logger = logging.getLogger(__name__)

GENERAL_ORDER = 0
"""The order of `_general`, which is not a task of its own and has no column."""
_PUBLISHED = frozenset({PublishOutcome.PUBLISHED, PublishOutcome.UPDATED})


class StatusService:
    """Builds the status of every roster repo on every assignment and writes the workbook."""

    def __init__(
        self,
        runs: RunRepository,
        proposals: ProposalRepository,
        writer: StatusWriter,
        clock: Clock,
        edits: ReportEditRepository | None = None,
    ) -> None:
        self._edits = edits
        self._runs = runs
        self._proposals = proposals
        self._writer = writer
        self._clock = clock

    def update(self, roster: Sequence[RosterEntry], catalog: Sequence[Assignment]) -> bool:
        """Rewrite the workbook for `roster` and `catalog`; return whether it was written (not
        when the round carries no roster).

        A failure is logged as a warning and never raised: a status file that is open in
        Excel must not stop a round or an approval.
        """
        if not roster:
            logger.info("Status workbook not updated: the round has no roster data")
            return False
        try:
            self._writer.write(self.build(roster, catalog))
        except HwCheckerError as error:
            logger.warning("The status workbook was not updated: %s", error)
            return False
        logger.info("Status workbook updated: %d repos", len(roster))
        return True

    def build(self, roster: Sequence[RosterEntry], catalog: Sequence[Assignment]) -> StatusReport:
        """The status of each roster repo on each assignment of `catalog`, from stored runs.

        Raises:
            StorageError: the runs or publish records cannot be loaded.
        """
        tasks = sorted(
            (item for item in catalog if item.order != GENERAL_ORDER), key=lambda a: a.order
        )
        runs = self._runs.list_runs()
        history = _History(runs, self._effective_view())
        return StatusReport(
            assignments=tuple(
                StatusAssignment(
                    assignment_id=item.id,
                    name=item.short_name,
                    title=item.title,
                    next_name=tasks[index + 1].short_name if index + 1 < len(tasks) else None,
                )
                for index, item in enumerate(tasks)
            ),
            rows=tuple(self._row(entry, tasks, history) for entry in roster),
            updated_at=self._clock.now(),
        )

    def _effective_view(self) -> Callable[[RepoRunResult], RepoRunResult]:
        """The effective view of a repo run, with its stored edits; a bad edit is skipped."""
        views: dict[str, RepoRunResult] = {}

        def view(repo_run: RepoRunResult) -> RepoRunResult:
            if repo_run.repo_run_id not in views:
                views[repo_run.repo_run_id] = self._view_of(repo_run)
            return views[repo_run.repo_run_id]

        return view

    def _view_of(self, repo_run: RepoRunResult) -> RepoRunResult:
        edits = () if self._edits is None else self._edits.list_for_repo_run(repo_run.repo_run_id)
        try:
            return effective_run(repo_run, edits)
        except ReviewError:
            logger.warning("A stored report edit does not fit its repo run; its edits are ignored")
            return effective_run(repo_run)

    def _row(
        self, entry: RosterEntry, tasks: Sequence[Assignment], history: "_History"
    ) -> StatusRow:
        repo_id = entry.repo.repo_id
        last = history.last_checked(repo_id)
        counts = None if last is None else count_candidates(last[1])
        return StatusRow(
            student=entry.repo.student.name,
            partner=entry.partner,
            repo_url=entry.repo.url,
            cells=tuple(_cell(item, history.latest_result(repo_id, item.id)) for item in tasks),
            candidates_removed=counts.rejected if counts and counts.candidates else None,
            candidates_not_judged=counts.not_judged if counts and counts.candidates else None,
            last_run_id=None if last is None else last[0].run_id,
            last_run_at=None if last is None else last[0].started_at,
            review_pr_url=self._review_pr(repo_id, history),
        )

    def _review_pr(self, repo_id: str, history: "_History") -> str | None:
        for repo_run in history.repo_runs(repo_id):
            for record in reversed(self._proposals.list_publish_records(repo_run.repo_run_id)):
                if record.outcome in _PUBLISHED and record.pr_url:
                    return record.pr_url
        return None


class _History:
    """The stored repo runs of each repo, newest run first."""

    def __init__(self, runs: Sequence[Run], view: Callable[[RepoRunResult], RepoRunResult]) -> None:
        self._view = view
        self._by_repo: dict[str, list[tuple[Run, RepoRunResult]]] = {}
        for run in sorted(runs, key=lambda item: item.started_at, reverse=True):
            for repo_run in run.repo_runs:
                self._by_repo.setdefault(repo_run.repo.repo_id, []).append((run, repo_run))

    def repo_runs(self, repo_id: str) -> list[RepoRunResult]:
        return [repo_run for _, repo_run in self._by_repo.get(repo_id, [])]

    def last_checked(self, repo_id: str) -> tuple[Run, RepoRunResult] | None:
        return next(
            (
                pair
                for pair in self._by_repo.get(repo_id, [])
                if pair[1].status is RepoRunStatus.DONE
            ),
            None,
        )

    def latest_result(self, repo_id: str, assignment_id: str) -> AssignmentResult | None:
        """The effective result of the repo's latest run that holds the assignment."""
        for _, repo_run in self._by_repo.get(repo_id, []):
            if any(result.assignment_id == assignment_id for result in repo_run.assignment_results):
                return next(
                    result
                    for result in self._view(repo_run).assignment_results
                    if result.assignment_id == assignment_id
                )
        return None


def _cell(assignment: Assignment, result: AssignmentResult | None) -> AssignmentCell:
    status = _status(assignment, result)
    if status is not AssignmentStatus.DONE or result is None:
        return AssignmentCell(assignment_id=assignment.id, status=status)
    return AssignmentCell(
        assignment_id=assignment.id,
        status=status,
        critical=sum(f.severity is Severity.CRITICAL for f in result.findings),
        major=sum(f.severity is Severity.MAJOR for f in result.findings),
        minor=sum(f.severity is Severity.MINOR for f in result.findings),
        not_evaluated=sum(e.reason not in CONDITION_REASONS for e in result.not_evaluated),
    )


def _status(assignment: Assignment, result: AssignmentResult | None) -> AssignmentStatus:
    if result is None:
        return AssignmentStatus.NOT_CHECKED_YET
    skipped = result.not_checked
    if skipped is not None:
        return _condition_status(assignment, skipped.reason)
    required = {requirement.id for requirement in assignment.requirements}
    unchecked = {entry.requirement_id: entry.reason for entry in result.not_evaluated}
    if required and not result.findings and required <= unchecked.keys():
        reasons = {unchecked[requirement_id] for requirement_id in required}
        if reasons == {NotEvaluatedReason.BUILD_FAILED}:
            return AssignmentStatus.NOT_CHECKED_BUILD
        return AssignmentStatus.NOT_CHECKED_ENVIRONMENT
    return AssignmentStatus.DONE


def _condition_status(assignment: Assignment, reason: NotEvaluatedReason) -> AssignmentStatus:
    if reason is NotEvaluatedReason.ASSIGNMENT_CONDITION_UNKNOWN:
        return AssignmentStatus.NOT_CHECKED_CONDITION
    condition = assignment.condition
    if condition is not None and condition.kind is ConditionKind.SKIP_WHEN:
        return AssignmentStatus.MOVED_ON
    return AssignmentStatus.NOT_STARTED
