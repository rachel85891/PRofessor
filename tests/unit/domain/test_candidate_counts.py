"""Counting a repo run's reviewer candidates, and the effective round (made-up data)."""

from hw_checker.domain import AssignmentResult, JudgedFinding, Severity, Verdict
from hw_checker.domain.effective_run import effective_round
from hw_checker.domain.findings import FindingSource
from hw_checker.domain.judge_diff import CandidateCounts, count_candidates
from hw_checker.domain.run import Run, RunStatus
from tests.unit.domain import builders
from tests.unit.storage import builders as storage_builders


def test_no_candidates_in_a_run_without_the_reviewer() -> None:
    plain = builders.finding(id="d-1", evidence=None, source=FindingSource.DETERMINISTIC)
    run = storage_builders.failed_repo_run().model_copy(
        update={"assignment_results": (AssignmentResult(assignment_id="hw03", findings=(plain,)),)}
    )

    assert count_candidates(run) == CandidateCounts()


def test_candidates_are_counted_by_what_became_of_them() -> None:
    kept, waiting, rejected = (builders.finding(id=name) for name in ("c-1", "c-2", "c-3"))
    only_verdict = builders.finding(id="c-4")
    run = storage_builders.failed_repo_run().model_copy(
        update={
            "assignment_results": (
                AssignmentResult(assignment_id="hw03", findings=(kept, waiting, rejected)),
            ),
            "judged_findings": (
                JudgedFinding(finding=kept, verdict=Verdict.ACCEPTED, reason="x"),
                JudgedFinding(finding=rejected, verdict=Verdict.REJECTED, reason="x"),
                JudgedFinding(finding=rejected, verdict=Verdict.ACCEPTED, reason="a duplicate"),
                JudgedFinding(
                    finding=only_verdict, verdict=Verdict.REJECTED, reason="validator: q"
                ),
            ),
        }
    )

    assert count_candidates(run) == CandidateCounts(candidates=4, rejected=2, not_judged=1)


def test_effective_round_replaces_every_repo_run_with_its_effective_view() -> None:
    candidate = builders.finding(id="c-1", severity=Severity.MAJOR)
    base = storage_builders.failed_repo_run()
    repo_run = base.model_copy(
        update={
            "assignment_results": (AssignmentResult(assignment_id="hw03", findings=(candidate,)),)
        }
    )
    run = Run(
        run_id="run-1",
        assignment_id="hw03",
        started_at=storage_builders.full_run().started_at,
        status=RunStatus.COMPLETED,
        repo_runs=(repo_run,),
    )

    effective = effective_round(run)

    assert effective.repo_runs[0].assignment_results[0].findings == ()
    assert run.repo_runs[0].assignment_results[0].findings == (candidate,)
