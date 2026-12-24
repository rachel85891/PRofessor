"""Run models: one checking round and the result for each repo in it."""

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Self

from pydantic import AwareDatetime, Field, model_validator

from hw_checker.domain.assignment import SHA256_HEX_PATTERN, Severity
from hw_checker.domain.base import DomainModel, Identifier, NonBlankStr
from hw_checker.domain.database_report import DatabaseCounts
from hw_checker.domain.execution import MAX_PATH_TEXT_CHARS, DatabaseUse, ExecutionResult
from hw_checker.domain.findings import Finding, JudgedFinding
from hw_checker.domain.fixes import FixOutcome, LlmUsage
from hw_checker.domain.publishing import PublishRecord, UnknownCondition
from hw_checker.domain.roster import RepoTarget
from hw_checker.domain.roster_status import RosterCounts, RosterEntry, RosterStatus
from hw_checker.domain.vcs import CheckedCommit

RUN_ID_SUFFIX_LENGTH = 6


class RepoRunStatus(StrEnum):
    """Progress of one repo within a round (design §12)."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class RunStatus(StrEnum):
    """Progress of a whole round."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


MAX_NOT_EVALUATED_DETAIL_CHARS = 4 * MAX_PATH_TEXT_CHARS
"""Upper bound for what a not-evaluated reason is about (a few paths)."""


class NotEvaluatedReason(StrEnum):
    """Why a requirement could not be checked; none of these count against the student."""

    NO_EXECUTION = "no_execution"
    BUILD_FAILED = "build_failed"
    RUN_NOT_HEALTHY = "run_not_healthy"
    ENVIRONMENT_ISSUE = "environment_issue"
    ROUTE_NOT_FOUND = "route_not_found"
    """None of a probe's paths is declared in the student's code, so it was not sent."""
    BODY_MISMATCH = "body_mismatch"
    """A failing probe's body had fields that do not fit the student's model."""
    DEPENDENCY_FAILED = "dependency_failed"
    """A probe needed a value an earlier probe failed to capture, so it was not sent; or a
    requirement needs (`depends_on`, in any assignment, or a layer role it reads) one that
    failed or was not evaluated, so it was not run or not judged (the detail names it, when
    known)."""
    WINDOWS_PATH = "windows_path"
    """A request failed with a 5xx while the app could not open a path written with
    Windows folder separators, which likely works on Windows but not in the Linux
    container (or a requirement depends on one that failed so)."""
    DATABASE_UNAVAILABLE = "database_unavailable"
    """A request failed in any way (a 5xx, no answer, or a wrong status), or the app did not
    start, while it could not connect to its database in the container: likely a database
    server on the student's own computer, so not the student's fault (or a requirement
    depends on one that failed so). No failing answer from such a run tells what the code
    does; the cost is that a real bug in a request that does not touch the database is not
    reported in that round."""
    ASSIGNMENT_NOT_APPLICABLE = "assignment_not_applicable"
    """The assignment's `applies_when` does not hold for the repo, or its `skip_when`
    does, so none of its requirements was checked."""
    ASSIGNMENT_CONDITION_UNKNOWN = "assignment_condition_unknown"
    """The assignment's `applies_when` or `skip_when` could not be evaluated, so none of
    its requirements was checked; a reviewer decides which path the repo is on."""
    AWAITING_REVIEWER = "awaiting_reviewer"
    """A `code` requirement the LLM code reviewer has not checked (it is off, or it did not
    look at this requirement in the run)."""
    EVIDENCE_UNAVAILABLE = "evidence_unavailable"
    """The repo's projects or C# code could not be read (the architecture evidence, or its
    signal coverage, is unavailable), so a check that reads them could not decide."""
    NOT_JUDGED = "not_judged"
    """The reviewer found a possible problem on this requirement but the judge could not
    check it, so it is not reported. Only the effective view adds it; nothing stores it."""


CONDITION_REASONS = frozenset(
    {NotEvaluatedReason.ASSIGNMENT_NOT_APPLICABLE, NotEvaluatedReason.ASSIGNMENT_CONDITION_UNKNOWN}
)
"""The reasons that say the whole assignment was not checked in a repo."""


class NotEvaluatedOutcome(DomainModel):
    """Why a requirement could not be checked, with a short detail of what happened (for
    example, which step failed); an evaluator returns it instead of a bare reason when the
    reason alone would not tell the reviewer enough."""

    reason: NotEvaluatedReason
    detail: str = Field(min_length=1, max_length=MAX_NOT_EVALUATED_DETAIL_CHARS)


