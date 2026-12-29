"""Report service: writes the reviewer's report for each repo and the round's files."""

import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from hw_checker.domain import (
    Assignment,
    FixOutcome,
    RepoRunResult,
    RepoTarget,
    RosterWarning,
    RunSummary,
)
from hw_checker.domain.effective_run import effective_run
from hw_checker.domain.judge_diff import RoundJudgeDiff
from hw_checker.domain.review import ReportEdit
from hw_checker.ports import ReportWriter
from hw_checker.ports.reporting import RepoReport, RoundReport

logger = logging.getLogger(__name__)

JudgeDiffBuilder = Callable[[str, Sequence[RepoRunResult]], RoundJudgeDiff]
"""Builds a round's judge diff from its run id and repo runs (`judge.diff.build_round_diff`).
Passed in because a service may not import the judge layer."""


class ReportService:
    """Writes the reviewer's reports through the report writer (ADR 0016's pattern)."""

    def __init__(self, writer: ReportWriter, judge_diff: JudgeDiffBuilder | None = None) -> None:
        self._writer = writer
        self._judge_diff = judge_diff

    def write_repo_report(
        self,
        run_id: str,
        assignment_id: str,
        repo_run: RepoRunResult,
        assignments: tuple[Assignment, ...],
        partner: str | None = None,
        fix: FixOutcome | None = None,
        edits: Sequence[ReportEdit] = (),
        edited: bool = False,
    ) -> Path:
        """Write the reviewer's report for one repo and return its path.

        `assignments` are the round's assignments; they give each requirement its title.
        `fix` is what the fixer did, when it ran: the proposal, or why there is none. The
        report shows the effective findings: the judge's work and `edits` applied; a
        candidate the judge rejected, or could not check, is only in the judge diff.

        `edited` marks a report regenerated after the developer's edits.

        Raises:
            ReviewError: an edit does not fit the repo run's findings.
            StorageError: the report cannot be written.
        """
        repo_run = effective_run(repo_run, edits)
        titles = _titles(assignments)
        path = self._writer.write_repo_report(
            RepoReport(
                run_id=run_id,
                assignment_id=assignment_id,
                repo_run=repo_run,
                partner=partner,
                requirement_titles=titles,
                fix=fix,
                edited=edited,
            )
        )
        logger.info("Repo report written")
        return path

    def write_edited_repo_report(
        self,
        run_id: str,
        assignment_id: str,
        repo_run: RepoRunResult,
        assignments: tuple[Assignment, ...],
        edits: Sequence[ReportEdit],
    ) -> Path:
        """Write `<repo_id>.edited.md`: the repo report with the developer's `edits` applied.

        The report the graph wrote is not touched. It has no partner line and no fixer
        section, because those are not stored.

        Raises:
            ReviewError: an edit does not fit the repo run's findings.
            StorageError: the report cannot be written.
        """
        return self.write_repo_report(
            run_id, assignment_id, repo_run, assignments, edits=edits, edited=True
        )

    def write_judge_diff(
        self,
        run_id: str,
        repo_runs: Sequence[RepoRunResult],
        assignments: Sequence[Assignment] = (),
    ) -> Path | None:
        """Write the round's `judge_diff.md` and return its path.

        Returns None, and writes nothing, when no repo has a candidate or no diff builder
        was given (the judge rails are off). `assignments` give each requirement its title.

        Raises:
            StorageError: the file cannot be written.
        """
        if self._judge_diff is None:
            return None
        diff = self._judge_diff(run_id, repo_runs)
        if not diff.totals.candidates:
            return None
        path = self._writer.write_judge_diff(
            run_id, diff.model_copy(update={"requirement_titles": _titles(assignments)})
        )
        logger.info("Judge diff written: %d candidates", diff.totals.candidates)
        return path

    def write_round_report(
        self,
        summary: RunSummary,
        repos: tuple[RepoTarget, ...],
        partners: Mapping[str, str],
        roster_warnings: tuple[RosterWarning, ...] = (),
    ) -> RunSummary:
        """Write the round's index report and counts file; return `summary` pointing to them.

        `repos` are the round's repos in roster order, which the round's files follow.

        Raises:
            StorageError: the files cannot be written.
        """
        files = self._writer.write_round_report(
            RoundReport(
                summary=summary,
                repos=repos,
                partners=dict(partners),
                roster_warnings=roster_warnings,
            )
        )
        logger.info("Round report written: %d repos", len(repos))
        return summary.model_copy(
            update={"reports_dir": files.reports_dir, "round_report": files.round_report}
        )


def _titles(assignments: Sequence[Assignment]) -> dict[str, str]:
    return {
        requirement.id: requirement.title
        for assignment in assignments
        for requirement in assignment.requirements
    }
