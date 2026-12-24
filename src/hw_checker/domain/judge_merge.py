"""Putting the reviewer's candidates into a repo's results (ADR 0025, design §10).

Pure: no I/O. Nothing passed in is changed.
"""

from collections.abc import Collection, Sequence

from hw_checker.domain.base import DomainModel
from hw_checker.domain.findings import Finding, JudgedFinding
from hw_checker.domain.run import AssignmentResult, NotEvaluated, NotEvaluatedReason


class MergedReview(DomainModel):
    """The results after the merge, and what happened to each candidate."""

    results: tuple[AssignmentResult, ...]
    placed: tuple[Finding, ...] = ()
    """The candidates added to the results, in candidate order."""
    unplaced: tuple[Finding, ...] = ()
    """The candidates that had no place (and so were not added), in candidate order."""


def merge_review(
    results: Sequence[AssignmentResult],
    candidates: Sequence[Finding],
    checked: Collection[str],
) -> MergedReview:
    """Add the candidates that passed the validators to the results of their assignments.

    A candidate is placed when its assignment has a result, its requirement is
    `awaiting_reviewer` in that result and no finding in `results` has its id; it is appended
    to that result's findings after the existing ones. Any other candidate is unplaced. A
    candidate with the id of an earlier candidate is dropped (the first wins). The
    `awaiting_reviewer` entry goes for every requirement in `checked` and every requirement
    that got a candidate; silence keeps it. Every other entry, and every result nothing
    changed in, stays as it is.
    """
    existing = {finding.id for result in results for finding in result.findings}
    awaiting = {result.assignment_id: _awaiting(result) for result in results}
    placed_in: dict[str, list[Finding]] = {}
    placed: list[Finding] = []
    unplaced: list[Finding] = []
    for candidate in _first_of_each_id(candidates):
        free = candidate.id not in existing
        if free and candidate.requirement_id in awaiting.get(candidate.assignment_id, frozenset()):
            placed_in.setdefault(candidate.assignment_id, []).append(candidate)
            placed.append(candidate)
        else:
            unplaced.append(candidate)
    return MergedReview(
        results=tuple(
            _merged(result, placed_in.get(result.assignment_id, []), frozenset(checked))
            for result in results
        ),
        placed=tuple(placed),
        unplaced=tuple(unplaced),
    )


def dedupe_judged(judged: Sequence[JudgedFinding]) -> tuple[JudgedFinding, ...]:
    """The verdicts without duplicate finding ids; the first wins."""
    seen: set[str] = set()
    unique: list[JudgedFinding] = []
    for item in judged:
        if item.finding.id not in seen:
            seen.add(item.finding.id)
            unique.append(item)
    return tuple(unique)


def _first_of_each_id(candidates: Sequence[Finding]) -> tuple[Finding, ...]:
    seen: set[str] = set()
    unique: list[Finding] = []
    for candidate in candidates:
        if candidate.id not in seen:
            seen.add(candidate.id)
            unique.append(candidate)
    return tuple(unique)


def _awaiting(result: AssignmentResult) -> frozenset[str]:
    return frozenset(
        entry.requirement_id
        for entry in result.not_evaluated
        if entry.reason is NotEvaluatedReason.AWAITING_REVIEWER
    )


def _merged(
    result: AssignmentResult, added: Sequence[Finding], checked: Collection[str]
) -> AssignmentResult:
    resolved = set(checked) | {finding.requirement_id for finding in added}
    remaining = tuple(_keep(entry, resolved) for entry in result.not_evaluated)
    kept = tuple(entry for entry in remaining if entry is not None)
    if not added and len(kept) == len(result.not_evaluated):
        return result
    return AssignmentResult(
        assignment_id=result.assignment_id,
        findings=(*result.findings, *added),
        not_evaluated=kept,
    )


def _keep(entry: NotEvaluated, resolved: Collection[str]) -> NotEvaluated | None:
    awaiting = entry.reason is NotEvaluatedReason.AWAITING_REVIEWER
    return None if awaiting and entry.requirement_id in resolved else entry
