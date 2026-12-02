"""The roster in a round's summary: every student's repo, and whether the round checked it.

A round can run for some repos only (`--repo`, `--limit`), but its reports list the whole
roster, so the reviewer sees who was checked, who did not start the task and who was left
out of the run.
"""

from collections.abc import Iterable
from enum import StrEnum

from pydantic import Field

from hw_checker.domain.base import DomainModel, NonBlankStr
from hw_checker.domain.roster import RepoTarget


class RosterStatus(StrEnum):
    """What a round did about one repo of the roster (the machine value of `round_status`)."""

    CHECKED = "checked"
    """The repo was in the run and the round's assignment applies to it."""
    NOT_STARTED = "not_started"
    """The repo was in the run, but the round's assignment does not apply to it: the student
    has not started the task."""
    NOT_IN_RUN = "not_in_run"
    """The repo is in the roster but was not selected for this run: nothing was fetched,
    built, run or sent for it."""
    ERROR = "error"
    """The repo was in the run but could not be fetched or checked, or its result was not
    saved."""


class RosterEntry(DomainModel):
    """One repo of the roster, as the round's summary keeps it (roster order)."""

    repo: RepoTarget
    partner: NonBlankStr | None = None
    """The partner's name when the repo belongs to a pair."""
    in_run: bool = True
    """Whether this run selected the repo (`--repo`, `--limit`)."""


class RosterCounts(DomainModel):
    """How many repos of the roster have each round status."""

    checked: int = Field(default=0, ge=0)
    not_started: int = Field(default=0, ge=0)
    not_in_run: int = Field(default=0, ge=0)
    errors: int = Field(default=0, ge=0)

    @classmethod
    def from_statuses(cls, statuses: Iterable[RosterStatus]) -> "RosterCounts":
        """Count `statuses`, one per roster repo."""
        counted = list(statuses)
        return cls(
            checked=counted.count(RosterStatus.CHECKED),
            not_started=counted.count(RosterStatus.NOT_STARTED),
            not_in_run=counted.count(RosterStatus.NOT_IN_RUN),
            errors=counted.count(RosterStatus.ERROR),
        )
