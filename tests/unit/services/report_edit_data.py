"""Made-up data for the report edit tests: one repo run with every kind of finding."""

from collections.abc import Callable
from itertools import count

from hw_checker.domain import (
    AssignmentResult,
    Finding,
    FindingSource,
    JudgedFinding,
    Severity,
    Verdict,
)
from hw_checker.services.report_edits import ReportEditService
from tests.fakes.clock import FakeClock
from tests.fakes.storage import InMemoryStorage
from tests.unit.domain import builders
from tests.unit.services.test_status import repo_run, store

RUN_ID = "run-1"
REPO_ID = "ayala__api"
ACTOR = "dev"
DETERMINISTIC = "d-1"
LOWERED = "c-1"
REJECTED = "c-2"
NOT_JUDGED = "c-3"


def finding(
    finding_id: str,
    requirement_id: str,
    severity: Severity = Severity.MAJOR,
    source: FindingSource = FindingSource.LLM,
) -> Finding:
    return builders.finding(
        id=finding_id,
        requirement_id=requirement_id,
        assignment_id="hw01",
        severity=severity,
        source=source,
        message_en=f"Message of {finding_id}.\nSecond line.",
        evidence=None if source is FindingSource.DETERMINISTIC else builders.evidence(),
    )


def verdict(item: Finding, outcome: Verdict = Verdict.ACCEPTED, **extra: object) -> JudgedFinding:
    return JudgedFinding(finding=item, verdict=outcome, reason="Because.", **extra)  # type: ignore[arg-type]


def stored_storage() -> InMemoryStorage:
    """A stored run: a deterministic finding, one the judge lowered to minor, one it
    rejected and one it did not judge."""
    fixed = finding(DETERMINISTIC, "hw01-r0", Severity.CRITICAL, FindingSource.DETERMINISTIC)
    lowered = finding(LOWERED, "hw01-r1", Severity.CRITICAL)
    rejected = finding(REJECTED, "hw01-r2")
    waiting = finding(NOT_JUDGED, "hw01-r3")
    result = AssignmentResult(assignment_id="hw01", findings=(fixed, lowered, rejected, waiting))
    run = repo_run(RUN_ID, "ayala", (result,)).model_copy(
        update={
            "judged_findings": (
                verdict(lowered, adjusted_severity=Severity.MINOR),
                verdict(rejected, Verdict.REJECTED),
            )
        }
    )
    storage = InMemoryStorage()
    store(storage, RUN_ID, 1, run)
    return storage


def edit_service(
    storage: InMemoryStorage, clock: FakeClock | None = None
) -> tuple[ReportEditService, FakeClock]:
    clock = clock or FakeClock()
    counter = count(1)
    new_id: Callable[[], str] = lambda: f"e-{next(counter)}"  # noqa: E731
    return ReportEditService(storage.runs, storage.report_edits, clock, new_id), clock
