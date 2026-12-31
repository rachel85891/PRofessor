"""Synthetic data for the judge's tests: candidates over the reviewer's invented repo."""

from typing import Any

from hw_checker.adapters.jinja_templates import JinjaTextTemplates
from hw_checker.domain import (
    Evidence,
    Finding,
    FindingSource,
    JudgeReply,
    JudgeVerdictItem,
    Severity,
)
from hw_checker.prompts import TEMPLATES_DIR
from hw_checker.services.judging import JudgeConfig, JudgeService
from tests.fakes.files import FakeSourceFiles, FakeTextTemplates
from tests.fakes.llm import FakeLLMClient
from tests.unit.services.fixer_data import COURSE
from tests.unit.services.reviewer_data import (
    ASSIGNMENTS as REVIEWER_ASSIGNMENTS,
)
from tests.unit.services.reviewer_data import (
    CONTROLLER,
    FILES,
    PROGRAM,
    RESULTS,
    ROOT,
)

RUN_ID = "run-1"
FIRST_ID = "internal-id-first"
SECOND_ID = "internal-id-second"
HW04, HW05 = REVIEWER_ASSIGNMENTS
ASSIGNMENTS = (
    HW04.model_copy(update={"taught_techniques": ("interfaces", "dependency injection")}),
    HW05,
)
RESULTS_ALL = RESULTS


def finding(**overrides: Any) -> Finding:
    """A valid llm finding on `hw04-interface`, line 3 of the controller."""
    values: dict[str, Any] = {
        "id": FIRST_ID,
        "requirement_id": "hw04-interface",
        "assignment_id": "hw04",
        "severity": Severity.MAJOR,
        "message_en": "UsersController takes the concrete PasswordService, not its interface.",
        "evidence": Evidence(
            file_path=CONTROLLER,
            line_start=3,
            line_end=3,
            quote="private readonly PasswordService _service;",
        ),
        "source": FindingSource.LLM,
        "confidence": 0.8,
    }
    return Finding.model_validate(values | overrides)


def second() -> Finding:
    """A finding on `hw05-context`, the two lines of `Program.cs`."""
    return finding(
        id=SECOND_ID,
        requirement_id="hw05-context",
        assignment_id="hw05",
        severity=Severity.MINOR,
        message_en="Program.cs builds the app but never registers a DbContext.",
        evidence=Evidence(
            file_path=PROGRAM, line_start=1, line_end=2, quote="var app = builder.Build();"
        ),
        confidence=0.6,
    )


def item(candidate: str = "c1", decision: str = "accept", **fields: Any) -> JudgeVerdictItem:
    """One verdict item of a reply."""
    values: dict[str, Any] = {"candidate": candidate, "decision": decision, "reason": "Correct."}
    return JudgeVerdictItem.model_validate(values | fields)


def reply(*items: JudgeVerdictItem) -> JudgeReply:
    """A reply with `items`."""
    return JudgeReply(verdicts=items)


def config(**overrides: object) -> JudgeConfig:
    """The judge's config for tests."""
    values: dict[str, object] = {
        "max_prompt_chars": 80_000,
        "context_lines": 8,
        "max_file_chars": 12_000,
        "max_context_chars": 20_000,
        "max_listed_files": 200,
        "source_suffixes": (".cs", ".csproj"),
        "ignored_globs": ("launchSettings.json", "*.deps.json"),
        "skip_dirs": ("bin", "obj"),
    }
    return JudgeConfig(**(values | overrides))  # type: ignore[arg-type]


def service(
    llm: FakeLLMClient,
    files: dict[str, bytes] | None = None,
    real_templates: bool = False,
    **limits: object,
) -> JudgeService:
    """A `JudgeService` over fakes (the real templates when `real_templates`)."""
    templates = JinjaTextTemplates(TEMPLATES_DIR) if real_templates else FakeTextTemplates()
    return JudgeService(
        llm,
        FakeSourceFiles({ROOT: FILES if files is None else files}),
        templates,
        config(**limits),
        COURSE,
    )
