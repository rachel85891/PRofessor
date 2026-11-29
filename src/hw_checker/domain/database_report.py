"""What the reports say about a run's database: the schema's state and the round's counts.

Both read a `DatabaseUse` (stage HW05-DB-4). Counts only: nothing here holds a connection
name, a place in the student's code or any of its text.
"""

from collections.abc import Iterable
from enum import StrEnum

from pydantic import Field

from hw_checker.domain.base import DomainModel
from hw_checker.domain.execution import DatabaseUse, DatabaseUseStatus, SchemaOutcome

NO_MARKER = "no_marker"
"""`DatabaseUse.schema_failure` when the app never answered the schema step (the runner's
`NO_MARKER`)."""


class SchemaState(StrEnum):
    """What a report can say about the schema of a repo that uses a database."""

    CREATED = "created"
    MIGRATED = "migrated"
    NO_CONTEXT = "no_context"
    FAILED = "failed"
    """The step answered that it failed; `DatabaseUse.schema_failure` says with which exception."""
    NOT_ATTEMPTED = "not_attempted"
    """No schema step ran (the run stopped before the app), or the result is older than the
    step."""
    UNKNOWN = "unknown"
    """The step ran but the app never answered, so what happened to the tables is not known."""


def schema_state(use: DatabaseUse) -> SchemaState:
    """The schema state of `use`: meaningful only when `use.status` is `used`."""
    if use.schema_outcome is SchemaOutcome.FAILED:
        return SchemaState.UNKNOWN if use.schema_failure == NO_MARKER else SchemaState.FAILED
    return SchemaState(use.schema_outcome.value)


SCHEMA_DETAIL_PREFIX = "tables: "
"""Starts the detail of a requirement not evaluated because the checker could not create the
tables (`database_unavailable` with no unreachable database)."""


def schema_blocks_probes(use: DatabaseUse | None) -> bool:
    """True when the checker could not create the tables of a database the repo uses
    (`failed` or `unknown`): a probe that fails then says nothing about the student's code."""
    if use is None or use.status is not DatabaseUseStatus.USED:
        return False
    return schema_state(use) in (SchemaState.FAILED, SchemaState.UNKNOWN)


def schema_detail(use: DatabaseUse) -> str:
    """The detail naming the schema state and, for `failed`, the exception's type; never a
    message or a connection string."""
    state = schema_state(use)
    if state is SchemaState.FAILED and use.schema_failure:
        return f"{SCHEMA_DETAIL_PREFIX}{state.value} ({use.schema_failure})"
    return f"{SCHEMA_DETAIL_PREFIX}{state.value}"


class DatabaseCounts(DomainModel):
    """How many repos of a round had a database, and what the checker did to each.

    The schema counts add up to `with_database`.
    """

    with_database: int = Field(default=0, ge=0)
    created: int = Field(default=0, ge=0)
    migrated: int = Field(default=0, ge=0)
    no_context: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    unknown: int = Field(default=0, ge=0)
    not_attempted: int = Field(default=0, ge=0)
    not_rewritten: int = Field(default=0, ge=0)
    """Places where the app may read its connection that could not be given the run's."""

    @classmethod
    def from_uses(cls, uses: Iterable[DatabaseUse | None]) -> "DatabaseCounts":
        """Count `uses`, one per repo; a repo with no use recorded, or that did not use a
        database, counts for nothing."""
        used = [use for use in uses if use is not None and use.status is DatabaseUseStatus.USED]
        states = [schema_state(use) for use in used]
        return cls(
            with_database=len(used),
            created=states.count(SchemaState.CREATED),
            migrated=states.count(SchemaState.MIGRATED),
            no_context=states.count(SchemaState.NO_CONTEXT),
            failed=states.count(SchemaState.FAILED),
            unknown=states.count(SchemaState.UNKNOWN),
            not_attempted=states.count(SchemaState.NOT_ATTEMPTED),
            not_rewritten=sum(item.count for use in used for item in use.unresolved),
        )