class NotEvaluated(DomainModel):
    """A requirement that was not checked, and why. `detail` adds what the reason is
    about, such as the paths of `windows_path`."""

    requirement_id: Identifier
    reason: NotEvaluatedReason
    detail: str = Field(default="", max_length=MAX_NOT_EVALUATED_DETAIL_CHARS)


class AssignmentResult(DomainModel):
    """The outcome of checking one assignment in one repo (before judging).

    A requirement is in `findings` (it failed), in `not_evaluated` (it could not be
    checked), or in neither (it passed); never in both.
    """

    assignment_id: Identifier
    findings: tuple[Finding, ...] = ()
    not_evaluated: tuple[NotEvaluated, ...] = ()

    @model_validator(mode="after")
    def _not_evaluated_is_consistent(self) -> Self:
        skipped = [entry.requirement_id for entry in self.not_evaluated]
        if len(set(skipped)) != len(skipped):
            raise ValueError("not_evaluated must list each requirement once")
        both = sorted(set(skipped) & {finding.requirement_id for finding in self.findings})
        if both:
            raise ValueError(f"requirements both failed and not evaluated: {', '.join(both)}")
        return self

    @property
    def not_checked(self) -> NotEvaluated | None:
        """Why the assignment was not checked in the repo (its `applies_when` or `skip_when`);
        None when it was checked."""
        return next(
            (entry for entry in self.not_evaluated if entry.reason in CONDITION_REASONS), None
        )


class RepoRunResult(DomainModel):
    """The outcome of checking one repo in one round."""

    repo_run_id: Identifier
    repo: RepoTarget
    commit_sha: Identifier | None = None
    checked_commit: CheckedCommit | None = None
    """How `commit_sha` was chosen, for an assignment with `ends_when`."""
    status: RepoRunStatus
    execution: ExecutionResult | None = None
    assignment_results: tuple[AssignmentResult, ...] = ()
    judged_findings: tuple[JudgedFinding, ...] = ()
    score: float | None = Field(default=None, ge=0)
    errors: tuple[NonBlankStr, ...] = ()

    @model_validator(mode="after")
    def _one_result_per_assignment(self) -> Self:
        ids = [result.assignment_id for result in self.assignment_results]
        if len(set(ids)) != len(ids):
            raise ValueError("assignment_results must have one entry per assignment_id")
        return self


class AssignmentVersion(DomainModel):
    """Which version of an assignment's requirements file a round checked (design §8)."""

    assignment_id: Identifier
    source_hash: str = Field(pattern=SHA256_HEX_PATTERN)


class Run(DomainModel):
    """One checking round for an assignment over all repos in the roster."""

    run_id: Identifier
    assignment_id: Identifier
    started_at: AwareDatetime
    status: RunStatus
    repo_runs: tuple[RepoRunResult, ...] = ()
    assignment_versions: tuple[AssignmentVersion, ...] = ()

    @model_validator(mode="after")
    def _assignment_versions_are_unique(self) -> Self:
        ids = [version.assignment_id for version in self.assignment_versions]
        if len(set(ids)) != len(ids):
            raise ValueError("assignment_versions must have one entry per assignment_id")
        return self

    @model_validator(mode="after")
    def _repos_are_unique(self) -> Self:
        run_ids = [repo_run.repo_run_id for repo_run in self.repo_runs]
        repo_ids = [repo_run.repo.repo_id for repo_run in self.repo_runs]
        if len(set(run_ids)) != len(run_ids) or len(set(repo_ids)) != len(repo_ids):
            raise ValueError("repo_runs must have unique repo_run_id and repo_id values")
        return self


def new_run_id(started_at: datetime) -> str:
    """Return a new run id: the start time in UTC and a short random suffix.

    For example `20261029-143005-3fa9c2`. Ids sort by start time.
    """
    suffix = uuid.uuid4().hex[:RUN_ID_SUFFIX_LENGTH]
    return f"{started_at:%Y%m%d-%H%M%S}-{suffix}"


class FindingBrief(DomainModel):
    """One finding in a round summary: its requirement, severity and first message line."""

    requirement_id: Identifier
    severity: Severity
    message: NonBlankStr


