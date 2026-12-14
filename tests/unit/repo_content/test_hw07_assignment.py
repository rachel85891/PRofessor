"""The committed HW07 (DTOs between the layers), approved through the authoring flow on
2026-12-07: its decisions on made-up names and code."""

from pathlib import Path

import pytest
import yaml

from hw_checker.adapters.architecture_evidence import LocalArchitectureEvidenceReader
from hw_checker.config.settings import REPO_ROOT
from hw_checker.domain import CheckInput, Feedback, ItemStatus, Requirement, Severity
from tests.unit.repo_content.test_hw05_assignment import ALL, COURSE, HW05, _round
from tests.unit.repo_content.test_hw06_assignment import CHECKER, HW06, LIB, WEB, write

HW07 = next(a for a in ALL if a.id == "hw07")
IDS = (
    "hw07-dto-validation",
    "hw07-dto-no-methods",
    "hw07-response-dto-no-secrets",
    "hw07-secret-dto-is-request",
    "hw07-controller-no-entity",
    "hw07-dto-per-entity",
    "hw07-automapper-package",
    "hw07-create-map",
    "hw07-add-automapper",
    "hw07-imapper-injected",
)
NEVER = ("hw07-dto-not-judged", "hw07-service-return-not-judged", "hw07-ioptions-not-taught")
API = {"Api/Api.csproj": WEB, "Entities/Entities.csproj": LIB, "Data/Data.csproj": LIB}


def requirement(requirement_id: str) -> Requirement:
    return next(r for r in HW07.requirements if r.id == requirement_id)


def passes(requirement_id: str, root: Path, files: dict[str, str]) -> bool:
    """Whether the real check of the requirement finds nothing wrong in the made-up repo."""
    write(root, files)
    item = requirement(requirement_id)
    outcome = CHECKER.check(
        CheckInput(
            repo_dir=root,
            assignment=HW07,
            requirement=item,
            architecture=LocalArchitectureEvidenceReader().scan(root),
        )
    )
    assert isinstance(outcome, tuple), outcome
    return not outcome


def api(code: str) -> dict[str, str]:
    return {**API, "Api/C.cs": code}


def entities(code: str) -> dict[str, str]:
    return {**API, "Entities/E.cs": code}


# ---------------------------------------------------------------- 1. approved and routed


def test_hw07_is_approved_latest_and_applies_to_every_repo() -> None:
    folder = REPO_ROOT / "assignments" / "hw07"
    raw = yaml.safe_load((folder / "requirements.yaml").read_text("utf-8"))
    rules = yaml.safe_load((folder / "review_rules.yaml").read_text("utf-8"))
    raw_items = [*rules["rules"], *rules["examples"]]

    assert (HW07.id, HW07.order) == ("hw07", 7)
    assert [item["status"] for item in raw["requirements"]] == ["approved"] * len(HW07.requirements)
    assert [item["status"] for item in raw_items] == ["approved"] * len(raw_items)
    assert all(r.status is ItemStatus.APPROVED for r in HW07.requirements)
    assert all(r.status is ItemStatus.APPROVED for r in HW07.review_rules.rules)
    assert HW07.ends_when is None
    assert HW07.applies_when is None and HW07.skip_when is None
    assert [r.id for r in HW07.requirements] == list(IDS)


# ---------------------------------------------------------------- 2. notes only


def test_every_requirement_is_notes_only_with_its_severity_and_dependencies() -> None:
    assert all(r.feedback is Feedback.NOTES_ONLY for r in HW07.requirements)
    severities = {r.id: r.severity for r in HW07.requirements}
    assert severities.pop("hw07-controller-no-entity") is Severity.CRITICAL
    assert severities.pop("hw07-dto-validation") is Severity.MINOR
    assert severities.pop("hw07-secret-dto-is-request") is Severity.MINOR
    assert set(severities.values()) == {Severity.MAJOR} and len(severities) == 7
    depending = {r.id: r.depends_on for r in HW07.requirements if r.depends_on}
    assert depending == dict.fromkeys(
        ("hw07-create-map", "hw07-add-automapper", "hw07-imapper-injected"),
        ("hw07-automapper-package",),
    )


def test_the_dto_per_entity_item_is_for_the_reviewer_and_the_rest_are_code_patterns() -> None:
    reviewer = requirement("hw07-dto-per-entity")
    assert reviewer.kind.value == "code" and reviewer.check is None
    others = [r for r in HW07.requirements if r is not reviewer]
    assert all(r.check == "code_patterns" for r in others)


# ---------------------------------------------------------------- 3. patterns, on made-up text


