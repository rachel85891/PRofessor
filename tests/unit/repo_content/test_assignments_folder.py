"""The committed assignments/ folder must always load and validate against the real checks."""

import json
import string
from collections.abc import Mapping

import yaml

from hw_checker.adapters.assignments_yaml import YamlAssignmentSource
from hw_checker.checks.deterministic.builtin import builtin_checks
from hw_checker.checks.registry import CheckRegistry
from hw_checker.config.settings import REPO_ROOT
from hw_checker.domain import (
    Assignment,
    ExpectedJson,
    Feedback,
    ItemStatus,
    OriginSource,
    RequirementKind,
    ReviewRole,
    Severity,
)
from hw_checker.services.assignments import AssignmentCatalogService
from hw_checker.services.review_policy import role_policy


def catalog() -> AssignmentCatalogService:
    source = YamlAssignmentSource(REPO_ROOT / "assignments", REPO_ROOT / "course")
    return AssignmentCatalogService(source, CheckRegistry(builtin_checks()))


def by_id(*ids: str) -> tuple[Assignment, ...]:
    assignments = {a.id: a for a in catalog().list_assignments()}
    return tuple(assignments[assignment_id] for assignment_id in ids)


def test_committed_assignments_folder_loads_general_and_hw01() -> None:
    assignments = catalog().list_assignments()

    # A prefix: a later assignment in the folder must not break this test.
    assert [(a.id, a.order) for a in assignments][:9] == [
        ("_general", 0),
        ("hw01", 1),
        ("hw02", 2),
        ("hw03", 3),
        ("hw04", 4),
        ("hw05", 5),
        ("hw06", 6),
        ("hw07", 7),
        ("hw08", 8),
    ]
    general, hw01 = by_id("_general", "hw01")
    assert [(r.id, r.severity.value) for r in general.requirements] == [
        ("gen-build", "critical"),
        ("gen-controllers", "minor"),
        ("gen-naming-types", "minor"),
        ("gen-naming-properties", "minor"),
        ("gen-naming-methods", "minor"),
        ("gen-naming-locals", "minor"),
        ("gen-file-names", "minor"),
        ("gen-controller-suffix", "minor"),
        ("gen-gitignore", "minor"),
        ("gen-no-build-output", "minor"),
        ("gen-no-absolute-paths", "major"),
    ]
    assert [(r.id, r.severity.value) for r in hw01.requirements] == [
        ("hw01-get-missing", "major"),
        ("hw01-create", "critical"),
        ("hw01-read-back", "critical"),
        ("hw01-login", "major"),
        ("hw01-login-returns-user", "minor"),
        ("hw01-login-wrong", "minor"),
        ("hw01-login-wrong-204", "minor"),
        ("hw01-update", "major"),
        ("hw01-update-read-back", "major"),
        ("hw01-data-file-in-repo", "minor"),
        ("hw01-client-pages", "major"),
        ("hw01-client-scripts", "major"),
        ("hw01-client-file-refs", "major"),
        ("hw01-client-element-ids", "major"),
        ("hw01-client-fetch-routes", "major"),
    ]
    client = [r for r in hw01.requirements if r.id.startswith("hw01-client")]
    (data_file,) = [r for r in hw01.requirements if r.id == "hw01-data-file-in-repo"]
    assert (data_file.kind, data_file.check) == (RequirementKind.CUSTOM, "data_files_in_repo")
    assert data_file.feedback is Feedback.NOTES_ONLY
    others = [r for r in hw01.requirements if r not in client and r is not data_file]
    assert all(r.kind is RequirementKind.HTTP for r in others)
    assert {r.check for r in client} == {
        "file_exists",
        "client_file_refs",
        "client_element_ids",
        "client_fetch_routes",
    }


def test_hw01_content_checks_and_wrong_login_statuses() -> None:
    (hw01,) = by_id("hw01")
    probes = {r.id: r.http_probes[0] for r in hw01.requirements if r.http_probes}

    assert probes["hw01-create"].expect_json is ExpectedJson.OBJECT
    assert probes["hw01-read-back"].expect_json is ExpectedJson.OBJECT
    assert probes["hw01-read-back"].expect_values == ("probe.user@example.com",)
    assert probes["hw01-update"].expected_status == 200
    assert probes["hw01-update"].allowed_statuses == (200, 204)
    assert probes["hw01-login-wrong"].allowed_statuses == (204, 401, 404, 400)
    assert probes["hw01-login-wrong-204"].allowed_statuses == (204,)
    assert probes["hw01-login-returns-user"].expect_json is ExpectedJson.OBJECT
    assert probes["hw01-login-returns-user"].expect_values == ("{user_id}",)
    assert probes["hw01-update-read-back"].expect_json is ExpectedJson.OBJECT
    assert probes["hw01-update-read-back"].expect_values == (
        "probe.updated@example.com",
        "{user_id}",
    )


