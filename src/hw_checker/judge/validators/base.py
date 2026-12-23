"""The validator protocol, the context validators run in and the rejection model."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from hw_checker.domain import Finding, Requirement
from hw_checker.domain.base import DomainModel, Identifier, NonBlankStr
from hw_checker.ports.source_files import SourceFiles


class Rejection(DomainModel):
    """Why a validator refused a finding: the validator's name and a plain reason."""

    validator: Identifier
    reason: NonBlankStr


class RoundRequirement(DomainModel):
    """A requirement of the round together with the assignment it belongs to."""

    assignment_id: Identifier
    requirement: Requirement


@dataclass(frozen=True)
class ValidationContext:
    """Everything a validator may look at, besides the finding itself.

    `files` is the only way to read the working copy at `root`. `accepted` holds the findings
    already accepted, which the duplicate rule compares a candidate with.
    """

    root: Path
    files: SourceFiles
    requirements: Mapping[str, RoundRequirement]
    accepted: tuple[Finding, ...] = ()


class FindingValidator(Protocol):
    """One deterministic rule a candidate finding must satisfy."""

    name: str

    def validate(self, finding: Finding, context: ValidationContext) -> Rejection | None:
        """Return `None` when the finding passes, or the rejection with a plain reason."""
        ...
