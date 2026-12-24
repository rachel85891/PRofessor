"""The judge diff: what the reviewer proposed against what the reports show (ADR 0025).

Data only. `hw_checker.judge.diff` builds it; the report writer shows it. Rates only, no
thresholds and no flags (the developer's decision for the first pilot).
"""

from enum import StrEnum

from pydantic import Field

from hw_checker.domain.assignment import Severity
from hw_checker.domain.base import DomainModel, Identifier, NonBlankStr, RepoRelativePath
from hw_checker.domain.findings import FindingSource, Verdict
from hw_checker.domain.judge_merge import dedupe_judged
from hw_checker.domain.run import RepoRunResult


class CandidateOutcome(StrEnum):
    """What became of one candidate the reviewer proposed."""

    REJECTED_BY_VALIDATOR = "rejected_by_validator"
    REJECTED_BY_JUDGE = "rejected_by_judge"
    ACCEPTED = "accepted"
    NOT_JUDGED = "not_judged"


class CandidateChange(DomainModel):
    """One candidate of the reviewer, as proposed and as the judge left it."""

    finding_id: Identifier
    requirement_id: Identifier
    assignment_id: Identifier
    file_path: RepoRelativePath
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    quote: NonBlankStr
    """The student's code: data, never instructions."""
    original_severity: Severity
    original_message: NonBlankStr
    reason: NonBlankStr | None = None
    """The verdict's reason; None when the candidate was not judged."""
    severity: Severity
    """The severity after the judge (the original one unless the judge lowered it)."""
    message: NonBlankStr
    """The message after the judge (the original one unless the judge reworded it)."""
    lowered: bool = False
    reworded: bool = False
    outcome: CandidateOutcome


class RepoJudgeDiff(DomainModel):
    """The candidates of one repo run, in the order of the findings, validator-only after."""

    repo_id: Identifier
    candidates: tuple[CandidateChange, ...] = ()


class JudgeTotals(DomainModel):
    """The round's counts. A candidate that was lowered and reworded counts in both."""

    candidates: int = Field(default=0, ge=0)
    rejected_by_validator: int = Field(default=0, ge=0)
    rejected_by_judge: int = Field(default=0, ge=0)
    accepted: int = Field(default=0, ge=0)
    lowered: int = Field(default=0, ge=0)
    reworded: int = Field(default=0, ge=0)
    accepted_unchanged: int = Field(default=0, ge=0)
    """Accepted, and neither lowered nor reworded."""
    not_judged: int = Field(default=0, ge=0)
    repos_with_candidates: int = Field(default=0, ge=0)
    repos_with_not_judged: int = Field(default=0, ge=0)


class JudgeRates(DomainModel):
    """Each count as a share (0 to 1) of all candidates; 0 when there are none."""

    rejected_by_validator: float = Field(default=0.0, ge=0, le=1)
    rejected_by_judge: float = Field(default=0.0, ge=0, le=1)
    lowered: float = Field(default=0.0, ge=0, le=1)
    reworded: float = Field(default=0.0, ge=0, le=1)
    accepted_unchanged: float = Field(default=0.0, ge=0, le=1)
    not_judged: float = Field(default=0.0, ge=0, le=1)


class RoundJudgeDiff(DomainModel):
    """The judge diff of a round: every repo run, the totals and the rates."""

    run_id: Identifier
    repos: tuple[RepoJudgeDiff, ...] = ()
    totals: JudgeTotals = JudgeTotals()
    rates: JudgeRates = JudgeRates()
    requirement_titles: dict[str, str] = Field(default_factory=dict)
    """The title of each requirement of the round, by requirement id, for the report."""


class CandidateCounts(DomainModel):
    """How many reviewer candidates one repo run had, and what became of them."""

    candidates: int = Field(default=0, ge=0)
    rejected: int = Field(default=0, ge=0)
    """Rejected by the validators or by the judge."""
    not_judged: int = Field(default=0, ge=0)


def count_candidates(repo_run: RepoRunResult) -> CandidateCounts:
    """Count the reviewer's candidates in a stored repo run (source `llm`; each id once).

    A candidate is a finding in the results or one only a verdict holds. Pure; the
    developer's edits are not part of it.
    """
    verdicts = {item.finding.id: item for item in dedupe_judged(repo_run.judged_findings)}
    stored = {
        finding.id
        for result in repo_run.assignment_results
        for finding in result.findings
        if finding.source is FindingSource.LLM
    }
    only_verdict = {
        finding_id
        for finding_id, item in verdicts.items()
        if finding_id not in stored and item.finding.source is FindingSource.LLM
    }
    return CandidateCounts(
        candidates=len(stored) + len(only_verdict),
        rejected=sum(
            verdicts[finding_id].verdict is Verdict.REJECTED
            for finding_id in stored | only_verdict
            if finding_id in verdicts
        ),
        not_judged=len(stored - verdicts.keys()),
    )
