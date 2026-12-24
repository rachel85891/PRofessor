"""Synthetic data for the reviewer's tests: an invented repo, assignments and replies."""

from pathlib import Path

from hw_checker.adapters.jinja_templates import JinjaTextTemplates
from hw_checker.domain import (
    Assignment,
    AssignmentResult,
    NotEvaluated,
    NotEvaluatedReason,
    RequirementKind,
    ReviewerCandidate,
    ReviewerReply,
    Severity,
)
from hw_checker.domain.assignment import CodeScope
from hw_checker.prompts import TEMPLATES_DIR
from hw_checker.services.reviewing import ReviewerConfig, ReviewService
from tests.fakes.files import FakeSourceFiles
from tests.fakes.llm import FakeLLMClient
from tests.unit.domain import builders
from tests.unit.services.fixer_data import COURSE

ROOT = Path("work/dana__api")
RUN_ID = "run-1"
CONTROLLER = "Controllers/UsersController.cs"
SERVICE = "Services/PasswordService.cs"
PROGRAM = "Program.cs"
CONTROLLER_TEXT = (
    "public class UsersController\r\n{\r\n    private readonly PasswordService _service;\r\n}\r\n"
)
SERVICE_TEXT = (
    "\ufeffpublic class PasswordService\n{\n    public int Score(string p) => p.Length;\n}\n"
)
PROGRAM_TEXT = "var app = builder.Build();\napp.Run();\n"
FILES = {
    CONTROLLER: CONTROLLER_TEXT.encode(),
    SERVICE: SERVICE_TEXT.encode(),
    PROGRAM: PROGRAM_TEXT.encode(),
    "Api.csproj": b'<Project Sdk="Microsoft.NET.Sdk.Web"></Project>\n',
    "appsettings.json": b"{}\n",
    "bin/Debug/Api.dll": b"binary",
}

INTERFACE = builders.requirement(
    id="hw04-interface",
    title="Controllers receive the service through its interface",
    description="Both controllers.",
    severity=Severity.MAJOR,
    allowed_alternatives=("A constructor parameter or a property",),
    reviewer_guidance="Look at the constructor of each controller.",
    lenient_notes=("The name of the interface",),
    concerns=CodeScope(files=("**/Controllers/*.cs",)),
)
LAYERS = builders.requirement(
    id="hw04-layers",
    title="The service lives in its own project",
    severity=Severity.MINOR,
    concerns=CodeScope(roles=("services", "api")),
)
BUILDS = builders.requirement(
    id="hw04-builds", title="The project builds", kind=RequirementKind.BUILD
)
HW04 = Assignment(
    id="hw04",
    order=4,
    title="Password strength",
    requirements=(INTERFACE, LAYERS, BUILDS),
    lenient_notes=("Comments in Hebrew",),
)
OTHER = Assignment(
    id="hw05",
    order=5,
    title="Database",
    requirements=(
        builders.requirement(id="hw05-context", title="One DbContext", severity=Severity.MINOR),
    ),
)


def awaiting(*requirement_ids: str) -> tuple[NotEvaluated, ...]:
    """`not_evaluated` entries saying the requirements wait for the reviewer."""
    return tuple(
        NotEvaluated(requirement_id=i, reason=NotEvaluatedReason.AWAITING_REVIEWER)
        for i in requirement_ids
    )


RESULTS = (
    AssignmentResult(assignment_id="hw04", not_evaluated=awaiting("hw04-interface", "hw04-layers")),
    AssignmentResult(assignment_id="hw05", not_evaluated=awaiting("hw05-context")),
)
ASSIGNMENTS = (HW04, OTHER)


def candidate(**overrides: object) -> ReviewerCandidate:
    """A valid candidate for `hw04-interface`; override fields to break it."""
    values: dict[str, object] = {
        "requirement_id": "hw04-interface",
        "file": CONTROLLER,
        "line_start": 3,
        "line_end": 3,
        "quote": "private readonly PasswordService _service;",
        "severity": "major",
        "message": "UsersController takes the concrete PasswordService, not its interface.",
        "confidence": 0.8,
    }
    return ReviewerCandidate.model_validate(values | overrides)


def reply(*candidates: ReviewerCandidate, checked: tuple[str, ...] = ()) -> ReviewerReply:
    """A reply with `candidates`; `checked` defaults to the pending ids of `RESULTS`."""
    return ReviewerReply(
        candidates=candidates,
        checked=checked or ("hw04-interface", "hw04-layers", "hw05-context"),
    )


def config(**overrides: object) -> ReviewerConfig:
    """The reviewer's config for tests; override fields to change a limit."""
    values: dict[str, object] = {
        "max_review_chars": 50_000,
        "max_file_chars": 12_000,
        "max_prompt_chars": 80_000,
        "source_suffixes": (".cs", ".csproj"),
        "ignored_globs": ("launchSettings.json",),
        "skip_dirs": ("bin", "obj", ".git"),
        "max_findings_per_repo": 20,
    }
    return ReviewerConfig(**(values | overrides))  # type: ignore[arg-type]


def service(
    llm: FakeLLMClient,
    files: dict[str, bytes] | None = None,
    real_templates: bool = False,
    **limits: object,
) -> ReviewService:
    """A `ReviewService` over fakes (the real templates when `real_templates`)."""
    from tests.fakes.files import FakeTextTemplates

    templates = JinjaTextTemplates(TEMPLATES_DIR) if real_templates else FakeTextTemplates()
    return ReviewService(
        llm,
        FakeSourceFiles({ROOT: FILES if files is None else files}),
        templates,
        config(**limits),
        COURSE,
    )
