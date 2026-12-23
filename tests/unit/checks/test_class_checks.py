"""`classes_in_role`, `namespace_matches_project` (HW05-G3), `constructor_takes_class` and
`no_concrete_construction` with `of_selected` (G4) on the four-project sample solution and its
variants, with made-up requirements: nothing of HW05 is in the checks."""

import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from hw_checker.adapters.architecture_evidence import LocalArchitectureEvidenceReader
from hw_checker.checks.deterministic.builtin import builtin_checks
from hw_checker.checks.deterministic.class_checks import project_namespace
from hw_checker.checks.registry import CheckRegistry, CheckResult
from hw_checker.domain import (
    ArchitectureEvidence,
    Assignment,
    CheckInput,
    EvidenceCoverage,
    EvidenceCoverageStatus,
    Finding,
    NotEvaluatedReason,
    Requirement,
    RequirementKind,
    Severity,
)
from tests.unit.layered_solution import variant, write_solution

HEBREW = re.compile(r"[֐-׿]")
ROLES: dict[str, Any] = {
    "api": {"sdk": "Microsoft.NET.Sdk.Web", "name": "api|web"},
    "entities": {"name": "entit|model|dto|domain"},
    "services": {"name": r"servic|business|\bbl\b|logic"},
    "repositories": {"name": r"repositor|\bdal\b|data|access"},
}
REGISTRY = CheckRegistry(builtin_checks())
LIBRARY = '<Project Sdk="Microsoft.NET.Sdk" />\n'
CONTEXT = (
    "using Microsoft.EntityFrameworkCore;\n"
    "namespace {namespace};\n"
    "public class ShopContext : DbContext\n"
    "{{\n"
    "    public DbSet<User> Users {{ get; set; }}\n"
    "}}\n"
)
ENTITIES_OF_CONTEXT: dict[str, Any] = {"entities_of_bases": ["^DbContext$"]}
THE_CONTEXT: dict[str, Any] = {"bases": ["^DbContext$"]}
THE_USER: dict[str, Any] = {"names": ["^User$"]}


def run(
    check: str,
    root: Path,
    evidence: ArchitectureEvidence | None = None,
    **params: Any,
) -> CheckResult:
    requirement = Requirement(
        id="hw-req",
        title="A placement requirement",
        severity=Severity.MAJOR,
        kind=RequirementKind.STRUCTURE,
        check=check,
        params={"roles": ROLES, **params},
    )
    registered = REGISTRY.get(check)
    model = registered.spec.params_model.model_validate(dict(requirement.params))
    check_input = CheckInput(
        repo_dir=root,
        assignment=Assignment(id="hw05", order=5, title="Placement", requirements=(requirement,)),
        requirement=requirement,
        architecture=evidence or LocalArchitectureEvidenceReader().scan(root),
    )
    return registered.function(check_input, model)


def in_role(root: Path, select: dict[str, Any], role: str = "entities") -> CheckResult:
    return run("classes_in_role", root, role=role, select=select)


def namespace(root: Path, select: dict[str, Any], **params: Any) -> CheckResult:
    return run("namespace_matches_project", root, select=select, **params)


def finding(outcome: CheckResult) -> Finding:
    assert isinstance(outcome, tuple), outcome
    [found] = outcome
    return found


def unavailable() -> ArchitectureEvidence:
    coverage = EvidenceCoverage(status=EvidenceCoverageStatus.UNAVAILABLE, files_examined=0)
    return ArchitectureEvidence(inventory_coverage=coverage, signal_coverage=coverage)


def solution(tmp_path: Path, changed: dict[str, str] | None = None, **kwargs: Any) -> Path:
    return write_solution(tmp_path, variant(changed, **kwargs))


# ---------------------------------------------------------------- classes_in_role


def test_classes_all_in_the_role_pass(tmp_path: Path) -> None:
    root = solution(tmp_path)

    assert in_role(root, THE_USER) == ()