def test_hw01_positive_passwords_and_dependencies() -> None:
    (hw01,) = by_id("hw01")
    requirements = {r.id: r for r in hw01.requirements}
    positive = ("hw01-create", "hw01-login", "hw01-login-returns-user", "hw01-update")
    wrong = ("hw01-login-wrong", "hw01-login-wrong-204")

    def password(requirement_id: str) -> str:
        body = requirements[requirement_id].http_probes[0].body
        assert body is not None
        value = json.loads(body)["password"]
        assert isinstance(value, str)
        return value

    sample = password("hw01-create")
    assert sample == "Probe9!Alpha"
    assert all(password(requirement_id) == sample for requirement_id in positive)
    assert any(char in string.ascii_uppercase for char in sample)
    assert any(char in string.ascii_lowercase for char in sample)
    assert any(char in string.digits for char in sample)
    assert any(char in string.punctuation for char in sample)
    assert all(password(requirement_id) != sample for requirement_id in wrong)
    create = requirements["hw01-create"].http_probes[0]
    assert create.expected_status == 201
    assert create.allowed_statuses == (201, 200)
    assert 400 not in create.allowed_statuses
    assert {r.id: r.depends_on for r in hw01.requirements if r.depends_on} == {
        "hw01-read-back": ("hw01-create",),
        "hw01-login": ("hw01-create",),
        "hw01-login-returns-user": ("hw01-create", "hw01-login"),
        "hw01-update": ("hw01-create",),
        "hw01-update-read-back": ("hw01-update", "hw01-read-back"),
    }


def test_committed_requirements_validate_against_the_builtin_checks() -> None:
    assert catalog().validate_all() == ()


def test_round_for_hw01_selects_general_and_hw01() -> None:
    assert [a.id for a in catalog().select_for_round("hw01")] == ["_general", "hw01"]


def test_the_created_user_id_is_captured_before_it_is_used() -> None:
    (hw01,) = by_id("hw01")
    probes = [p for r in hw01.requirements for p in r.http_probes]

    (capturing,) = [p for p in probes if p.capture is not None]
    assert capturing.requirement_id == "hw01-create"
    assert capturing.capture is not None
    assert (capturing.capture.name, capturing.capture.source) == ("user_id", "body:id")
    users = [p.requirement_id for p in probes if "user_id" in p.variables_used]
    assert users == [
        "hw01-read-back",
        "hw01-login-returns-user",
        "hw01-update",
        "hw01-update-read-back",
    ]


def test_hw02_and_hw03_are_major_notes_only_and_need_the_layer_projects() -> None:
    hw02, hw03 = by_id("hw02", "hw03")

    assert hw02.short_name == "HW2" and hw03.short_name == "HW3"
    assert [r.id for r in hw02.requirements] == [
        "hw02-layer-projects",
        "hw02-references",
        "hw02-file-access-in-repositories",
    ]
    assert [r.id for r in hw03.requirements] == [
        "hw03-layer-projects",
        "hw03-references",
        "hw03-service-interfaces",
        "hw03-service-classes-public",
        "hw03-service-interfaces-taken",
        "hw03-repository-interfaces",
        "hw03-repository-classes-public",
        "hw03-repository-interfaces-taken",
        "hw03-registered",
        "hw03-no-new-dependencies",
    ]
    for assignment in (hw02, hw03):
        first, *rest = assignment.requirements
        assert all(
            r.severity is Severity.MAJOR
            for r in assignment.requirements
            if r.check != "classes_public"
        )
        assert all(r.feedback is Feedback.NOTES_ONLY for r in assignment.requirements)
        assert first.depends_on == ()
        assert all(r.depends_on == (first.id,) for r in rest)
        references = next(r for r in assignment.requirements if r.check == "layer_references")
        assert references.params["transitive_required"] is True


def test_hw03s_classes_public_requirements_mirror_the_interface_ones() -> None:
    (hw03,) = by_id("hw03")
    requirements = {r.id: r for r in hw03.requirements}

    for layer, role in (("service", "services"), ("repository", "repositories")):
        public = requirements[f"hw03-{layer}-classes-public"]
        interfaces = requirements[f"hw03-{layer}-interfaces"]
        assert public.check == "classes_public"
        assert (public.severity, public.feedback) == (Severity.MINOR, Feedback.NOTES_ONLY)
        assert public.depends_on == interfaces.depends_on
        assert public.params["role"] == role
        for key in ("exclude", "exclude_bases"):
            assert public.params[key] == interfaces.params[key]
        assert public.origin is not None
        assert public.origin.source is OriginSource.DEVELOPER
        assert public.origin.quote == "developer decision 2026-11-19 (HW04 round review)"


