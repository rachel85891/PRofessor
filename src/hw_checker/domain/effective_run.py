"""The effective view of a repo run: the one view reports, counts and the status read.

A stored repo run holds the raw findings, the judge's verdicts and (apart) the developer's
edits. `effective_run` puts them together, so a reader never reads the raw findings itself
(ADR 0025, design §10). Pure: nothing passed in is changed.
"""

from collections.abc import Sequence

from hw_checker.domain.effective_findings import compute_effective_findings
from hw_checker.domain.findings import Finding
from hw_checker.domain.judge_merge import dedupe_judged
from hw_checker.domain.review import EffectiveFinding, ReportEdit
from hw_checker.domain.run import (
    AssignmentResult,
    NotEvaluated,
    NotEvaluatedReason,
    RepoRunResult,
    Run,
)


def effective_run(repo_run: RepoRunResult, edits: Sequence[ReportEdit] = ()) -> RepoRunResult:
    """The repo run as a reader sees it: the judge's and the developer's changes applied.

    Each result keeps its `not_evaluated` entries and has, as `findings`, the findings that
    are shown, in order, with the effective severity and English message. A finding the judge
    rejected, one that was not judged, and one the developer removed are not there, so their
    requirement passes. A requirement whose reviewer findings were all not judged, and that
    has no finding and no entry, gets a `not_judged` entry. Everything else is as stored.

    Raises:
        ReviewError: an edit does not fit the findings (see `compute_effective_findings`).
    """
    unique = _unique_findings(repo_run.assignment_results)
    effective = compute_effective_findings(
        [finding for _, finding in unique],
        dedupe_judged(repo_run.judged_findings),
        edits,
    )
    shown = {item.finding.id: item for item in effective.shown}
    not_judged = {finding.id for finding in effective.not_judged}
    return repo_run.model_copy(
        update={
            "assignment_results": tuple(
                _effective_result(
                    result,
                    [finding for owner, finding in unique if owner == index],
                    shown,
                    not_judged,
                )
                for index, result in enumerate(repo_run.assignment_results)
            )
        }
    )


def effective_round(run: Run) -> Run:
    """The round with every repo run replaced by its effective view (no edits applied)."""
    return run.model_copy(
        update={"repo_runs": tuple(effective_run(item) for item in run.repo_runs)}
    )


def _unique_findings(results: Sequence[AssignmentResult]) -> list[tuple[int, Finding]]:
    """Every finding with the index of its result, a repeated id kept once (the first wins)."""
    seen: set[str] = set()
    unique: list[tuple[int, Finding]] = []
    for index, result in enumerate(results):
        for finding in result.findings:
            if finding.id not in seen:
                seen.add(finding.id)
                unique.append((index, finding))
    return unique


def _effective_result(
    result: AssignmentResult,
    own: Sequence[Finding],
    shown: dict[str, EffectiveFinding],
    not_judged: set[str],
) -> AssignmentResult:
    visible = tuple(_as_shown(shown[finding.id]) for finding in own if finding.id in shown)
    return AssignmentResult(
        assignment_id=result.assignment_id,
        findings=visible,
        not_evaluated=(
            *result.not_evaluated,
            *_not_judged_entries(result, own, visible, not_judged),
        ),
    )


def _as_shown(item: EffectiveFinding) -> Finding:
    return item.finding.model_copy(update={"severity": item.severity, "message_en": item.message})


def _not_judged_entries(
    result: AssignmentResult,
    own: Sequence[Finding],
    visible: Sequence[Finding],
    not_judged: set[str],
) -> list[NotEvaluated]:
    """An entry for each requirement whose reviewer findings were all not judged."""
    taken = {entry.requirement_id for entry in result.not_evaluated}
    taken |= {finding.requirement_id for finding in visible}
    waiting: dict[str, int] = {}
    for finding in own:
        if finding.requirement_id in taken:
            continue
        if finding.id in not_judged:
            waiting[finding.requirement_id] = waiting.get(finding.requirement_id, 0) + 1
        else:
            taken.add(finding.requirement_id)
    return [
        NotEvaluated(
            requirement_id=requirement_id,
            reason=NotEvaluatedReason.NOT_JUDGED,
            detail=f"{count} candidate(s)",
        )
        for requirement_id, count in waiting.items()
        if requirement_id not in taken
    ]