def test_a_selected_class_in_a_project_of_another_role_is_a_finding(tmp_path: Path) -> None:
    root = solution(
        tmp_path,
        {"Api/Models/User.cs": "namespace Api.Models;\npublic class User { }\n"},
        removed=("Entities/User.cs",),
    )

    found = finding(in_role(root, THE_USER))

    assert "`User` is in the project `Api` (api layer) (Api/Models/User.cs, line 2)" in (
        found.message_en
    )
    assert "belong in the entities layer's project" in found.message_en
    assert "Total: 1." in found.message_en
    assert HEBREW.search(found.message_he or "")
    assert found.evidence is not None
    assert (found.evidence.file_path, found.evidence.line_start) == ("Api/Models/User.cs", 2)
    assert found.evidence.quote == "public class User { }"


def test_a_context_in_the_repositories_project_passes_and_in_the_api_fails(
    tmp_path: Path,
) -> None:
    in_repositories = solution(
        tmp_path / "ok", {"Repositories/ShopContext.cs": CONTEXT.format(namespace="Repositories")}
    )
    in_api = solution(tmp_path / "bad", {"Api/ShopContext.cs": CONTEXT.format(namespace="Api")})

    assert in_role(in_repositories, THE_CONTEXT, "repositories") == ()
    found = finding(in_role(in_api, THE_CONTEXT, "repositories"))
    assert "`ShopContext` is in the project `Api` (api layer)" in found.message_en


def test_entities_in_entities_pass_and_in_a_models_folder_of_the_api_fail(
    tmp_path: Path,
) -> None:
    context = CONTEXT.format(namespace="Repositories")
    inside = solution(tmp_path / "ok", {"Repositories/ShopContext.cs": context})
    outside = solution(
        tmp_path / "bad",
        {
            "Repositories/ShopContext.cs": context,
            "Api/Models/User.cs": "namespace Api.Models;\npublic class User { }\n",
        },
        removed=("Entities/User.cs",),
    )

    assert in_role(inside, ENTITIES_OF_CONTEXT) == ()
    assert (
        "`User` is in the project `Api`"
        in finding(in_role(outside, ENTITIES_OF_CONTEXT)).message_en
    )


def test_a_class_in_an_unassigned_project_is_a_finding(tmp_path: Path) -> None:
    root = solution(
        tmp_path,
        {
            "Helpers/Helpers.csproj": LIBRARY,
            "Helpers/User.cs": "namespace Helpers;\npublic class User { }\n",
        },
        removed=("Entities/User.cs",),
    )

    found = finding(in_role(root, THE_USER))

    assert "`User` is in the project `Helpers`, which is in no layer" in found.message_en


def test_a_class_in_no_project_is_a_finding(tmp_path: Path) -> None:
    root = solution(
        tmp_path, {"Loose.cs": "public class User { }\n"}, removed=("Entities/User.cs",)
    )

    found = finding(in_role(root, THE_USER))

    assert "`User` is in no project (Loose.cs, line 1)" in found.message_en


def test_the_finding_lists_five_examples_and_the_total(tmp_path: Path) -> None:
    classes = "".join(f"public class Item{i} {{ }}\n" for i in range(7))
    root = solution(tmp_path, {"Api/Items.cs": f"namespace Api;\n{classes}"})

    found = finding(in_role(root, {"names": ["^Item"]}))

    assert found.message_en.count(" is in the project ") == 5
    assert "Total: 7." in found.message_en
    assert "Item4" in found.message_en
    assert "Item5" not in found.message_en


def test_no_class_selected_is_not_evaluated(tmp_path: Path) -> None:
    root = solution(tmp_path)

    assert in_role(root, {"names": ["^Missing$"]}) is NotEvaluatedReason.DEPENDENCY_FAILED