class RepoSummary(DomainModel):
    """One repo's line in a round summary: status, finding counts, findings and errors."""

    repo_id: Identifier
    status: RepoRunStatus
    critical: int = Field(default=0, ge=0)
    major: int = Field(default=0, ge=0)
    minor: int = Field(default=0, ge=0)
    not_evaluated: int = Field(default=0, ge=0)
    """Requirements not checked, without those of an assignment that does not apply (or
    whose condition is unknown)."""
    findings: tuple[FindingBrief, ...] = ()
    """Each finding (before judging), briefly, in the order the checks reported them."""
    errors: tuple[NonBlankStr, ...] = ()
    report_path: Path | None = None
    """The repo's reviewer report; None when it was not written."""
    publication: PublishRecord | None = None
    """The repo's last publish attempt in this round; None when it was not published."""
    checked_commit: CheckedCommit | None = None
    """How the checked commit was chosen, for an assignment with `ends_when`."""
    unknown_conditions: tuple[UnknownCondition, ...] = ()
    """The assignments whose `applies_when` or `skip_when` could not be evaluated."""
    database_use: DatabaseUse | None = None
    """What the runner did about the repo's database, for the round's counts; None when the
    run never got that far (or the result is older than the field)."""
    task_started: bool = True
    """False when the round's assignment does not apply to the repo (its `applies_when` is
    false or its `skip_when` is true): the student has not started the task. Results older
    than the field count as started."""

    @property
    def roster_status(self) -> RosterStatus:
        """What the round did about this repo: checked, task not started, or an error."""
        if self.status is RepoRunStatus.FAILED:
            return RosterStatus.ERROR
        return RosterStatus.CHECKED if self.task_started else RosterStatus.NOT_STARTED

    @classmethod
    def from_repo_run(
        cls,
        repo_run: RepoRunResult,
        report_path: Path | None = None,
        assignment_id: str | None = None,
    ) -> Self:
        """Count the repo's findings (before judging) by severity, and its skipped checks.

        An assignment that does not apply to the repo, or whose condition is unknown, is
        not counted as skipped checks: the repo report lists it under "Assignments", and an
        unknown condition is in `unknown_conditions`. `assignment_id` is the round's
        assignment: the task counts as not started when it does not apply to the repo."""
        findings = [
            finding for result in repo_run.assignment_results for finding in result.findings
        ]
        return cls(
            repo_id=repo_run.repo.repo_id,
            status=repo_run.status,
            critical=sum(finding.severity is Severity.CRITICAL for finding in findings),
            major=sum(finding.severity is Severity.MAJOR for finding in findings),
            minor=sum(finding.severity is Severity.MINOR for finding in findings),
            not_evaluated=sum(
                entry.reason not in CONDITION_REASONS
                for result in repo_run.assignment_results
                for entry in result.not_evaluated
            ),
            findings=tuple(
                FindingBrief(
                    requirement_id=finding.requirement_id,
                    severity=finding.severity,
                    message=finding.message_en.strip().splitlines()[0],
                )
                for finding in findings
            ),
            errors=repo_run.errors,
            report_path=report_path,
            task_started=not _task_not_started(repo_run, assignment_id),
            checked_commit=repo_run.checked_commit,
            database_use=repo_run.execution.database_use if repo_run.execution else None,
            unknown_conditions=tuple(
                UnknownCondition(
                    repo_id=repo_run.repo.repo_id,
                    assignment_id=result.assignment_id,
                    detail=entry.detail,
                )
                for result in repo_run.assignment_results
                if (entry := result.not_checked) is not None
                and entry.reason is NotEvaluatedReason.ASSIGNMENT_CONDITION_UNKNOWN
            ),
        )


def _task_not_started(repo_run: RepoRunResult, assignment_id: str | None) -> bool:
    """Whether the round's assignment does not apply to the repo."""
    return any(
        result.assignment_id == assignment_id
        and (entry := result.not_checked) is not None
        and entry.reason is NotEvaluatedReason.ASSIGNMENT_NOT_APPLICABLE
        for result in repo_run.assignment_results
    )


class RosterReportRow(DomainModel):
    """One roster repo in the round's files: the roster entry, its summary line when the run
    has one, and what the round did about it."""

    entry: RosterEntry
    line: RepoSummary | None
    status: RosterStatus


