"""The code reviewer's models (ADR 0025, design §10): what the LLM returns, and what the
review service makes of it.

`ReviewerReply` is deliberately loose (plain strings and numbers): one bad candidate must
not fail the whole reply. The service turns each valid candidate into a `Finding` and
counts the others as dropped.
"""

from pydantic import Field

from hw_checker.domain.base import DomainModel, NonBlankStr
from hw_checker.domain.findings import Finding
from hw_checker.domain.fixes import LlmUsage


class ReviewerCandidate(DomainModel):
    """One problem the reviewer proposes, as the model wrote it (not yet validated)."""

    requirement_id: str
    file: str
    line_start: int
    line_end: int
    quote: str
    severity: str
    message: str
    """English, one or two sentences for the teaching staff."""
    confidence: float


class ReviewerReply(DomainModel):
    """The reviewer's whole reply for one repo."""

    candidates: tuple[ReviewerCandidate, ...]
    checked: tuple[str, ...]
    """The requirement ids it looked at, including those with no finding."""


class ReviewerOutcome(DomainModel):
    """What the review service returns for one repo."""

    findings: tuple[Finding, ...] = ()
    """The valid candidates, as `Finding`s (source `llm`)."""
    checked: tuple[str, ...] = ()
    """The requirement ids the reviewer looked at; only ids it was asked about."""
    dropped: tuple[NonBlankStr, ...] = ()
    """One plain English line per candidate that could not become a finding; it names the
    requirement and the file, never the code."""
    usage: LlmUsage | None = Field(default=None)