def test_a_role_with_no_project_is_not_evaluated(tmp_path: Path) -> None:
    root = solution(
        tmp_path,
        removed=(
            "Entities/Entities.csproj",
            "Entities/User.cs",
            "Entities/IClock.cs",
            "Entities/SystemClock.cs",
        ),
    )

    assert in_role(root, THE_USER) is NotEvaluatedReason.DEPENDENCY_FAILED


def test_a_name_declared_twice_is_left_out_and_said(tmp_path: Path) -> None:
    root = solution(
        tmp_path,
        {
            "Api/User.cs": "namespace Api;\npublic class User { }\n",
            "Api/Audit.cs": "namespace Api;\npublic class Audit { }\n",
        },
    )

    found = finding(in_role(root, {"names": ["^User$", "^Audit$"]}))

    assert "`Audit` is in the project `Api`" in found.message_en
    assert "`User` is in" not in found.message_en
    assert "the name is declared more than once: `User`" in found.message_en


def test_evidence_unavailable_is_not_evaluated(tmp_path: Path) -> None:
    root = solution(tmp_path)

    outcome = in_role(root, THE_USER)
    assert outcome == ()
    result = run("classes_in_role", root, unavailable(), role="entities", select=THE_USER)
    assert result is NotEvaluatedReason.EVIDENCE_UNAVAILABLE


# ---------------------------------------------------------------- namespace_matches_project


def entity(path: str, declared: str) -> dict[str, str]:
    body = f"namespace {declared};\n" if declared else ""
    return {path: f"{body}public class User {{ }}\n"}


def test_a_class_in_the_project_folder_with_the_projects_namespace_passes(
    tmp_path: Path,
) -> None:
    root = solution(tmp_path, entity("Entities/User.cs", "Entities"))

    assert namespace(root, THE_USER) == ()


def test_a_subfolder_is_fine_when_the_namespace_is_the_projects(tmp_path: Path) -> None:
    root = solution(
        tmp_path, entity("Entities/Models/User.cs", "Entities"), removed=("Entities/User.cs",)
    )

    assert namespace(root, THE_USER) == ()


def test_a_subfolder_segment_in_the_namespace_is_a_finding(tmp_path: Path) -> None:
    root = solution(
        tmp_path,
        entity("Entities/Models/User.cs", "Entities.Models"),
        removed=("Entities/User.cs",),
    )

    found = finding(namespace(root, THE_USER))

    assert (
        "`User` is in namespace `Entities.Models`, but the project `Entities` expects "
        "`Entities` (Entities/Models/User.cs, line 2)"
    ) in found.message_en
    assert HEBREW.search(found.message_he or "")
    assert found.evidence is not None
    assert found.evidence.line_start == 2


def test_an_extra_segment_before_is_a_finding(tmp_path: Path) -> None:
    root = solution(tmp_path, entity("Entities/User.cs", "MyApi.Entities"))

    found = finding(namespace(root, THE_USER))

    assert "in namespace `MyApi.Entities`, but the project `Entities` expects `Entities`" in (
        found.message_en
    )


def test_a_class_in_the_global_namespace_is_a_finding(tmp_path: Path) -> None:
    root = solution(tmp_path, entity("Entities/User.cs", ""))

    found = finding(namespace(root, THE_USER))

    assert "`User` has no namespace, but the project `Entities` expects `Entities`" in (
        found.message_en
    )
    assert found.evidence is not None
    assert found.evidence.quote == "public class User { }"


def test_block_namespaces_are_read(tmp_path: Path) -> None:
    ok = solution(
        tmp_path / "ok",
        {"Entities/User.cs": "namespace Entities\n{\n    public class User { }\n}\n"},
    )
    nested = solution(
        tmp_path / "nested",
        {
            "Entities/User.cs": "namespace Entities\n{\n    namespace Models\n    {\n"
            "        public class User { }\n    }\n}\n"
        },
    )

    assert namespace(ok, THE_USER) == ()
    assert "in namespace `Entities.Models`" in finding(namespace(nested, THE_USER)).message_en