class RunSummary(DomainModel):
    """A short account of a round: its status, one line per repo and where its reports are."""

    run_id: Identifier
    assignment_id: Identifier
    status: RunStatus
    started_at: AwareDatetime | None = None
    repos: tuple[RepoSummary, ...] = ()
    reports_dir: Path | None = None
    """The folder of the round's reports; None until they are written."""
    round_report: Path | None = None
    """The round's index report (`round.md`); None until it is written."""
    llm_calls: int = Field(default=0, ge=0)
    """LLM calls this round paid for; replies replayed from the cache are not counted."""
    llm_input_tokens: int = Field(default=0, ge=0)
    llm_output_tokens: int = Field(default=0, ge=0)
    proposals: int = Field(default=0, ge=0)
    """Repos with a review proposal from the fixer."""
    roster: tuple[RosterEntry, ...] = ()
    """Every repo of the roster, in roster order, each marked in or out of this run; empty
    in a summary older than the field (its files then list the run's repos only)."""

    @property
    def roster_rows(self) -> tuple[RosterReportRow, ...]:
        """One row per roster repo, in roster order, with what the round did about it. A
        repo in the run without a summary line has no saved result: an error."""
        lines = {line.repo_id: line for line in self.repos}
        return tuple(
            RosterReportRow(
                entry=entry,
                line=lines.get(entry.repo.repo_id),
                status=self._roster_status(entry, lines.get(entry.repo.repo_id)),
            )
            for entry in self.roster
        )

    @property
    def roster_counts(self) -> RosterCounts:
        """How many roster repos were checked, not started, not in the run, or errors."""
        return RosterCounts.from_statuses(row.status for row in self.roster_rows)

    @staticmethod
    def _roster_status(entry: RosterEntry, line: RepoSummary | None) -> RosterStatus:
        if not entry.in_run:
            return RosterStatus.NOT_IN_RUN
        return RosterStatus.ERROR if line is None else line.roster_status

    @property
    def database_counts(self) -> DatabaseCounts:
        """How many repos had a database, and what the schema step did, counts only."""
        return DatabaseCounts.from_uses(line.database_use for line in self.repos)

    @classmethod
    def from_run(
        cls,
        run: Run,
        repo_order: Sequence[str] = (),
        report_paths: Mapping[str, Path] | None = None,
        roster: Sequence[RosterEntry] = (),
    ) -> Self:
        """Summarize `run` and every repo run it holds.

        Repos are listed in `repo_order` (the roster's order); repos missing from it follow
        in the order they were saved. `report_paths` maps a repo id to its report. `roster`
        is the whole roster, each repo marked in or out of the run; a repo out of it gets
        no line here, as it has no run record.
        """
        position = {repo_id: index for index, repo_id in enumerate(repo_order)}
        repo_runs = sorted(
            run.repo_runs,
            key=lambda repo_run: position.get(repo_run.repo.repo_id, len(position)),
        )
        paths = report_paths or {}
        return cls(
            run_id=run.run_id,
            assignment_id=run.assignment_id,
            status=run.status,
            started_at=run.started_at,
            repos=tuple(
                RepoSummary.from_repo_run(
                    repo_run, paths.get(repo_run.repo.repo_id), run.assignment_id
                )
                for repo_run in repo_runs
            ),
            roster=tuple(roster),
        )

    def with_fixer(self, usages: Sequence[LlmUsage], outcomes: Sequence[FixOutcome]) -> Self:
        """Return this summary with the round's LLM totals and its number of proposals.

        Only calls paid by this run count, each once (a call replayed from the cache keeps
        the run that paid for it).
        """
        paid = {usage.call_id: usage for usage in usages if usage.run_id == self.run_id}
        return self.model_copy(
            update={
                "llm_calls": len(paid),
                "llm_input_tokens": sum(usage.input_tokens for usage in paid.values()),
                "llm_output_tokens": sum(usage.output_tokens for usage in paid.values()),
                "proposals": sum(1 for outcome in outcomes if outcome.proposal_id),
            }
        )

    def with_publish_records(self, records: Sequence[PublishRecord]) -> Self:
        """Return this summary with each repo's last publish attempt among `records`."""
        latest = {record.repo_id: record for record in records}
        return self.model_copy(
            update={
                "repos": tuple(
                    line.model_copy(update={"publication": latest[line.repo_id]})
                    if line.repo_id in latest
                    else line
                    for line in self.repos
                )
            }
        )
