"""The judge diff builder: pure, nothing passed in is changed (ADR 0025, design §10).

Candidates are the findings the reviewer proposed (source `llm`): those in the results and
those only a verdict holds (the validators' rejections). Deterministic findings are never
candidates, and the developer's edits are not part of the diff: it shows the judge's work.
"""

from collections.abc import Sequence

from hw_checker.domain.findings import Finding, FindingSource, JudgedFinding, Verdict
from hw_checker.domain.judge_diff import (
    CandidateChange,
    CandidateOutcome,
    JudgeRates,
    JudgeTotals,
    RepoJudgeDiff,
    RoundJudgeDiff,
)
from hw_checker.domain.judge_merge import dedupe_judged
from hw_checker.domain.run import RepoRunResult
from hw_checker.judge.registry import REJECTION_REASON_PREFIX


def build_repo_diff(repo_run: RepoRunResult) -> RepoJudgeDiff:
    """The candidates of one repo run, with what the validators and the judge did to each.

    Order: the findings in the order of the results, then the candidates only a verdict holds.
    """
    verdicts = {item.finding.id: item for item in dedupe_judged(repo_run.judged_findings)}
    stored = {finding.id for result in repo_run.assignment_results for finding in result.findings}
    made: set[str] = set()
    changes: list[CandidateChange] = []
    for finding in _candidate_findings(repo_run):
        if finding.id not in made:
            made.add(finding.id)
            changes.append(_change(finding, verdicts.get(finding.id)))
    for item in verdicts.values():
        if item.finding.id not in stored and _is_candidate(item.finding):
            changes.append(_change(item.finding, item))
    return RepoJudgeDiff(repo_id=repo_run.repo.repo_id, candidates=tuple(changes))


def build_round_diff(run_id: str, repo_runs: Sequence[RepoRunResult]) -> RoundJudgeDiff:
    """The judge diff of a round: one entry per repo run, the totals and the rates."""
    repos = tuple(build_repo_diff(repo_run) for repo_run in repo_runs)
    totals = _totals(repos)
    return RoundJudgeDiff(run_id=run_id, repos=repos, totals=totals, rates=_rates(totals))


def _is_candidate(finding: Finding) -> bool:
    return finding.source is FindingSource.LLM and finding.evidence is not None


def _candidate_findings(repo_run: RepoRunResult) -> list[Finding]:
    return [
        finding
        for result in repo_run.assignment_results
        for finding in result.findings
        if _is_candidate(finding)
    ]


def _change(finding: Finding, verdict: JudgedFinding | None) -> CandidateChange:
    evidence = finding.evidence
    assert evidence is not None  # a candidate always has evidence (`_is_candidate`)
    outcome = _outcome(verdict)
    accepted = verdict is not None and outcome is CandidateOutcome.ACCEPTED
    severity = verdict.adjusted_severity if verdict is not None and accepted else finding.severity
    edited = verdict.edited_message if verdict is not None and accepted else None
    reworded = edited is not None and edited != finding.message_en
    return CandidateChange(
        finding_id=finding.id,
        requirement_id=finding.requirement_id,
        assignment_id=finding.assignment_id,
        file_path=evidence.file_path,
        line_start=evidence.line_start,
        line_end=evidence.line_end,
        quote=evidence.quote,
        original_severity=finding.severity,
        original_message=finding.message_en,
        reason=None if verdict is None else verdict.reason,
        severity=severity,
        message=edited if edited is not None and reworded else finding.message_en,
        lowered=severity < finding.severity,
        reworded=reworded,
        outcome=outcome,
    )


def _outcome(verdict: JudgedFinding | None) -> CandidateOutcome:
    if verdict is None:
        return CandidateOutcome.NOT_JUDGED
    if verdict.verdict is Verdict.ACCEPTED:
        return CandidateOutcome.ACCEPTED
    if verdict.reason.startswith(REJECTION_REASON_PREFIX):
        return CandidateOutcome.REJECTED_BY_VALIDATOR
    return CandidateOutcome.REJECTED_BY_JUDGE


def _totals(repos: Sequence[RepoJudgeDiff]) -> JudgeTotals:
    changes = [change for repo in repos for change in repo.candidates]

    def count(outcome: CandidateOutcome) -> int:
        return sum(change.outcome is outcome for change in changes)

    return JudgeTotals(
        candidates=len(changes),
        rejected_by_validator=count(CandidateOutcome.REJECTED_BY_VALIDATOR),
        rejected_by_judge=count(CandidateOutcome.REJECTED_BY_JUDGE),
        accepted=count(CandidateOutcome.ACCEPTED),
        lowered=sum(change.lowered for change in changes),
        reworded=sum(change.reworded for change in changes),
        accepted_unchanged=sum(
            change.outcome is CandidateOutcome.ACCEPTED
            and not change.lowered
            and not change.reworded
            for change in changes
        ),
        not_judged=count(CandidateOutcome.NOT_JUDGED),
        repos_with_candidates=sum(bool(repo.candidates) for repo in repos),
        repos_with_not_judged=sum(
            any(change.outcome is CandidateOutcome.NOT_JUDGED for change in repo.candidates)
            for repo in repos
        ),
    )


def _rates(totals: JudgeTotals) -> JudgeRates:
    def share(count: int) -> float:
        return count / totals.candidates if totals.candidates else 0.0

    return JudgeRates(
        rejected_by_validator=share(totals.rejected_by_validator),
        rejected_by_judge=share(totals.rejected_by_judge),
        lowered=share(totals.lowered),
        reworded=share(totals.reworded),
        accepted_unchanged=share(totals.accepted_unchanged),
        not_judged=share(totals.not_judged),
    )