def test_a_root_namespace_is_the_projects_namespace(tmp_path: Path) -> None:
    project = (
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<RootNamespace>Shop.Core</RootNamespace></PropertyGroup></Project>\n"
    )
    ok = solution(
        tmp_path / "ok",
        {"Entities/Entities.csproj": project, **entity("Entities/User.cs", "Shop.Core")},
    )
    bad = solution(
        tmp_path / "bad",
        {"Entities/Entities.csproj": project, **entity("Entities/User.cs", "Entities")},
    )

    assert namespace(ok, THE_USER) == ()
    assert "expects `Shop.Core`" in finding(namespace(bad, THE_USER)).message_en


def test_a_project_name_with_a_dot_is_the_namespace(tmp_path: Path) -> None:
    files = {
        "Shop.Entities/Shop.Entities.csproj": LIBRARY,
        **entity("Shop.Entities/User.cs", "Shop.Entities"),
    }
    ok = write_solution(tmp_path / "ok", {"Api/Api.csproj": LIBRARY, **files})
    bad = write_solution(
        tmp_path / "bad",
        {"Api/Api.csproj": LIBRARY, **files, **entity("Shop.Entities/User.cs", "Entities")},
    )

    assert namespace(ok, THE_USER) == ()
    assert "expects `Shop.Entities`" in finding(namespace(bad, THE_USER)).message_en


@pytest.mark.parametrize(
    ("project_file", "expected"),
    [
        ("My Entities/My Entities.csproj", "My_Entities"),
        ("My-Entities/My-Entities.csproj", "My_Entities"),
        ("2Entities/2Entities.csproj", "_2Entities"),
        ("Shop.Core-Data/Shop.Core-Data.csproj", "Shop.Core_Data"),
    ],
)
def test_the_default_namespace_replaces_characters_a_namespace_cannot_hold(
    project_file: str, expected: str
) -> None:
    assert project_namespace(project_file, None) == expected


def test_a_project_with_a_space_or_a_dash_uses_the_replaced_name(tmp_path: Path) -> None:
    root = write_solution(
        tmp_path,
        {
            "Api/Api.csproj": LIBRARY,
            "My-Entities/My-Entities.csproj": LIBRARY,
            **entity("My-Entities/User.cs", "My_Entities"),
        },
    )

    assert namespace(root, THE_USER, roles={**ROLES, "entities": {"name": "entities"}}) == ()


def test_role_limits_the_check_to_that_roles_projects(tmp_path: Path) -> None:
    root = solution(
        tmp_path,
        {
            **entity("Entities/User.cs", "Wrong"),
            "Services/Account.cs": "namespace Other;\npublic class Account { }\n",
        },
    )
    everything = {"names": ["^User$", "^Account$"]}

    assert "Total: 2." in finding(namespace(root, everything)).message_en
    limited = finding(namespace(root, everything, role="entities"))
    assert "Total: 1." in limited.message_en
    assert "`Account`" not in limited.message_en


def test_a_class_in_an_unassigned_project_is_judged_by_that_projects_namespace(
    tmp_path: Path,
) -> None:
    root = solution(
        tmp_path,
        {
            "Helpers/Helpers.csproj": LIBRARY,
            "Helpers/Tool.cs": "namespace Wrong;\npublic class Tool { }\n",
        },
    )

    found = finding(namespace(root, {"names": ["^Tool$"]}))

    assert "the project `Helpers` expects `Helpers`" in found.message_en


def test_no_class_selected_or_none_in_scope_is_not_evaluated(tmp_path: Path) -> None:
    root = solution(tmp_path, {"Loose.cs": "public class Loose { }\n"})

    assert namespace(root, {"names": ["^Missing$"]}) is NotEvaluatedReason.DEPENDENCY_FAILED
    assert namespace(root, {"names": ["^Loose$"]}) is NotEvaluatedReason.DEPENDENCY_FAILED
    assert namespace(root, THE_USER, role="services") is NotEvaluatedReason.DEPENDENCY_FAILED


