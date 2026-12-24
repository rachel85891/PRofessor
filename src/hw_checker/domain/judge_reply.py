"""The LLM judge's models (ADR 0025, design §10): what it returns, and what the judge
service makes of it.

`JudgeReply` is deliberately loose (plain strings): one bad item must not fail the whole
reply. The service turns each usable item into a `JudgedFinding` and counts the others as
dropped.
"""

from pydantic import Field

from hw_checker.domain.base import DomainModel, NonBlankStr
from hw_checker.domain.findings import JudgedFinding
from hw_checker.domain.fixes import LlmUsage


class JudgeVerdictItem(DomainModel):
    """The judge's decision on one candidate, as the model wrote it (not yet validated)."""

    candidate: str
    """The label the prompt gave the candidate (`c1`, `c2`, ...)."""
    decision: str
    """`accept` or `reject`."""
    reason: str
    """One plain sentence."""
    severity: str | None = None
    """A lower severity; only with `accept`."""
    message: str | None = None
    """A reworded English message; only with `accept`."""


class JudgeReply(DomainModel):
    """The judge's whole reply for one repo."""

    verdicts: tuple[JudgeVerdictItem, ...]


class JudgeOutcome(DomainModel):
    """What the judge service returns for one repo."""

    verdicts: tuple[JudgedFinding, ...] = ()
    """One per decided candidate, in the order of the candidates; a candidate the judge
    left out has none (it stays not judged)."""
    dropped: tuple[NonBlankStr, ...] = ()
    """One plain English line per reply item that could not be used; it names the label,
    never the code."""
    usage: LlmUsage | None = Field(default=None)
