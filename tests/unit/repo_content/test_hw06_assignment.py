"""The committed HW06 (config, a log message and a product search), approved through the
authoring flow on 2026-11-30: its decisions on made-up names, code and strings."""

import re
from pathlib import Path

import pytest
import yaml

from hw_checker.adapters.architecture_evidence import LocalArchitectureEvidenceReader
from hw_checker.checks.deterministic.builtin import builtin_checks
from hw_checker.checks.deterministic.checker import DeterministicRequirementChecker
from hw_checker.checks.registry import CheckRegistry
from hw_checker.config.settings import REPO_ROOT
from hw_checker.domain import (
    CheckInput,
    Feedback,
    ItemStatus,
    Requirement,
    Severity,
)
from tests.unit.repo_content.test_hw05_assignment import ALL, COURSE, HW05, _round

HW06 = next(a for a in ALL if a.id == "hw06")
CHECKER = DeterministicRequirementChecker(CheckRegistry(builtin_checks()))
IDS = (
    "hw06-no-score-number",
    "hw06-search-description",
    "hw06-search-price",
    "hw06-search-categories",
    "hw06-search-paging",
    "hw06-connection-string-not-in-code",
    "hw06-appsettings-exists",
    "hw06-iconfiguration",
    "hw06-ilogger-constructor",
    "hw06-log-call",
)
WEB = '<Project Sdk="Microsoft.NET.Sdk.Web" />\n'
LIB = '<Project Sdk="Microsoft.NET.Sdk" />\n'
LAYERED = {
    "Api/Api.csproj": WEB,
    "Services/Services.csproj": LIB,
    "Data/Data.csproj": LIB,
    "Helpers/Helpers.csproj": LIB,
}


def requirement(requirement_id: str) -> Requirement:
    return next(r for r in HW06.requirements if r.id == requirement_id)


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    return root


def _input(root: Path, item: Requirement) -> CheckInput:
    return CheckInput(
        repo_dir=root,
        assignment=HW06,
        requirement=item,
        architecture=LocalArchitectureEvidenceReader().scan(root),
    )


def passes(requirement_id: str, root: Path, files: dict[str, str]) -> bool:
    """Whether the real check of the requirement finds nothing wrong in the made-up repo."""
    write(root, files)
    outcome = CHECKER.check(_input(root, requirement(requirement_id)))
    assert isinstance(outcome, tuple), outcome
    return not outcome


def in_method(code: str) -> dict[str, str]:
    return {"Data/Code.cs": "class A\n{\n    void M()\n    {\n" + code + "\n    }\n}\n"}


def pattern_list(requirement_id: str) -> list[re.Pattern[str]]:
    value = requirement(requirement_id).params["patterns"]
    assert isinstance(value, tuple)
    return [re.compile(item) for item in value if isinstance(item, str)]


# ---------------------------------------------------------------- 1. approved and routed


def test_hw06_is_approved_latest_and_routed_to_the_repos_with_a_dbcontext() -> None:
    folder = REPO_ROOT / "assignments" / "hw06"
    raw = yaml.safe_load((folder / "requirements.yaml").read_text("utf-8"))
    rules = yaml.safe_load((folder / "review_rules.yaml").read_text("utf-8"))
    raw_items = [*rules["rules"], *rules["examples"]]

    assert (HW06.id, HW06.order) == ("hw06", 6)
    assert [item["status"] for item in raw["requirements"]] == ["approved"] * len(HW06.requirements)
    assert [item["status"] for item in raw_items] == ["approved"] * len(raw_items)
    assert all(r.status is ItemStatus.APPROVED for r in HW06.requirements)
    assert all(r.status is ItemStatus.APPROVED for r in HW06.review_rules.rules)
    assert HW06.ends_when is None
    assert HW06.skip_when is None and HW06.applies_when is not None
    assert HW06.applies_when.check == "code_patterns"
    assert HW06.applies_when.params["must"] == "present"
    assert [r.id for r in HW06.requirements] == list(IDS)


# ---------------------------------------------------------------- 2. the applies_when pattern


def _applies(tmp_path: Path, code: str) -> bool | None:
    write(tmp_path, {"Data/Code.cs": code})
    condition = HW06.condition_requirement
    assert condition is not None
    return CHECKER.condition(_input(tmp_path, condition)).holds


@pytest.mark.parametrize(
    "code",
    [
        "public class ShopContext : DbContext\n{\n}\n",
        "class A : Microsoft.EntityFrameworkCore.DbContext\n{\n}\n",
        "class A : IdentityDbContext<User>\n{\n}\n",
    ],
)
def test_a_class_deriving_from_a_dbcontext_makes_hw06_apply(tmp_path: Path, code: str) -> None:
    assert _applies(tmp_path, code) is True


@pytest.mark.parametrize(
    "code",
    [
        "class ShopRepository\n{\n}\n",
        "class ShopRepository\n{\n    private readonly ShopContext _context;\n}\n",
        "class A\n{\n    // class B : DbContext\n}\n",
        'class A\n{\n    string s = "class B : DbContext";\n}\n',
    ],
)
def test_no_dbcontext_base_in_code_means_hw06_does_not_apply(tmp_path: Path, code: str) -> None:
    assert _applies(tmp_path, code) is False