def test_a_role_with_no_project_is_not_evaluated_for_namespaces(tmp_path: Path) -> None:
    root = solution(tmp_path)

    outcome = namespace(root, THE_USER, roles={"x": {"name": "nothing"}}, role="x")

    assert outcome is NotEvaluatedReason.DEPENDENCY_FAILED


def test_a_file_whose_namespace_cannot_be_read_is_not_judged(tmp_path: Path) -> None:
    root = solution(
        tmp_path, {"Entities/User.cs": "namespace A;\nnamespace B;\npublic class User { }\n"}
    )

    assert namespace(root, THE_USER) is NotEvaluatedReason.DEPENDENCY_FAILED


def test_a_name_declared_twice_is_left_out_of_the_namespace_check(tmp_path: Path) -> None:
    root = solution(
        tmp_path,
        {
            **entity("Entities/Models/User.cs", "Entities.Models"),
            **entity("Services/User.cs", "Services"),
            "Entities/Tag.cs": "namespace Wrong;\npublic class Tag { }\n",
        },
    )

    found = finding(namespace(root, {"names": ["^User$", "^Tag$"]}))

    assert "`Tag` is in namespace `Wrong`" in found.message_en
    assert "the name is declared more than once: `User`" in found.message_en


def test_namespace_evidence_unavailable_is_not_evaluated(tmp_path: Path) -> None:
    root = solution(tmp_path)

    result = run("namespace_matches_project", root, unavailable(), select=THE_USER)

    assert result is NotEvaluatedReason.EVIDENCE_UNAVAILABLE


# ---------------------------------------------------------------- constructor_takes_class


def repository(constructor: str) -> dict[str, str]:
    """`UserRepository` with the given constructor text, next to a `ShopContext`."""
    return {
        "Repositories/ShopContext.cs": CONTEXT.format(namespace="Repositories"),
        "Repositories/UserRepository.cs": (
            "namespace Repositories;\n"
            "public class UserRepository : IUserRepository\n"
            "{\n"
            f"    {constructor}\n"
            "}\n"
        ),
    }


def two_audits(files: dict[str, str]) -> dict[str, str]:
    return {
        **files,
        "Entities/Audit.cs": "namespace Entities;\npublic class Audit { }\n",
        "Services/Audit.cs": "namespace Services;\npublic class Audit { }\n",
    }


def takes(root: Path, consumer: str = "repositories", **params: Any) -> CheckResult:
    select = params.pop("select", THE_CONTEXT)
    return run("constructor_takes_class", root, consumer=consumer, select=select, **params)


@pytest.mark.parametrize(
    "constructor",
    [
        "public UserRepository(ShopContext context) { }",
        "public UserRepository(ShopContext? context) { }",
        "public UserRepository(IClock clock, ShopContext context, int size) { }",
        "public UserRepository(Repositories.ShopContext context) { }",
    ],
)
def test_a_repository_taking_the_context_passes(tmp_path: Path, constructor: str) -> None:
    root = solution(tmp_path, repository(constructor))

    assert takes(root) == ()


def test_a_primary_constructor_taking_the_context_passes(tmp_path: Path) -> None:
    files = repository("")
    files["Repositories/UserRepository.cs"] = (
        "namespace Repositories;\n"
        "public class UserRepository(ShopContext context) : IUserRepository { }\n"
    )

    assert takes(solution(tmp_path, files)) == ()


def test_no_repository_taking_the_context_is_a_finding_without_a_location(
    tmp_path: Path,
) -> None:
    root = solution(tmp_path, repository("public UserRepository(IClock clock) { }"))

    found = finding(takes(root))

    assert "No class in the repositories layer's projects takes any of these classes" in (
        found.message_en
    )
    assert "`ShopContext`" in found.message_en
    assert "Total: 1." in found.message_en
    assert HEBREW.search(found.message_he or "")
    assert found.evidence is None


