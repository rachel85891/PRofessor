"""A made-up round with reviewer candidates, for the judge diff and the repo report tests."""

from typing import Any

from hw_checker.domain import (
    AssignmentResult,
    Finding,
    FindingSource,
    JudgedFinding,
    NotEvaluated,
    NotEvaluatedReason,
    RepoRunResult,
    RepoRunStatus,
    Severity,
    Verdict,
)
from hw_checker.judge.registry import rejected_judged_finding
from hw_checker.judge.validators.base import Rejection
from tests.unit.domain import builders
from tests.unit.reporting import reports_data as data

TITLES = {
    "hw01-null-check": "GET by id answers NotFound for a missing user",
    "hw01-layers": "The controller does not use the repository directly",
    "hw01-naming": "Names say what they are",
    "hw01-dto": "A DTO is used between the layers",
    "hw01-async": "Actions are async",
}


def llm(finding_id: str, requirement_id: str, severity: Severity, **extra: Any) -> Finding:
    values: dict[str, Any] = {
        "id": finding_id,
        "requirement_id": requirement_id,
        "assignment_id": "hw01",
        "severity": severity,
        "message_he": None,
        "message_en": f"Message of {finding_id}.",
        "evidence": builders.evidence(
            file_path="Controllers/UsersController.cs",
            line_start=10,
            line_end=12,
            quote=f"var user = _repo.Find(id); // {finding_id}",
        ),
    }
    return builders.finding(**(values | extra))


def verdict(finding: Finding, outcome: Verdict = Verdict.ACCEPTED, **extra: Any) -> JudgedFinding:
    return JudgedFinding(finding=finding, verdict=outcome, reason="The judge's reason.", **extra)


def reviewed_repo_run() -> RepoRunResult:
    """One of each outcome: unchanged, lowered, reworded, rejected by the judge, rejected by
    a validator (verdict only), and not judged; plus a deterministic finding."""
    unchanged = llm("c-1", "hw01-null-check", Severity.MAJOR)
    lowered = llm("c-2", "hw01-layers", Severity.CRITICAL)
    reworded = llm("c-3", "hw01-naming", Severity.MINOR)
    by_judge = llm("c-4", "hw01-dto", Severity.MAJOR)
    waiting = llm("c-5", "hw01-async", Severity.MINOR)
    by_validator = llm("c-6", "hw01-dto", Severity.MAJOR, message_en="A line that is not there.")
    plain = builders.finding(
        id="d-1",
        requirement_id="hw01-create",
        assignment_id="hw01",
        severity=Severity.MAJOR,
        message_en="POST /api/users: expected 201, got 500.",
        evidence=None,
        source=FindingSource.DETERMINISTIC,
    )
    return RepoRunResult(
        repo_run_id=f"{data.RUN_ID}/dana__webapi",
        repo=data.repo("Dana Testfeld"),
        status=RepoRunStatus.DONE,
        assignment_results=(
            AssignmentResult(
                assignment_id="hw01",
                findings=(plain, unchanged, lowered, reworded, by_judge, waiting),
                not_evaluated=(
                    NotEvaluated(
                        requirement_id="hw01-login", reason=NotEvaluatedReason.AWAITING_REVIEWER
                    ),
                ),
            ),
        ),
        judged_findings=(
            verdict(unchanged),
            verdict(lowered, adjusted_severity=Severity.MINOR),
            verdict(reworded, edited_message="A clearer message."),
            verdict(by_judge, Verdict.REJECTED),
            rejected_judged_finding(by_validator, Rejection(validator="quote", reason="No match.")),
        ),
    )