@pytest.mark.parametrize(
    "code",
    [
        "public async Task<ActionResult<Order>> Get(int id) { }",
        "public ActionResult Post([FromBody] User user) { }",
        "public ActionResult<IEnumerable<Category>> Get() { }",
    ],
)
def test_a_controller_action_with_an_entity_is_found(tmp_path: Path, code: str) -> None:
    assert not passes("hw07-controller-no-entity", tmp_path, api(code))


@pytest.mark.parametrize(
    "code",
    [
        "public async Task<ActionResult<OrderDto>> Get(int id) { }",
        "public ActionResult Post([FromBody] UserDto dto) { }",
        "public ActionResult Get([FromQuery] int id) { }",
        "public Task<IActionResult> Get() { }",
        "public Task<string> Get() { }",
    ],
)
def test_a_controller_action_with_dtos_or_simple_types_is_not_found(
    tmp_path: Path, code: str
) -> None:
    assert passes("hw07-controller-no-entity", tmp_path, api(code))


def test_an_entity_in_a_non_api_project_does_not_count(tmp_path: Path) -> None:
    files = {**API, "Data/C.cs": "public ActionResult<Order> Get(int id) { }"}
    assert passes("hw07-controller-no-entity", tmp_path, files)


TESTED = {
    **API,
    "Api.Tests/Api.Tests.csproj": LIB,
    "Api.Tests/UsersTests.cs": "private async Task<User> SaveUserAsync(string email) { }",
}


def controller(result: str) -> dict[str, str]:
    code = f"public async Task<ActionResult<{result}>> Get(int id) {{ }}"
    return {**TESTED, "Api/Controllers/UsersController.cs": code}


def test_a_test_project_helper_returning_an_entity_is_not_a_controller_action(
    tmp_path: Path,
) -> None:
    assert passes("hw07-controller-no-entity", tmp_path, controller("UserDto"))


def test_a_real_controller_is_still_found_next_to_a_test_project(tmp_path: Path) -> None:
    write(tmp_path, controller("User"))
    outcome = CHECKER.check(
        CheckInput(
            repo_dir=tmp_path,
            assignment=HW07,
            requirement=requirement("hw07-controller-no-entity"),
            architecture=LocalArchitectureEvidenceReader().scan(tmp_path),
        )
    )
    assert isinstance(outcome, tuple) and len(outcome) == 1
    assert outcome[0].evidence is not None
    assert outcome[0].evidence.file_path == "Api/Controllers/UsersController.cs"


@pytest.mark.parametrize(
    "code",
    ['public string Full() { return "x"; }', 'public string Full() => "x";'],
)
def test_a_dto_method_with_a_body_is_found(tmp_path: Path, code: str) -> None:
    text = "public class UserDto\n{\n    " + code + "\n}\n"
    assert not passes("hw07-dto-no-methods", tmp_path, entities(text))


@pytest.mark.parametrize(
    "text",
    [
        "public record UserDto(int Id);",
        "class UserDto\n{\n    public int Id { get; set; }\n    public int N { get; set; }\n}",
        "public class UserDto\n{\n    public UserDto(int id) { Id = id; }\n    int Id { get; }\n}",
    ],
)
def test_a_data_only_dto_has_no_method(tmp_path: Path, text: str) -> None:
    assert passes("hw07-dto-no-methods", tmp_path, entities(text))


@pytest.mark.parametrize(
    "text",
    [
        "public record UserResponseDto(int Id, string Password);",
        "public class UserOutput { public string PasswordHash { get; set; } }",
    ],
)
def test_a_password_in_a_response_dto_is_found(tmp_path: Path, text: str) -> None:
    assert not passes("hw07-response-dto-no-secrets", tmp_path, entities(text))


@pytest.mark.parametrize(
    "text",
    [
        "public record UserRequestDto(string Email, string Password);",
        "public record UserResponseDto(int Id, string Email);",
    ],
)
def test_a_request_password_or_a_clean_response_is_not_found(tmp_path: Path, text: str) -> None:
    assert passes("hw07-response-dto-no-secrets", tmp_path, entities(text))


def test_a_password_in_a_plain_dto_is_found(tmp_path: Path) -> None:
    text = "public record UserDto(int Id, string Password);"
    assert not passes("hw07-secret-dto-is-request", tmp_path, entities(text))


@pytest.mark.parametrize(
    "text",
    [
        "public record LoginDto(string Password);",
        "public record UserRequestDto(string Password);",
        "public record SignUpDto(string Password);",
    ],
)
def test_a_password_in_a_login_request_or_sign_up_dto_is_not_found(
    tmp_path: Path, text: str
) -> None:
    assert passes("hw07-secret-dto-is-request", tmp_path, entities(text))


@pytest.mark.parametrize(
    "text",
    [
        "public class UserDto\n{\n    [Required]\n    public string Name { get; set; }\n}",
        "public record UserDto([property: Required] string Name);",
    ],
)
def test_a_validation_attribute_in_the_entities_project_passes(tmp_path: Path, text: str) -> None:
    assert passes("hw07-dto-validation", tmp_path, entities(text))