def test_a_class_of_another_role_taking_the_context_does_not_count(tmp_path: Path) -> None:
    files = repository("public UserRepository(IClock clock) { }")
    files["Api/Controllers/DataController.cs"] = (
        "namespace Api.Controllers;\n"
        "public class DataController\n{\n    public DataController(ShopContext context) { }\n}\n"
    )

    found = finding(takes(solution(tmp_path / "repo", files)))

    assert "takes any of these classes" in found.message_en
    assert takes(solution(tmp_path / "api", files), consumer="api") == ()


def test_a_generic_wrapper_of_the_context_does_not_count(tmp_path: Path) -> None:
    root = solution(tmp_path, repository("public UserRepository(IOptions<ShopContext> o) { }"))

    assert isinstance(takes(root), tuple)


def test_the_finding_lists_five_selected_classes_and_the_total(tmp_path: Path) -> None:
    classes = "".join(f"public class Item{i} {{ }}\n" for i in range(7))
    root = solution(tmp_path, {"Entities/Items.cs": f"namespace Entities;\n{classes}"})

    found = finding(takes(root, select={"names": ["^Item"]}))

    assert found.message_en.count("`Item") == 5
    assert "Total: 7." in found.message_en


def test_no_selected_class_or_no_consumer_project_is_not_evaluated(tmp_path: Path) -> None:
    root = solution(tmp_path, repository("public UserRepository(ShopContext c) { }"))

    assert takes(root, select={"names": ["^Missing$"]}) is NotEvaluatedReason.DEPENDENCY_FAILED
    ghost = takes(root, roles={**ROLES, "ghost": {"name": "ghost"}}, consumer="ghost")
    assert ghost is NotEvaluatedReason.DEPENDENCY_FAILED


def test_a_selected_name_declared_twice_is_left_out_and_said(tmp_path: Path) -> None:
    files = two_audits(repository("public UserRepository(IClock clock) { }"))

    found = finding(takes(solution(tmp_path, files), select={"names": ["^Audit$", "^ShopC"]}))

    assert "`ShopContext`" in found.message_en
    assert "the name is declared more than once: `Audit`" in found.message_en
    assert "Total: 1." in found.message_en


def test_taking_a_class_declared_twice_is_not_a_pass(tmp_path: Path) -> None:
    files = two_audits(repository("public UserRepository(Audit audit) { }"))

    outcome = takes(solution(tmp_path, files), select={"names": ["^Audit$"]})

    assert outcome is NotEvaluatedReason.DEPENDENCY_FAILED


def test_constructor_evidence_unavailable_is_not_evaluated(tmp_path: Path) -> None:
    root = solution(tmp_path, repository("public UserRepository(ShopContext c) { }"))

    result = run(
        "constructor_takes_class", root, unavailable(), consumer="repositories", select=THE_CONTEXT
    )

    assert result is NotEvaluatedReason.EVIDENCE_UNAVAILABLE


# ------------------------------------------------------- no_concrete_construction of_selected


def creating(body: str, path: str = "Repositories/UserRepository.cs") -> dict[str, str]:
    """A `ShopContext` in the repositories project and a class with a method running `body`."""
    namespace = path.split("/")[0]
    return {
        "Repositories/ShopContext.cs": CONTEXT.format(namespace="Repositories"),
        path: (
            f"namespace {namespace};\n"
            "public class UserRepository\n"
            "{\n"
            f"    public void Save() {{ {body} }}\n"
            "}\n"
        ),
    }


def construction(root: Path, **params: Any) -> CheckResult:
    params.setdefault("in", ["repositories"])
    return run("no_concrete_construction", root, **params)


