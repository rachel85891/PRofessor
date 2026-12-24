"""Plain-English wording for the reviewer's reports, kept in one place."""

import re
from collections.abc import Collection

from hw_checker.domain import (
    CheckedCommit,
    CommitChoice,
    DatabaseCounts,
    DatabaseUnresolvedReason,
    DatabaseUse,
    DatabaseUseStatus,
    FailureKind,
    NotEvaluatedReason,
    RosterCounts,
    RosterStatus,
    SchemaState,
    Severity,
    schema_state,
)

SHORT_SHA = 7

NOT_EVALUATED_REASONS: dict[NotEvaluatedReason, str] = {
    NotEvaluatedReason.NO_EXECUTION: "The repo was not built or run, so this was not checked.",
    NotEvaluatedReason.BUILD_FAILED: (
        "The project did not build, so this could not be checked while it was running."
    ),
    NotEvaluatedReason.RUN_NOT_HEALTHY: (
        "The app did not start or did not answer, so this could not be checked over HTTP."
    ),
    NotEvaluatedReason.ENVIRONMENT_ISSUE: (
        "A problem on the checking machine, not in the student's code, kept this from "
        "being checked."
    ),
    NotEvaluatedReason.ROUTE_NOT_FOUND: (
        "No route in the student's code matches the request, so it was not sent; check "
        "the routes by hand."
    ),
    NotEvaluatedReason.BODY_MISMATCH: (
        "The request body did not fit the student's model, so the failure may not be the "
        "student's; check by hand."
    ),
    NotEvaluatedReason.EVIDENCE_UNAVAILABLE: (
        "The repo's projects or C# code could not be read, so this could not be checked; "
        "look at the code by hand."
    ),
    NotEvaluatedReason.DEPENDENCY_FAILED: (
        "The request needed a value (such as a new user's id) that an earlier request did "
        "not return, so it was not sent."
    ),
    NotEvaluatedReason.DATABASE_UNAVAILABLE: (
        "The app could not reach its database in the checker's container (it likely points "
        "to a database server on the student's own computer), so this could not be checked "
        "while it was running."
    ),
    NotEvaluatedReason.NOT_JUDGED: (
        "The code reviewer found a possible problem here, but it could not be checked, so it "
        "is not reported. Never counted against the student."
    ),
}
"""One sentence per reason a requirement was not checked; the reasons in
`TEMPLATE_WORDED_REASONS` are worded in the report template instead. A `dependency_failed`
whose detail names the requirements it needs is worded by `describe_held_back` instead."""

NAMED_REQUIREMENT = re.compile(r"`([^`]+)`")
"""A requirement id as a not-evaluated detail names it."""

TEMPLATE_WORDED_REASONS = frozenset(
    {
        NotEvaluatedReason.WINDOWS_PATH,
        NotEvaluatedReason.ASSIGNMENT_NOT_APPLICABLE,
        NotEvaluatedReason.ASSIGNMENT_CONDITION_UNKNOWN,
        NotEvaluatedReason.AWAITING_REVIEWER,
    }
)
"""Reasons whose sentence names a detail (such as a path or an assignment's condition), so
the template words them."""

FAILURE_KINDS: dict[FailureKind, str] = {
    FailureKind.BUILD_FAILED: "The project does not build.",
    FailureKind.STARTUP_FAILED: "The app built but crashed or exited while starting.",
    FailureKind.DB_UNREACHABLE: "The app could not reach its database.",
    FailureKind.HARDCODED_CONNECTION_UNRESOLVED: (
        "The app uses a hard-coded connection that could not be adapted to run here."
    ),
    FailureKind.TIMEOUT: "A step took too long and was stopped.",
    FailureKind.ENVIRONMENT_ERROR: (
        "A problem on the checking machine, not in the student's code; run the repo again."
    ),
    FailureKind.PROJECT_NOT_FOUND: (
        "No single Web API project was found in the repo; flagged for review by hand."
    ),
}
"""One sentence per kind of build or run failure."""

DATABASE_STATUS: dict[DatabaseUseStatus, str] = {
    DatabaseUseStatus.USED: "the checker created a database for this run and gave it to the app",
    DatabaseUseStatus.NOT_USED_NO_DATABASE: (
        "the checker created no database: nothing in the repo uses one"
    ),
    DatabaseUseStatus.NOT_USED_OTHER_PROVIDER: (
        "the checker created no SQL Server database: the repo uses another provider"
    ),
    DatabaseUseStatus.OFF: "databases are switched off in the checker's settings",
}
"""One phrase per way the checker dealt with the repo's database."""

SCHEMA_STATES: dict[SchemaState, str] = {
    SchemaState.CREATED: "created from the student's model",
    SchemaState.MIGRATED: "created by applying the student's migrations",
    SchemaState.NO_CONTEXT: "none created: the repo has no database context",
    SchemaState.FAILED: "could not be created (exception type: {failure})",
    SchemaState.NOT_ATTEMPTED: "not attempted: the run stopped before the app started",
    SchemaState.UNKNOWN: "unknown: the app gave no answer to the tables step",
}
"""One phrase per state of the run's tables; `FAILED` names the exception's type."""

SCHEMA_FAILURE_NOT_RECORDED = "not recorded"

SCHEMA_UNAVAILABLE = (
    "The checker could not create the database tables of the student's model, so a failing "
    "answer from the running app says nothing about the code, and this could not be checked."
)
"""The sentence of a `database_unavailable` whose cause is the checker's own schema step (its
detail starts with `SCHEMA_DETAIL_PREFIX`), not an unreachable database server."""

