"""The status workbook's models: for each student and each assignment, where the student is.

The status is derived from the stored runs (the latest result of each repo for each
assignment), never from a new check.
"""

from enum import StrEnum

from pydantic import AwareDatetime, Field

from hw_checker.domain.base import DomainModel, Identifier, NonBlankStr


class AssignmentStatus(StrEnum):
    """Where one repo stands on one assignment, by its latest stored result."""

    DONE = "done"
    """The assignment applies to the repo and was checked."""
    NOT_STARTED = "not_started"
    """The assignment's `applies_when` is false: the student has not started it."""
    MOVED_ON = "moved_on"
    """The assignment's `skip_when` is true: the student is on the next path (such as HW2
    once DI has started)."""
    NOT_CHECKED_BUILD = "not_checked_build"
    """The project did not build, so every requirement could not be evaluated."""
    NOT_CHECKED_ENVIRONMENT = "not_checked_environment"
    """Every requirement could not be evaluated, for a reason other than the build."""
    NOT_CHECKED_CONDITION = "not_checked_condition"
    """Whether the assignment applies could not be decided; a reviewer decides."""
    NOT_CHECKED_YET = "not_checked_yet"
    """No stored result of the repo for the assignment."""


class AssignmentCell(DomainModel):
    """One repo's standing on one assignment."""

    assignment_id: Identifier
    status: AssignmentStatus
    critical: int | None = Field(default=None, ge=0)
    major: int | None = Field(default=None, ge=0)
    minor: int | None = Field(default=None, ge=0)
    not_evaluated: int | None = Field(default=None, ge=0)
    """The counts are None unless the status is `done`."""


class StatusRow(DomainModel):
    """One roster repo in the status workbook."""

    student: NonBlankStr
    partner: NonBlankStr | None = None
    repo_url: NonBlankStr
    cells: tuple[AssignmentCell, ...]
    """One cell per assignment of the catalog, in the catalog's order."""
    candidates_removed: int | None = Field(default=None, ge=0)
    """The reviewer's candidates the validators or the judge rejected, in the latest run that
    checked the repo; None when that run had no candidate (no reviewer, or none found)."""
    candidates_not_judged: int | None = Field(default=None, ge=0)
    """The reviewer's candidates the judge could not check, in that run; None as above."""
    last_run_id: Identifier | None = None
    """The latest run that checked the repo (a repo run that is done)."""
    last_run_at: AwareDatetime | None = None
    review_pr_url: NonBlankStr | None = None
    """The review pull request of the latest round that published one for the repo."""


class StatusAssignment(DomainModel):
    """One assignment's column group in the status workbook."""

    assignment_id: Identifier
    name: NonBlankStr
    """The name students know it by (`HW1`)."""
    title: NonBlankStr
    next_name: NonBlankStr | None = None
    """The name of the next assignment, for `moved_on`; None for the last one."""


class NotStartedItem(DomainModel):
    """One assignment a repo has not started."""

    assignment_id: Identifier
    assignment_name: NonBlankStr
    student: NonBlankStr
    repo_url: NonBlankStr


class StatusReport(DomainModel):
    """Everything the status workbook shows."""

    assignments: tuple[StatusAssignment, ...]
    rows: tuple[StatusRow, ...]
    updated_at: AwareDatetime | None = None

    @property
    def not_started(self) -> tuple[NotStartedItem, ...]:
        """Every (assignment, student, repo) where the assignment has not been started, by
        assignment and then roster order."""
        names = {item.assignment_id: item.name for item in self.assignments}
        return tuple(
            NotStartedItem(
                assignment_id=item.assignment_id,
                assignment_name=names[item.assignment_id],
                student=row.student,
                repo_url=row.repo_url,
            )
            for item in self.assignments
            for row in self.rows
            for cell in row.cells
            if cell.assignment_id == item.assignment_id
            and cell.status is AssignmentStatus.NOT_STARTED
        )
