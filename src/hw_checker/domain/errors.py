"""Domain exception hierarchy (design §13).

Adapters map external library exceptions to these classes, so upper layers never
need to know which library failed.
"""


class HwCheckerError(Exception):
    """Base class for every expected error in HW Checker."""


class RosterError(HwCheckerError):
    """The roster file cannot be read or has an unusable structure."""


class RepoUnavailableError(HwCheckerError):
    """A student repo cannot be cloned, fetched or read."""


class GitOperationError(HwCheckerError):
    """A local Git operation (branch, commit) failed in an existing working copy."""


class BuildError(HwCheckerError):
    """A build could not be carried out for a reason that is not a student build failure."""


class ExecutionEnvironmentError(HwCheckerError):
    """The execution environment (Docker, SQL Server) is unavailable or misbehaving."""


class RunnerBusyError(ExecutionEnvironmentError):
    """Another round or preview on this machine is already using the same runner resources."""


class LLMError(HwCheckerError):
    """An LLM call failed, or its output could not be parsed into the expected model."""


class LLMOutputError(LLMError):
    """The model answered, but its reply could not be read as the expected model.

    A new call may succeed, so the graph retries it (ADR 0021).
    """


class PublishError(HwCheckerError):
    """Pushing a branch or opening or updating a pull request failed."""


class ReviewError(HwCheckerError):
    """A review decision cannot be applied (an unknown repo, or a proposal in the wrong status)."""


class FixError(HwCheckerError):
    """The fixer could not prepare, read, write or propose a repo's review branch."""


class InvalidAssignmentError(HwCheckerError):
    """Assignment data exists but is invalid (for example a malformed requirements file).

    `problems` lists each problem on its own, when the loader collected them.
    """

    def __init__(self, message: str, problems: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.problems = problems


class StorageError(HwCheckerError):
    """Persisting or loading data (database rows or written files) failed."""


class NotFoundError(HwCheckerError):
    """A requested entity (run, proposal, assignment) does not exist."""


class CheckRegistrationError(HwCheckerError):
    """The set of registered checks is inconsistent (duplicate name, unmarked function)."""


class AuthoringError(HwCheckerError):
    """A new assignment cannot be created, drafted, approved or stopped (design §8.3)."""
