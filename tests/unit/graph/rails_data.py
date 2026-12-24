"""Made-up data and service builders for the judge rails in the repo and round graphs."""

from collections.abc import Sequence
from typing import Any

from hw_checker.adapters.jinja_templates import JinjaTextTemplates
from hw_checker.adapters.local_files import LocalSourceFiles
from hw_checker.domain import (
    Assignment,
    CandidateValidation,
    Finding,
    JudgedFinding,
    JudgeReply,
    RequirementKind,
    ReviewerReply,
    Severity,
    Verdict,
)
from hw_checker.prompts import TEMPLATES_DIR
from hw_checker.services.judging import JudgeConfig, JudgeService
from hw_checker.services.reviewing import ReviewService
from hw_checker.services.validation import ValidationService
from tests.fakes.candidate_validation import FakeCandidateValidator
from tests.fakes.llm import FakeLLMClient
from tests.unit.domain import builders
from tests.unit.graph.harness import CATALOG
from tests.unit.services.fixer_data import COURSE
from tests.unit.services.judge_data import item
from tests.unit.services.judge_data import reply as judge_reply
from tests.unit.services.reviewer_data import candidate, config

REQUIREMENTS = {
    "r-a": ("hw01", Severity.MAJOR),
    "r-b": ("hw01", Severity.MAJOR),
    "r-c": ("hw02", Severity.MINOR),
    "r-d": ("hw02", Severity.MINOR),
}
BAD_QUOTE = "BAD delta"
"""A candidate with this quote is rejected by `QuoteRejectingValidator`."""


def with_code(catalog: tuple[Assignment, ...] = CATALOG) -> tuple[Assignment, ...]:
    """The catalog with four `code` requirements: r-a and r-b in hw01, r-c and r-d in hw02."""
    extra = {
        assignment_id: tuple(
            builders.requirement(id=requirement_id, kind=RequirementKind.CODE, severity=severity)
            for requirement_id, (owner, severity) in REQUIREMENTS.items()
            if owner == assignment_id
        )
        for assignment_id in ("hw01", "hw02")
    }
    return tuple(
        a.model_copy(update={"requirements": (*a.requirements, *extra[a.id])})
        if a.id in extra
        else a
        for a in catalog
    )


def proposal(requirement_id: str, quote: str, severity: str = "minor", **fields: Any) -> Any:
    """A reviewer candidate for `requirement_id`; the file is named after the quote."""
    values: dict[str, Any] = {
        "requirement_id": requirement_id,
        "file": f"{quote.split()[-1]}.cs",
        "quote": quote,
        "severity": severity,
        "message": f"{quote} problem.",
    }
    return candidate(**(values | fields))


CA = proposal("r-a", "alpha", "major", confidence=0.9)
CB = proposal("r-b", "beta", "major", confidence=0.8)
CC = proposal("r-c", "gamma", confidence=0.7)
CD = proposal("r-c", BAD_QUOTE, confidence=0.6)
CE = proposal("r-a", "epsilon", confidence=0.5)
REWORDED = "Beta, said better."


def reviewer_reply(
    *candidates: Any, checked: Sequence[str] = ("r-a", "r-b", "r-c")
) -> ReviewerReply:
    """A reviewer reply that looked at `checked`; r-d is not looked at by default."""
    return ReviewerReply(candidates=tuple(candidates), checked=tuple(checked))


def every_kind_reply() -> ReviewerReply:
    """Candidates CA, CB, CC, CD, CE: the validator rejects CD, the judge's labels c1..c4
    are CA, CB, CC, CE in that order."""
    return reviewer_reply(CA, CB, CC, CD, CE)


def every_kind_verdicts() -> JudgeReply:
    """CA accepted with a lower severity, CB accepted reworded, CC rejected, CE left out."""
    return judge_reply(
        item("c1", "accept", severity="minor"),
        item("c2", "accept", message=REWORDED),
        item("c3", "reject", reason="Not a problem here."),
    )


class QuoteRejectingValidator(FakeCandidateValidator):
    """Rejects every candidate whose quote is `BAD_QUOTE`; accepts the others."""

    def validate(
        self, root: Any, assignments: Any, candidates: Any, accepted: Any = ()
    ) -> CandidateValidation:
        """Record the call, then split the candidates."""
        super().validate(root, assignments, candidates, accepted)
        good = tuple(c for c in candidates if not _is_bad(c))
        bad = tuple(c for c in candidates if _is_bad(c))
        return CandidateValidation(accepted=good, rejected=tuple(_rejected(c) for c in bad))


class ExplodingValidator(FakeCandidateValidator):
    """Fails in an unexpected way."""

    def validate(
        self, root: Any, assignments: Any, candidates: Any, accepted: Any = ()
    ) -> CandidateValidation:
        """Always raises."""
        raise RuntimeError("validator exploded")


def _is_bad(finding: Finding) -> bool:
    return finding.evidence is not None and finding.evidence.quote == BAD_QUOTE


def _rejected(finding: Finding) -> JudgedFinding:
    return JudgedFinding(
        finding=finding,
        verdict=Verdict.REJECTED,
        reason="validator: the quote is not in the file",
        adjusted_severity=finding.severity,
    )


def rails(
    reviewer: FakeLLMClient,
    judge: FakeLLMClient | None = None,
    validator: FakeCandidateValidator | None = None,
    judge_limits: dict[str, Any] | None = None,
    **limits: Any,
) -> dict[str, Any]:
    """The `reviewing`, `validating` and `judging` services for `GraphServices`.

    The judge uses `judge` (a client that answers an empty verdict list when it is None).
    """
    templates = JinjaTextTemplates(TEMPLATES_DIR)
    judging_llm = judge or FakeLLMClient({"judge": [judge_reply()]})
    judge_config = JudgeConfig(
        **({"max_prompt_chars": 80_000, "context_lines": 8} | (judge_limits or {}))
    )
    return {
        "reviewing": ReviewService(
            reviewer, LocalSourceFiles(), templates, config(**limits), COURSE
        ),
        "validating": ValidationService(validator or FakeCandidateValidator()),
        "judging": JudgeService(judging_llm, LocalSourceFiles(), templates, judge_config, COURSE),
    }
