"""Builders for the judge tests: made-up C# files, findings and round requirements."""

from pathlib import Path
from typing import Any

from hw_checker.domain import (
    Evidence,
    Finding,
    FindingSource,
    HttpMethod,
    HttpProbe,
    Requirement,
    RequirementKind,
    Severity,
)
from hw_checker.judge.validators.base import RoundRequirement, ValidationContext
from tests.fakes.files import FakeSourceFiles

ROOT = Path("repo")
CONTROLLER = "Shop/Controllers/ItemsController.cs"
CONTROLLER_LINES = (
    "public class ItemsController",
    "{",
    "    public IActionResult Get(int id)",
    "    {",
    "        var item = _service.Find(id);",
    "        return Ok(item);",
    "    }",
    "}",
)


def controller_bytes(
    newline: str = "\n", *, final_newline: bool = True, bom: bool = False
) -> bytes:
    """The controller file with the chosen line ending, final newline and BOM."""
    text = newline.join(CONTROLLER_LINES) + (newline if final_newline else "")
    return (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8")


def round_requirement(
    requirement_id: str = "hw03-r2",
    assignment_id: str = "hw03",
    *,
    kind: RequirementKind = RequirementKind.CODE,
    severity: Severity = Severity.MAJOR,
) -> RoundRequirement:
    """A requirement of the round and the assignment it belongs to."""
    extra: dict[str, Any] = {}
    if kind in (RequirementKind.STRUCTURE, RequirementKind.CUSTOM):
        extra["check"] = "file_exists"
    if kind is RequirementKind.HTTP:
        extra["http_probes"] = (
            HttpProbe(
                requirement_id=requirement_id,
                assignment_id=assignment_id,
                method=HttpMethod.GET,
                path="/api/items",
                expected_status=200,
            ),
        )
    requirement = Requirement(
        id=requirement_id, title="Get returns NotFound", severity=severity, kind=kind, **extra
    )
    return RoundRequirement(assignment_id=assignment_id, requirement=requirement)


def evidence(**overrides: Any) -> Evidence:
    """Evidence at the `return Ok(item);` line of the controller."""
    values: dict[str, Any] = {
        "file_path": CONTROLLER,
        "line_start": 6,
        "line_end": 6,
        "quote": "return Ok(item);",
    }
    return Evidence.model_validate(values | overrides)


def unchecked_evidence(file_path: str) -> Evidence:
    """Evidence built without validation, for paths the model itself would refuse."""
    return Evidence.model_construct(file_path=file_path, line_start=1, line_end=1, quote="x")


def finding(**overrides: Any) -> Finding:
    """A valid llm finding on `hw03-r2` that passes every validator by default."""
    values: dict[str, Any] = {
        "id": "f-1",
        "requirement_id": "hw03-r2",
        "assignment_id": "hw03",
        "severity": Severity.MAJOR,
        "message_he": "הפעולה מחזירה 200",
        "message_en": "The action returns 200 when the item is missing.",
        "evidence": evidence(),
        "source": FindingSource.LLM,
        "confidence": 0.8,
    }
    return Finding.model_validate(values | overrides)


def context(
    files: dict[str, bytes] | None = None,
    requirements: tuple[RoundRequirement, ...] | None = None,
    accepted: tuple[Finding, ...] = (),
) -> ValidationContext:
    """A context over an in-memory working copy; by default the controller and `hw03-r2`."""
    tree = {CONTROLLER: controller_bytes()} if files is None else files
    rounds = (round_requirement(),) if requirements is None else requirements
    return ValidationContext(
        root=ROOT,
        files=FakeSourceFiles({ROOT: tree}),
        requirements={item.requirement.id: item for item in rounds},
        accepted=accepted,
    )
