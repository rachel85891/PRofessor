"""The committed HW07 (DTOs between the layers), approved through the authoring flow on
2026-12-07: its decisions on made-up names and code."""

from pathlib import Path

import pytest
import yaml

from hw_checker.adapters.architecture_evidence import LocalArchitectureEvidenceReader
from hw_checker.config.settings import REPO_ROOT
from hw_checker.domain import CheckInput, Feedback, Finding, ItemStatus, Requirement, Severity
from tests.unit.repo_content.test_hw05_assignment import ALL, COURSE, HW05, _round
from tests.unit.repo_content.test_hw06_assignment import CHECKER, HW06, LIB, WEB, write

HW07 = next(a for a in ALL if a.id == "hw07")
IDS = (
    "hw07-dto-validation",
    "hw07-dto-no-methods",
    "hw07-response-dto-no-secrets",
    "hw07-secret-dto-is-request",
    "hw07-controller-no-entity",
    "hw07-controller-entities-layer-type",
    "hw07-controller-plain-model",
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


CONTEXT = (
    "public class ShopContext : DbContext\n"
    "{\n"
    "    public DbSet<User> Users { get; set; }\n"
    "    public DbSet<Order> Orders { get; set; }\n"
    "    public DbSet<Category> Categories { get; set; }\n"
    "}\n"
)
ENTITY_TYPES = (
    "public class User { }\npublic class Order { }\npublic class Category { }\n"
    "public class PasswordToCheck { }\npublic record UserDto(int Id);\n"
)
SHOP = {**API, "Data/Context.cs": CONTEXT, "Entities/E.cs": ENTITY_TYPES}
TIERS = (
    "hw07-controller-no-entity",
    "hw07-controller-entities-layer-type",
    "hw07-controller-plain-model",
)


def api(code: str) -> dict[str, str]:
    return {**SHOP, "Api/C.cs": code}


def tiers_fired(root: Path, files: dict[str, str]) -> dict[str, tuple[Finding, ...]]:
    """The findings of each controller tier on the made-up repo; an empty one did not fire."""
    write(root, files)
    fired: dict[str, tuple[Finding, ...]] = {}
    for tier in TIERS:
        outcome = CHECKER.check(
            CheckInput(
                repo_dir=root,
                assignment=HW07,
                requirement=requirement(tier),
                architecture=LocalArchitectureEvidenceReader().scan(root),
            )
        )
        assert isinstance(outcome, tuple), outcome
        fired[tier] = outcome
    return fired


def only(fired: dict[str, tuple[Finding, ...]]) -> list[str]:
    return [tier for tier, found in fired.items() if found]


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
    assert severities.pop("hw07-controller-entities-layer-type") is Severity.MAJOR
    assert severities.pop("hw07-controller-plain-model") is Severity.MINOR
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
    **SHOP,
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
    outcome = tiers_fired(tmp_path, controller("User"))["hw07-controller-no-entity"]

    assert len(outcome) == 1
    assert outcome[0].evidence is not None
    assert outcome[0].evidence.file_path == "Api/Controllers/UsersController.cs"


def test_a_test_project_with_a_non_dto_type_fires_no_tier(tmp_path: Path) -> None:
    files = {
        **SHOP,
        "Api.Tests/Api.Tests.csproj": LIB,
        "Api.Tests/T.cs": (
            "public ActionResult Post([FromBody] User a, [FromBody] PasswordToCheck b) { }\n"
            "public Task<ActionResult<Result>> Get() { }\n"
        ),
    }
    assert only(tiers_fired(tmp_path, files)) == []


# ---------------------------------------------------------------- 3b. the three tiers


def test_an_action_taking_a_database_entity_fires_the_critical_tier_only(tmp_path: Path) -> None:
    fired = tiers_fired(tmp_path, api("public ActionResult Post([FromBody] User user) { }"))

    assert only(fired) == ["hw07-controller-no-entity"]
    assert requirement("hw07-controller-no-entity").severity is Severity.CRITICAL


def test_an_entity_is_found_by_its_type_not_by_its_dbset_property_name(tmp_path: Path) -> None:
    code = "public Task<ActionResult<List<Category>>> Get() { }"

    assert only(tiers_fired(tmp_path, api(code))) == ["hw07-controller-no-entity"]


@pytest.mark.parametrize(
    "code",
    [
        "public ActionResult Post([FromBody] Models.User? user) { }",
        "public ActionResult Post([FromBody] List<User> users) { }",
        "public Task<ActionResult<IEnumerable<User>>> Get() { }",
    ],
)
def test_an_entity_in_a_namespace_a_nullable_or_a_collection_is_found(
    tmp_path: Path, code: str
) -> None:
    assert only(tiers_fired(tmp_path, api(code))) == ["hw07-controller-no-entity"]


def test_a_type_of_the_entities_project_without_a_dbset_fires_the_major_tier_only(
    tmp_path: Path,
) -> None:
    fired = tiers_fired(
        tmp_path, api("public ActionResult Login([FromBody] PasswordToCheck p) { }")
    )

    assert only(fired) == ["hw07-controller-entities-layer-type"]
    assert requirement("hw07-controller-entities-layer-type").severity is Severity.MAJOR


def test_a_plain_model_outside_the_entities_project_fires_the_minor_tier_only(
    tmp_path: Path,
) -> None:
    code = "class LoginRequest { }\npublic ActionResult Login([FromBody] LoginRequest r) { }"
    fired = tiers_fired(tmp_path, api(code))

    assert only(fired) == ["hw07-controller-plain-model"]
    assert requirement("hw07-controller-plain-model").severity is Severity.MINOR


def test_a_plain_result_class_returned_by_an_action_fires_the_minor_tier(tmp_path: Path) -> None:
    fired = tiers_fired(tmp_path, api("public Task<ActionResult<Result>> Get() { }"))

    assert only(fired) == ["hw07-controller-plain-model"]


EARLY = {**API, "Entities/E.cs": "public record UserDto(int Id);\n"}
EARLY_ACTION = "public ActionResult Post([FromBody] User user) { }\n"


def test_in_a_repo_with_no_dbset_a_plain_user_class_in_the_api_project_is_the_minor_tier(
    tmp_path: Path,
) -> None:
    files = {**EARLY, "Api/C.cs": "public class User { }\n" + EARLY_ACTION}

    assert only(tiers_fired(tmp_path, files)) == ["hw07-controller-plain-model"]


def test_in_a_repo_with_no_dbset_a_user_class_in_the_entities_project_is_the_major_tier(
    tmp_path: Path,
) -> None:
    files = {
        **EARLY,
        "Entities/User.cs": "public class User { }\n",
        "Api/C.cs": EARLY_ACTION,
    }

    assert only(tiers_fired(tmp_path, files)) == ["hw07-controller-entities-layer-type"]


def test_in_a_repo_with_no_dbset_a_controller_with_only_dtos_fires_no_tier(tmp_path: Path) -> None:
    code = (
        "public ActionResult Post([FromBody] UserDto a) { }\n"
        "public ActionResult<UserDto> Get() { }\n"
    )

    assert only(tiers_fired(tmp_path, {**EARLY, "Api/C.cs": code})) == []


def test_dtos_and_simple_types_fire_no_tier(tmp_path: Path) -> None:
    code = (
        "public ActionResult Post([FromBody] UserDto a, [FromQuery] int n, [FromRoute] Guid g) {}\n"
        "public Task<ActionResult<List<OrderDto>>> Get() { }\n"
        "public Task<IActionResult> Put([FromBody] Models.CategoryDTO c) { }\n"
        "public ActionResult<string> Name() { }\n"
    )
    assert only(tiers_fired(tmp_path, api(code))) == []


def test_an_action_using_all_three_kinds_is_noted_once_per_tier(tmp_path: Path) -> None:
    code = (
        "class LoginRequest { }\n"
        "public ActionResult A([FromBody] User u, [FromBody] PasswordToCheck p, "
        "[FromBody] LoginRequest r) { }\n"
    )
    fired = tiers_fired(tmp_path, api(code))

    assert only(fired) == list(TIERS)
    [entity] = fired["hw07-controller-no-entity"]
    [layer] = fired["hw07-controller-entities-layer-type"]
    [plain] = fired["hw07-controller-plain-model"]
    assert "`User`" in entity.message_en and "PasswordToCheck" not in entity.message_en
    assert "`PasswordToCheck`" in layer.message_en and "`User`" not in layer.message_en
    assert "`LoginRequest`" in plain.message_en and "PasswordToCheck" not in plain.message_en


def code_for(name: str) -> str:
    return f"class LoginRequest {{ }}\npublic ActionResult A([FromBody] {name} x) {{ }}\n"


def test_each_tier_finding_names_the_type_and_not_the_signature(tmp_path: Path) -> None:
    expected = {
        "User": (
            "hw07-controller-no-entity",
            "`User` (Api/C.cs, line 2): a database entity, not a DTO.",
        ),
        "PasswordToCheck": (
            "hw07-controller-entities-layer-type",
            "`PasswordToCheck` (Api/C.cs, line 2): declared in the entities project, not a DTO.",
        ),
        "LoginRequest": (
            "hw07-controller-plain-model",
            "`LoginRequest` (Api/C.cs, line 2): not a DTO.",
        ),
    }
    for index, (name, (tier, text)) in enumerate(expected.items()):
        fired = tiers_fired(tmp_path / str(index), api(code_for(name)))
        [found] = fired[tier]
        assert text in found.message_en
        assert "FromBody" not in found.message_en
        assert (found.message_he or "").startswith(f"`{name}` (Api/C.cs, שורה 2):")
        assert found.evidence is not None and "[FromBody]" in found.evidence.quote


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
        "public record UserDTOResponseLogin(int userId, string email, string password);",
        "public record UserResponseDto(int id, string passwordHash);",
        "public record UserResponseDto(int id, string hash, string salt);",
    ],
)
def test_a_lowercase_secret_parameter_in_a_response_dto_is_found(tmp_path: Path, text: str) -> None:
    assert not passes("hw07-response-dto-no-secrets", tmp_path, entities(text))