UNRESOLVED_REASONS: dict[DatabaseUnresolvedReason, str] = {
    DatabaseUnresolvedReason.BUILT_LITERAL: "connection string built at run time",
    DatabaseUnresolvedReason.NAME_NOT_USABLE: "connection name that cannot be a variable's name",
    DatabaseUnresolvedReason.NAME_NOT_READ: "connection name not written as a string literal",
}
"""What each kind of place that could not be given the connection is, in counts."""

SEVERITY_ORDER: tuple[Severity, ...] = (Severity.CRITICAL, Severity.MAJOR, Severity.MINOR)
"""The order of the findings' sections in a repo report: most serious first."""


def describe_checked_commit(checked: CheckedCommit) -> str:
    """One line on which commit was checked and why, for the report and the approval gate."""
    sha = f"`{checked.sha[:SHORT_SHA]}` ({checked.authored_at:%Y-%m-%d})"
    next_task = f"`{(checked.next_task_sha or '')[:SHORT_SHA]}`"
    match checked.choice:
        case CommitChoice.BEFORE_NEXT_TASK:
            later = "commit" if checked.later_commits == 1 else "commits"
            return (
                f"{sha}, the last before the next task started at {next_task}. The repo has "
                f"{checked.later_commits} later {later}; the pull request is based on this "
                "older commit."
            )
        case CommitChoice.NEXT_TASK_NOT_STARTED:
            return f"{sha}, the latest; the next task has not started."
        case CommitChoice.NEXT_TASK_AT_FIRST_COMMIT:
            return (
                f"{sha}, the latest: the repo's first commit ({next_task}) already looks like "
                "the next task, so the commit before it cannot be found. Check by hand which "
                "task this code is for."
            )


def describe_held_back(detail: str, not_checked: Collection[str]) -> str:
    """The sentence for a requirement held back because the requirements its `detail` names
    did not pass: those in `not_checked` were not checked, the others failed. Empty when the
    detail names none."""
    needed = NAMED_REQUIREMENT.findall(detail)
    if not needed:
        return ""
    failed = [item for item in needed if item not in not_checked]
    unchecked = [item for item in needed if item in not_checked]
    parts = []
    if failed:
        parts.append(f"{_names(failed)} failed first")
    if unchecked:
        verb = "was" if len(unchecked) == 1 else "were"
        parts.append(f"{_names(unchecked)} {verb} not checked")
    return f"Not checked, because {' and '.join(parts)}."


def _names(items: list[str]) -> str:
    named = [f"`{item}`" for item in items]
    if len(named) == 1:
        return named[0]
    return f"{', '.join(named[:-1])} and {named[-1]}"


def describe_schema(use: DatabaseUse) -> str:
    """The phrase for the state of the run's tables."""
    state = schema_state(use)
    return SCHEMA_STATES[state].format(failure=use.schema_failure or SCHEMA_FAILURE_NOT_RECORDED)


def database_note(use: DatabaseUse) -> tuple[str, ...]:
    """The lines of the repo report's "Database" section; none when databases are off.

    Counts only: never a connection name, a place in the student's code or any of its text.
    """
    if use.status is DatabaseUseStatus.OFF:
        return ()
    lines = [f"Status: {DATABASE_STATUS[use.status]}"]
    if use.status is not DatabaseUseStatus.USED:
        return tuple(lines)
    lines.append(f"Connections given to the app by environment: {len(use.connection_names)}")
    lines.append(
        f"Connection strings replaced in the checker's copy: {len(use.rewritten_literals)}"
    )
    if use.unresolved:
        total = sum(item.count for item in use.unresolved)
        by_reason = ", ".join(
            f"{item.count} {UNRESOLVED_REASONS[item.reason]}" for item in use.unresolved
        )
        lines.append(f"Places that could not be given the connection: {total} ({by_reason})")
    lines.append(f"Tables: {describe_schema(use)}")
    return tuple(lines)


def describe_database_cause(use: DatabaseUse) -> str:
    """One sentence on the run's database, for a requirement not evaluated because the app
    could not reach its database."""
    text = f"Database: {DATABASE_STATUS[use.status]}"
    if use.status is DatabaseUseStatus.USED:
        text += f"; tables: {describe_schema(use)}"
    return text + "."


def describe_database_counts(counts: DatabaseCounts) -> str:
    """The round report's line on its databases; empty when no repo had one."""
    if not counts.with_database:
        return ""
    return (
        f"{counts.with_database} repos had a database; tables: {counts.created} created, "
        f"{counts.migrated} migrated, {counts.no_context} with no context, "
        f"{counts.failed} failed, {counts.unknown} unknown, "
        f"{counts.not_attempted} not attempted; {counts.not_rewritten} places could not be "
        "given the connection"
    )


ROSTER_STATUS_TEXT: dict[RosterStatus, str] = {
    RosterStatus.CHECKED: "Checked",
    RosterStatus.NOT_STARTED: "Task not started",
    RosterStatus.NOT_IN_RUN: "Not in this run",
    RosterStatus.ERROR: "Error",
}
"""The round report's words for each repo's round status."""

ROSTER_COUNTS_LINE = (
    "{checked} checked, {not_started} not started, {not_in_run} not in this run, {errors} errors"
)
"""The round report's line with the roster's counts."""


def describe_roster_counts(counts: RosterCounts) -> str:
    """The round's line on the roster: how many repos were checked, not started, left out of
    the run, or failed."""
    return ROSTER_COUNTS_LINE.format(**counts.model_dump())