def test_the_applies_when_pattern_is_the_one_of_hw05() -> None:
    assert HW06.applies_when is not None and HW05.applies_when is not None
    assert HW06.applies_when.params["patterns"] == HW05.applies_when.params["patterns"]


# ---------------------------------------------------------------- 3. notes only


def test_every_hw06_requirement_is_notes_only_with_its_severity_and_dependencies() -> None:
    assert all(r.feedback is Feedback.NOTES_ONLY for r in HW06.requirements)
    severities = {r.id: r.severity for r in HW06.requirements}
    assert severities.pop("hw06-search-description") is Severity.CRITICAL
    assert set(severities.values()) == {Severity.MAJOR}
    depending = {r.id: r.depends_on for r in HW06.requirements if r.depends_on}
    assert depending == {
        "hw06-search-price": ("hw06-search-description",),
        "hw06-search-categories": ("hw06-search-description",),
        "hw06-search-paging": ("hw06-search-description",),
    }


# ---------------------------------------------------------------- 4. patterns, on made-up text


@pytest.mark.parametrize(
    "code",
    [
        "        if (result.Score >= 3) { }",
        "        if (result.Score < 3) { }",
        "        if (3 <= result.Score) { }",
        "        int score = result.Score;\n        if (score < 3) { }",
    ],
)
def test_a_number_compared_with_a_score_is_found(tmp_path: Path, code: str) -> None:
    assert not passes("hw06-no-score-number", tmp_path, in_method(code))


@pytest.mark.parametrize(
    "code",
    [
        "        var score = result.Score;\n        return score;",
        "        if (result.Score >= minScore) { }",
        "        if (Scores.Count < 3) { }",
        # Intentionally not covered: the check follows `.Score` and the variable it is copied
        # into, so a student's own property or variable named Score is not flagged.
        "        if (Score < 3) { }",
    ],
)
def test_other_comparisons_are_not_a_score_number(tmp_path: Path, code: str) -> None:
    assert passes("hw06-no-score-number", tmp_path, in_method(code))


@pytest.mark.parametrize(
    "text",
    ['"Server=.;Database=Shop;Trusted_Connection=True;"', '"Data Source=db;Initial Catalog=Shop"'],
)
def test_a_connection_string_in_a_code_string_is_found(tmp_path: Path, text: str) -> None:
    code = in_method(f"        var c = {text};")
    assert not passes("hw06-connection-string-not-in-code", tmp_path, code)


def test_a_comment_a_config_call_and_the_migrations_are_not_a_connection_string(
    tmp_path: Path,
) -> None:
    files = {
        "Data/Code.cs": "class A\n{\n    // Server=x\n"
        '    void M() { var c = config.GetConnectionString("Shop"); }\n}\n',
        "Data/Migrations/Init.cs": 'class B { string s = "Server=.;Database=Shop;"; }\n',
    }
    assert passes("hw06-connection-string-not-in-code", tmp_path, files)


@pytest.mark.parametrize(
    "name", ["appsettings.json", "appsettings.Development.json", "appsettings.Home.json"]
)
def test_a_connection_strings_section_in_an_appsettings_file_passes(
    tmp_path: Path, name: str
) -> None:
    files = {f"Api/{name}": '{ "ConnectionStrings": { "Shop": "x" } }'}
    assert passes("hw06-appsettings-exists", tmp_path, files)


def test_no_connection_strings_section_or_one_only_under_bin_or_obj_fails(tmp_path: Path) -> None:
    section = '{ "ConnectionStrings": { "Shop": "x" } }'
    files = {
        "Api/appsettings.json": '{ "Logging": {} }',
        "Api/appsettings.Development.json": "{}",
        "Api/bin/Debug/appsettings.json": section,
        "Api/obj/appsettings.json": section,
    }
    assert not passes("hw06-appsettings-exists", tmp_path, files)


@pytest.mark.parametrize(
    "code",
    [
        "public class UserService\n{\n"
        "    public UserService(IUserRepository repo, ILogger<UserService> logger) { }\n}\n",
        "public class UserService(ILogger<UserService> logger)\n{\n}\n",
    ],
)
def test_an_ilogger_parameter_is_found(tmp_path: Path, code: str) -> None:
    assert passes("hw06-ilogger-constructor", tmp_path, {"Services/UserService.cs": code})


def test_the_word_ilogger_in_a_comment_is_not_an_ilogger_parameter(tmp_path: Path) -> None:
    code = "class UserService\n{\n    // use ILogger<UserService> logger here\n}\n"
    assert not passes("hw06-ilogger-constructor", tmp_path, {"Services/UserService.cs": code})


LOG = "class S\n{\n    void M() { %s }\n}\n"


@pytest.mark.parametrize("folder", ["Services", "Api", "Data"])
def test_a_log_call_in_an_api_service_or_repository_file_passes(
    tmp_path: Path, folder: str
) -> None:
    files = {**LAYERED, f"{folder}/S.cs": LOG % '_logger.LogInformation("x");'}
    assert passes("hw06-log-call", tmp_path, files)