@pytest.mark.parametrize(
    "text",
    [
        "public record UserDTOLogin(string email, string password);",
        "public record UserDTOResponseLogin(int userId, string email);",
    ],
)
def test_neither_secret_requirement_fires_on_a_login_request_or_clean_response(
    tmp_path: Path, text: str
) -> None:
    assert passes("hw07-response-dto-no-secrets", tmp_path, entities(text))
    assert passes("hw07-secret-dto-is-request", tmp_path, entities(text))


def test_a_lowercase_password_in_a_plain_dto_is_found(tmp_path: Path) -> None:
    text = "public record UserDto(int id, string password);"
    assert not passes("hw07-secret-dto-is-request", tmp_path, entities(text))


def test_a_lowercase_password_in_a_request_dto_is_not_found(tmp_path: Path) -> None:
    text = "public record UserDtoRequest(string password);"
    assert passes("hw07-secret-dto-is-request", tmp_path, entities(text))


def test_hash_and_salt_match_in_any_case_but_only_as_a_whole_word_in_a_plain_dto(
    tmp_path: Path,
) -> None:
    """Decision: Hash and Salt are case-insensitive too; `hashtag` is a word start in the
    response pattern (accepted: no realistic response field) but not in the plain-DTO one."""
    hashtag = "public record UserDto(int id, string hashtag);"
    assert passes("hw07-secret-dto-is-request", tmp_path, entities(hashtag))
    assert not passes(
        "hw07-secret-dto-is-request", tmp_path, entities("public record UserDto(string salt);")
    )
    assert not passes(
        "hw07-response-dto-no-secrets",
        tmp_path,
        entities("public record UserResponseDto(string hashtag);"),
    )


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


def test_the_note_rules_keep_the_fixer_notes_short_and_the_naming_note_honest() -> None:
    use = next(r for r in HW07.review_rules.rules if r.id == "hw07-dto-use-note")
    naming = next(r for r in COURSE.rules.rules if r.id == "naming")
    use_text = " ".join(use.text.split())
    naming_text = " ".join(naming.text.split())

    assert "one note per type per file" in use_text
    assert "the other actions of that file get no note" in use_text
    assert "keeps the wording of this rule's example" in use_text
    assert "only above a controller action, never above a class" in use_text
    assert "never asks a question" in use_text
    assert "above the entity class" not in use_text
    assert "has no DTO of its own" not in use_text
    assert "only for a name that breaks the convention" in naming_text
    assert "never for one that already follows it" in naming_text
    assert "never mixed with another question" in naming_text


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