def test_new_context_in_a_repository_method_is_a_finding(tmp_path: Path) -> None:
    root = solution(tmp_path, creating("using var context = new ShopContext();"))

    found = finding(construction(root, of_selected=THE_CONTEXT))

    assert "`UserRepository` creates `ShopContext` (Repositories/UserRepository.cs, line 4)" in (
        found.message_en
    )
    assert "must be received through the constructor" in found.message_en
    assert "Total: 1." in found.message_en
    assert HEBREW.search(found.message_he or "")


def test_a_context_in_a_project_of_no_role_is_still_a_created_class(tmp_path: Path) -> None:
    files = creating("var context = new ShopContext();")
    files["Data/Data.csproj"] = LIBRARY
    files["Data/ShopContext.cs"] = CONTEXT.format(namespace="Data")
    del files["Repositories/ShopContext.cs"]

    found = finding(construction(solution(tmp_path / "unassigned", files), of_selected=THE_CONTEXT))
    loose = creating("var context = new ShopContext();")
    loose["Repositories/ShopContext.cs"] = CONTEXT.format(namespace="Repositories").replace(
        "ShopContext", "Elsewhere"
    )
    loose["Loose/ShopContext.cs"] = CONTEXT.format(namespace="Loose")

    assert "`UserRepository` creates `ShopContext`" in found.message_en
    outcome = construction(solution(tmp_path / "loose", loose), of_selected=THE_CONTEXT)
    assert "`UserRepository` creates `ShopContext`" in finding(outcome).message_en


def test_new_entity_is_not_a_finding_when_only_the_context_is_selected(tmp_path: Path) -> None:
    root = solution(tmp_path, creating('var user = new User { Name = "" };'))

    assert construction(root, of_selected=THE_CONTEXT) == ()


def test_a_creation_outside_the_in_roles_is_not_a_finding(tmp_path: Path) -> None:
    root = solution(
        tmp_path,
        creating("using var context = new ShopContext();", "Services/UserService.cs"),
    )

    assert construction(root, of_selected=THE_CONTEXT) == ()
    assert (
        "creates `ShopContext`"
        in finding(construction(root, of_selected=THE_CONTEXT, **{"in": ["services"]})).message_en
    )


def test_of_and_of_selected_together_are_a_union(tmp_path: Path) -> None:
    root = solution(
        tmp_path,
        creating("var context = new ShopContext(); var user = new User(); var s = new Other();"),
    )

    by_role = finding(construction(root, of=["entities"]))
    both = finding(construction(root, of=["entities"], of_selected=THE_CONTEXT))

    assert "Total: 1." in by_role.message_en
    assert "Total: 2." in both.message_en
    assert "`ShopContext`" in both.message_en
    assert "`User`" in both.message_en


def test_the_exclusions_do_not_apply_to_of_selected(tmp_path: Path) -> None:
    root = solution(tmp_path, creating("var context = new ShopContext();"))

    outcome = construction(
        root, of_selected=THE_CONTEXT, exclude=["Context$"], exclude_bases=["^DbContext$"]
    )

    assert "creates `ShopContext`" in finding(outcome).message_en


def test_existing_message_is_unchanged_without_of_selected(tmp_path: Path) -> None:
    root = solution(tmp_path, creating("var user = new User();"))

    found = finding(construction(root, of=["entities"]))

    assert found.message_en.startswith(
        "Classes create a entities class with new instead of receiving its interface"
    )


def test_no_creatable_class_is_not_evaluated(tmp_path: Path) -> None:
    root = solution(tmp_path, creating("var x = 1;"))

    outcome = construction(root, of_selected={"names": ["^Missing$"]})

    assert outcome is NotEvaluatedReason.DEPENDENCY_FAILED


def test_a_created_name_declared_twice_is_left_out_and_said(tmp_path: Path) -> None:
    files = two_audits(creating("var a = new Audit(); var c = new ShopContext();"))

    found = finding(
        construction(solution(tmp_path, files), of_selected={"names": ["^Audit$", "^ShopC"]})
    )

    assert "creates `ShopContext`" in found.message_en
    assert "creates `Audit`" not in found.message_en
    assert "the name is declared more than once: `Audit`" in found.message_en