def test_a_log_call_outside_those_roles_or_a_console_call_alone_does_not_pass(
    tmp_path: Path,
) -> None:
    files = {
        **LAYERED,
        "Helpers/H.cs": LOG % '_logger.LogInformation("x");',
        "Services/S.cs": LOG % 'Console.WriteLine("x");',
    }
    assert not passes("hw06-log-call", tmp_path, files)


PAGING = (
    "class ProductRepository\n{\n"
    "    async Task<int> Search()\n    {\n"
    "        var page = query.Skip(10).Take(5);\n"
    "        return await query.CountAsync();\n"
    "    }\n}\n"
)


def test_skip_take_and_countasync_in_a_repository_pass(tmp_path: Path) -> None:
    assert passes("hw06-search-paging", tmp_path, {**LAYERED, "Data/P.cs": PAGING})


def test_skip_and_take_without_a_count_do_not_pass(tmp_path: Path) -> None:
    code = "class P\n{\n    void M() { var x = query.Skip(10).Take(5); }\n}\n"
    assert not passes("hw06-search-paging", tmp_path, {**LAYERED, "Data/P.cs": code})


def test_paging_outside_a_repository_project_does_not_count(tmp_path: Path) -> None:
    assert not passes("hw06-search-paging", tmp_path, {**LAYERED, "Services/P.cs": PAGING})


def test_the_paging_pattern_consumes_a_character_so_it_is_never_an_empty_match() -> None:
    (pattern,) = pattern_list("hw06-search-paging")

    found = pattern.search(PAGING)

    assert found is not None and found.group(0) != ""
    assert pattern.pattern.endswith(".")
    assert pattern.search("") is None


def test_the_search_filters_match_what_the_assignment_asks_for(tmp_path: Path) -> None:
    code = (
        "class ProductRepository\n{\n    void M()\n    {\n"
        "        var q = _context.Products\n"
        "            .Where(p => p.Description.Contains(text)\n"
        "                && p.Price >= min && p.Price <= max\n"
        "                && ids.Contains(p.CategoryId));\n"
        "    }\n}\n"
    )
    files = {**LAYERED, "Data/P.cs": code}
    for item in ("hw06-search-description", "hw06-search-price", "hw06-search-categories"):
        assert passes(item, tmp_path, files), item


# ---------------------------------------------------------------- 5. HW06 replaces and ends items


def test_the_config_note_replaces_the_course_connection_string_rule() -> None:
    (note,) = [r for r in HW06.review_rules.rules if r.id == "hw06-config-note"]
    in_hw05, _, _ = _round(HW05)
    in_hw06, _, _ = _round(HW06)

    assert note.replaces == "connection-string"
    assert "connection-string" in in_hw05 and "hw06-config-note" not in in_hw05
    assert "connection-string" not in in_hw06 and "hw06-config-note" in in_hw06


def test_hw05_connection_string_items_are_not_in_an_hw06_round() -> None:
    (rule,) = [r for r in HW05.review_rules.rules if r.id == "hw05-connection-string-in-context"]
    (ending,) = [n.text for n in HW05.lenient_note_ends]
    in_hw06, notes_hw06, _ = _round(HW06)
    in_hw05, notes_hw05, _ = _round(HW05)

    assert rule.until == "hw05"
    assert rule.id in in_hw05 and ending in notes_hw05
    assert rule.id not in in_hw06 and ending not in notes_hw06


# ---------------------------------------------------------------- 6. never mention, note only


def test_the_never_mention_rules_are_in_effect_in_an_hw06_round() -> None:
    in_hw06, _, _ = _round(HW06)
    never = {r.id for r in HW06.review_rules.rules if r.kind.value == "never_mention"}

    assert never == {
        "hw06-no-error-logging",
        "hw06-no-console-in-search",
        "hw06-ioptions-not-taught",
    }
    assert never <= in_hw06


def test_the_note_only_rules_point_at_hw06_requirements_and_carry_a_note() -> None:
    notes = [r for r in HW06.review_rules.rules if r.kind.value == "note_only"]
    ids = {r.id for r in HW06.requirements}

    assert {r.id for r in notes} == {"hw06-config-note", "hw06-log-note", "hw06-search-note"}
    for rule in notes:
        assert rule.when_found and set(rule.when_found) <= ids, rule.id
        assert rule.note_section is not None, rule.id
        assert rule.example is not None and rule.approved_notes, rule.id
        shown = rule.text + rule.example.replace
        assert all(n.words.lower() in shown.lower() for n in rule.approved_notes), rule.id


# ---------------------------------------------------------------- 7. earlier items regress


def test_the_items_that_ended_at_hw04_or_hw05_are_not_in_an_hw06_round() -> None:
    in_round, notes, requirements = _round(HW06)
    ended = ("hw04", "hw05")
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


def test_hw05_requirements_without_an_end_are_in_an_hw06_round() -> None:
    _, _, requirements = _round(HW06)

    assert "hw05-methods-async" in requirements