def test_hw02_skips_and_hw03_applies_on_the_same_di_condition_and_roles() -> None:
    hw02, hw03 = by_id("hw02", "hw03")

    assert hw02.skip_when is not None and hw03.applies_when is not None
    assert hw02.applies_when is None and hw03.skip_when is None
    assert hw02.skip_when == hw03.applies_when
    assert dict(hw02.skip_when.params) == {"min_registrations": 0, "min_interface_constructors": 1}
    roles = [r.params["roles"] for a in (hw02, hw03) for r in a.requirements]
    assert len({json.dumps(_plain(role), sort_keys=True) for role in roles}) == 1


def test_hw04_is_approved_for_every_repo_and_builds_on_hw01_create() -> None:
    (hw04,) = by_id("hw04")
    path = REPO_ROOT / "assignments" / "hw04" / "requirements.yaml"
    raw = yaml.safe_load(path.read_text("utf-8"))
    requirements = {r.id: r for r in hw04.requirements}

    assert [item["status"] for item in raw["requirements"]] == ["approved"] * len(requirements)
    assert all(r.status is ItemStatus.APPROVED for r in hw04.requirements)
    assert hw04.applies_when is None and hw04.skip_when is None
    for requirement_id in (
        "hw04-register-weak",
        "hw04-register-strong",
        "hw04-update-weak",
        "hw04-update-strong",
    ):
        assert "hw01-create" in requirements[requirement_id].depends_on
    strength = requirements["hw04-strength-score"].http_probes
    assert strength and all(p.path == "/api/password" for p in strength)
    intake = (REPO_ROOT / "assignments" / "hw04" / "intake.yaml").read_text("utf-8")
    for route in ("/api/users/check", "/api/user/check"):
        assert all(route in p.path_alternatives for p in strength)
        assert f" {route}," in intake
    button = requirements["hw04-client-button"]
    assert (button.severity, button.feedback) == (Severity.MAJOR, Feedback.NOTES_ONLY)


CLIENT_FIXES = {"client-reference-fix", "client-condition-fix"}


def test_hw01s_client_fixes_end_after_hw03() -> None:
    source = YamlAssignmentSource(REPO_ROOT / "assignments", REPO_ROOT / "course")
    course, assignments = source.load_course(), catalog().list_assignments()
    rules = {rule.text: rule.id for a in assignments for rule in a.review_rules.rules}

    def in_effect(assignment_id: str, role: ReviewRole) -> set[str]:
        (assignment,) = by_id(assignment_id)
        policy = role_policy(course, assignment, assignments, role, ("wwwroot/index.js",))
        return {rules[text] for text in policy.rules if text in rules}

    for role in (ReviewRole.FIXER, ReviewRole.JUDGE):
        assert in_effect("hw01", role) >= CLIENT_FIXES
        assert in_effect("hw03", role) >= CLIENT_FIXES
        assert not CLIENT_FIXES & in_effect("hw04", role)
        assert "client-questions" in in_effect("hw04", role)


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    return value


PUBLIC_NOTE = "The assignment asks layer classes to be public: write public class UserService"


def test_hw03s_public_class_note_is_shown_only_for_a_classes_public_finding() -> None:
    source = YamlAssignmentSource(REPO_ROOT / "assignments", REPO_ROOT / "course")
    course, assignments = source.load_course(), catalog().list_assignments()
    (hw03,) = by_id("hw03")
    rule = next(rule for rule in hw03.review_rules.rules if rule.id == "public-class-note")

    def shown(role: ReviewRole, *found: str) -> bool:
        policy = role_policy(course, hw03, assignments, role, ("Services/UserService.cs",), found)
        return any(PUBLIC_NOTE in example.plan for example in policy.examples)

    assert rule.origin.quote == "developer decision 2026-11-19 (HW04 round review)"
    assert [note.words for note in rule.approved_notes] == [
        "The assignment asks layer classes to be public"
    ]
    for role in (ReviewRole.FIXER, ReviewRole.JUDGE):
        assert not shown(role)
        assert not shown(role, "hw03-service-interfaces")
        assert shown(role, "hw03-service-classes-public")
        assert shown(role, "hw03-repository-classes-public")