def test_the_creation_examples_are_capped_with_the_total(tmp_path: Path) -> None:
    body = " ".join(f"var c{i} = new ShopContext();" for i in range(7))
    root = solution(tmp_path, creating(body))

    found = finding(construction(root, of_selected=THE_CONTEXT))

    assert found.message_en.count(" creates ") == 5
    assert "Total: 7." in found.message_en


def test_creation_evidence_unavailable_is_not_evaluated(tmp_path: Path) -> None:
    root = solution(tmp_path, creating("var c = new ShopContext();"))

    outcome = run(
        "no_concrete_construction", root, unavailable(), of_selected=THE_CONTEXT, **{"in": ["api"]}
    )

    assert outcome is NotEvaluatedReason.EVIDENCE_UNAVAILABLE


@pytest.mark.parametrize(
    "params",
    [
        {"in": ["services"]},
        {"in": ["services"], "of": []},
        {"in": ["services"], "of_selected": {}},
        {"in": ["services"], "of_selected": THE_CONTEXT, "of": ["missing"]},
        {"of_selected": THE_CONTEXT},
    ],
)
def test_no_concrete_construction_params_are_validated(params: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        REGISTRY.get("no_concrete_construction").spec.params_model.model_validate(
            {"roles": ROLES, **params}
        )


def test_of_alone_and_of_selected_alone_are_valid() -> None:
    model = REGISTRY.get("no_concrete_construction").spec.params_model
    model.model_validate({"roles": ROLES, "in": ["services"], "of": ["repositories"]})
    model.model_validate({"roles": ROLES, "in": ["services"], "of_selected": THE_CONTEXT})


# ---------------------------------------------------------------- params and catalog


@pytest.mark.parametrize(
    ("check", "params"),
    [
        ("classes_in_role", {"role": "entities"}),
        ("classes_in_role", {"role": "entities", "select": {}}),
        ("classes_in_role", {"role": "services", "select": THE_USER, "roles": {}}),
        ("classes_in_role", {"role": "missing", "select": THE_USER}),
        ("classes_in_role", {"role": "Entities", "select": THE_USER}),
        ("classes_in_role", {"role": "entities", "select": {"names": ["("]}}),
        ("classes_in_role", {"role": "entities", "select": THE_USER, "extra": 1}),
        ("constructor_takes_class", {"consumer": "repositories"}),
        ("constructor_takes_class", {"consumer": "repositories", "select": {}}),
        ("constructor_takes_class", {"consumer": "missing", "select": THE_CONTEXT}),
        ("constructor_takes_class", {"consumer": "Repositories", "select": THE_CONTEXT}),
        ("constructor_takes_class", {"select": THE_CONTEXT}),
        ("constructor_takes_class", {"consumer": "api", "select": THE_CONTEXT, "extra": 1}),
        ("namespace_matches_project", {}),
        ("namespace_matches_project", {"select": {}}),
        ("namespace_matches_project", {"select": THE_USER, "role": "missing"}),
        ("namespace_matches_project", {"select": {"bases": ["["]}}),
    ],
)
def test_bad_params_are_refused(check: str, params: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        REGISTRY.get(check).spec.params_model.model_validate({"roles": ROLES, **params})


def test_both_checks_are_registered_with_their_params_schema() -> None:
    for name in ("classes_in_role", "namespace_matches_project", "constructor_takes_class"):
        spec = REGISTRY.get(name).spec
        schema = spec.params_model.model_json_schema()
        assert spec.reads_architecture
        assert "select" in schema["properties"]
        assert "ClassSelector" in schema["$defs"]
        assert {"names", "bases", "entities_of_bases"} <= set(
            schema["$defs"]["ClassSelector"]["properties"]
        )