def test_no_validation_attribute_or_one_outside_the_entities_project_fails(tmp_path: Path) -> None:
    files = {
        **entities("public record UserDto(string Name);"),
        "Data/D.cs": "class D { [Required] public string Name { get; set; } }",
    }
    assert not passes("hw07-dto-validation", tmp_path, files)


def test_an_automapper_reference_in_a_csproj_passes(tmp_path: Path) -> None:
    name = "AutoMapper.Extensions.Microsoft.DependencyInjection"
    ref = f'<ItemGroup><PackageReference Include="{name}" Version="12.0.1" /></ItemGroup>'
    files = {**API, "Api/Api.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web">' + ref + "</Project>"}
    assert passes("hw07-automapper-package", tmp_path, files)


def test_no_automapper_reference_or_one_under_bin_or_obj_fails(tmp_path: Path) -> None:
    ref = '<PackageReference Include="AutoMapper" Version="12.0.1" />'
    files = {
        **API,
        "Api/bin/Debug/Old.csproj": ref,
        "Api/obj/Old.csproj": ref,
    }
    assert not passes("hw07-automapper-package", tmp_path, files)


def test_create_map_matches_code_and_not_a_comment(tmp_path: Path) -> None:
    code = "class P : Profile { P() { CreateMap<User, UserDto>(); } }"
    assert passes("hw07-create-map", tmp_path, api(code))
    assert not passes("hw07-create-map", tmp_path / "c", api("// CreateMap<User, UserDto>();"))


def test_add_automapper_matches_code_and_not_a_comment(tmp_path: Path) -> None:
    code = "class S { void M() { services.AddAutoMapper(typeof(Program)); } }"
    assert passes("hw07-add-automapper", tmp_path, api(code))
    assert not passes("hw07-add-automapper", tmp_path / "c", api("// services.AddAutoMapper(x);"))


@pytest.mark.parametrize(
    "code",
    [
        "public class UsersController { public UsersController(IMapper mapper) { } }",
        "public class UsersController(IMapper mapper) { }",
    ],
)
def test_an_imapper_parameter_is_found_and_a_comment_is_not(tmp_path: Path, code: str) -> None:
    assert passes("hw07-imapper-injected", tmp_path, api(code))
    assert not passes("hw07-imapper-injected", tmp_path / "c", api("// inject IMapper mapper"))


# ---------------------------------------------------------------- 4. review rules


def test_the_note_only_rules_point_at_hw07_requirements_and_carry_a_note() -> None:
    notes = [r for r in HW07.review_rules.rules if r.kind.value == "note_only"]
    ids = {r.id for r in HW07.requirements}

    assert {r.id for r in notes} == {
        "hw07-dto-use-note",
        "hw07-automapper-note",
        "hw07-dto-content-note",
    }
    for rule in notes:
        assert rule.when_found and set(rule.when_found) <= ids, rule.id
        assert rule.note_section is not None, rule.id
        assert rule.example is not None and rule.approved_notes, rule.id


def test_the_never_mention_rules_are_in_effect_in_an_hw07_round_and_not_an_hw06_one() -> None:
    in_hw07, _, _ = _round(HW07)
    in_hw06, _, _ = _round(HW06)
    never = [r for r in HW07.review_rules.rules if r.kind.value == "never_mention"]

    assert {r.id for r in never} == set(NEVER)
    assert all({role.value for role in r.applies_to} == {"fixer", "judge", "writer"} for r in never)
    assert set(NEVER) <= in_hw07
    assert not set(NEVER) & in_hw06
    assert all(r.replaces is None for r in HW07.review_rules.rules)


# ---------------------------------------------------------------- 5. earlier items regress


def test_the_items_that_ended_before_hw07_are_not_in_an_hw07_round() -> None:
    in_round, notes, requirements = _round(HW07)
    ended = ("hw04", "hw05", "hw06")
    ended_notes = {n.text for a in ALL for n in a.lenient_note_ends if n.until in ended}
    ended_requirements = {r.id for a in ALL for r in a.requirements if r.until in ended}
    ended_rules = {
        r.id
        for rules in (COURSE.rules, *(a.review_rules for a in ALL))
        for r in (*rules.rules, *rules.examples)
        if r.until in ended
    }

    assert ended_notes and ended_requirements and ended_rules
    assert not ended_notes & set(notes)
    assert not ended_requirements & requirements
    assert not ended_rules & in_round


def test_hw05_requirements_without_an_end_are_in_an_hw07_round() -> None:
    _, _, requirements = _round(HW07)

    assert "hw05-methods-async" in requirements
    assert HW05.id == "hw05"
