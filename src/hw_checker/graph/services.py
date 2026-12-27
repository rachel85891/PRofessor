"""The services the graph's nodes call, passed into the graph builders."""

from dataclasses import dataclass

from hw_checker.services.assignments import AssignmentCatalogService
from hw_checker.services.deterministic_checks import DeterministicCheckService
from hw_checker.services.execution import ExecutionService
from hw_checker.services.fixing import FixService
from hw_checker.services.judging import JudgeService
from hw_checker.services.publishing import PublishService
from hw_checker.services.repo_fetch import RepoFetchService
from hw_checker.services.reports import ReportService
from hw_checker.services.reviewing import ReviewService
from hw_checker.services.roster import RosterService
from hw_checker.services.run_record import RunRecordService
from hw_checker.services.status import StatusService
from hw_checker.services.validation import ValidationService


@dataclass(frozen=True)
class GraphServices:
    """Every service a round needs; created by bootstrap, or from fakes in tests."""

    roster: RosterService
    assignments: AssignmentCatalogService
    fetch: RepoFetchService
    execution: ExecutionService
    checks: DeterministicCheckService
    run_records: RunRecordService
    reports: ReportService
    publishing: PublishService
    status: StatusService
    fixing: FixService | None = None
    """The fixer; None when `fixer.enabled` is off, and then no repo is fixed."""
    reviewing: ReviewService | None = None
    """The code reviewer; None when `judge_rails.enabled` is off, and then the repo graph has
    no `review_repo` node (nor the validation, judge and merge nodes after it)."""
    validating: ValidationService | None = None
    """The deterministic filter on the reviewer's candidates; set with `reviewing`."""
    judging: JudgeService | None = None
    """The LLM judge of the candidates that passed the validation; set with `reviewing`."""
