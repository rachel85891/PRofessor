"""The committed HW05 (Entity Framework and a database), approved through the authoring flow
on 2026-11-29: its decisions on made-up names, code and strings."""

import re
from pathlib import Path

import pytest
import yaml

from hw_checker.adapters.architecture_evidence import LocalArchitectureEvidenceReader
from hw_checker.adapters.assignments_yaml import YamlAssignmentSource
from hw_checker.checks.deterministic.builtin import builtin_checks
from hw_checker.checks.deterministic.checker import DeterministicRequirementChecker
from hw_checker.checks.deterministic.pattern_checks import _compiled
from hw_checker.checks.registry import CheckRegistry
from hw_checker.config.settings import REPO_ROOT
from hw_checker.domain import (
    Assignment,
    CheckInput,
    Feedback,
    ItemStatus,
    Requirement,
    ReviewRole,
    assignments_in_effect,
)
from hw_checker.domain.course import in_effect
from hw_checker.services.review_policy import role_policy

SOURCE = YamlAssignmentSource(REPO_ROOT / "assignments", REPO_ROOT / "course")
COURSE = SOURCE.load_course()
ALL = SOURCE.load_all()
HW05 = next(a for a in ALL if a.id == "hw05")
HW04 = next(a for a in ALL if a.id == "hw04")
LATER = Assignment(id="hw99", order=99, title="A later assignment", requirements=())
ROLES = (ReviewRole.FIXER, ReviewRole.JUDGE, ReviewRole.WRITER)


def requirement(requirement_id: str) -> Requirement:
    return next(r for r in HW05.requirements if r.id == requirement_id)


def strings(requirement_id: str, param: str) -> list[str]:
    """A list-of-strings param of a requirement."""
    value = requirement(requirement_id).params[param]
    assert isinstance(value, tuple) and all(isinstance(item, str) for item in value)
    return [item for item in value if isinstance(item, str)]


def patterns(requirement_id: str) -> list[str]:
    return strings(requirement_id, "patterns")


def _round(checked: Assignment) -> tuple[set[str], list[str], set[str]]:
    """The rule ids in effect, the lenient notes and the requirement ids of a round."""
    assignments = (*ALL, LATER)
    selected = assignments_in_effect(assignments, checked)
    passed = {a.id: a.order < checked.order for a in assignments}
    rules = in_effect([COURSE.rules.rules, *(a.review_rules.rules for a in selected)], passed)
    return (
        {rule.id for rule in rules},
        [note for a in selected for note in a.lenient_notes],
        {r.id for a in selected for r in a.requirements},
    )


# ---------------------------------------------------------------- 1. approved and routed


def test_hw05_is_approved_and_routed_to_the_repos_with_a_dbcontext() -> None:
    folder = REPO_ROOT / "assignments" / "hw05"
    raw = yaml.safe_load((folder / "requirements.yaml").read_text("utf-8"))
    rules = yaml.safe_load((folder / "review_rules.yaml").read_text("utf-8"))
    raw_items = [*rules["rules"], *rules["examples"]]

    assert (HW05.id, HW05.order) == ("hw05", 5)
    assert [item["status"] for item in raw["requirements"]] == ["approved"] * len(HW05.requirements)
    assert [item["status"] for item in raw_items] == ["approved"] * len(raw_items)
    assert all(r.status is ItemStatus.APPROVED for r in HW05.requirements)
    assert all(r.status is ItemStatus.APPROVED for r in HW05.review_rules.rules)
    assert HW05.ends_when is None
    assert HW05.skip_when is None and HW05.applies_when is not None
    assert HW05.applies_when.check == "code_patterns"
    assert HW05.applies_when.params["must"] == "present"


# ---------------------------------------------------------------- 2. the applies_when pattern


def _applies(tmp_path: Path, code: str) -> bool | None:
    (tmp_path / "Data").mkdir()
    (tmp_path / "Data" / "Code.cs").write_text(code, encoding="utf-8")
    condition = HW05.condition_requirement
    assert condition is not None
    checker = DeterministicRequirementChecker(CheckRegistry(builtin_checks()))
    outcome = checker.condition(
        CheckInput(
            repo_dir=tmp_path,
            assignment=HW05,
            requirement=condition,
            architecture=LocalArchitectureEvidenceReader().scan(tmp_path),
        )
    )
    return outcome.holds


@pytest.mark.parametrize(
    "code",
    [
        "public class ShopContext : DbContext\n{\n}\n",
        "class A : Microsoft.EntityFrameworkCore.DbContext\n{\n}\n",
        "class A : IdentityDbContext<User>\n{\n}\n",
        "class A : System.Data.Entity.DbContext\n{\n}\n",
        "class A : Company.Shop.Data.Infrastructure.Persistence.ShopDbContext\n{\n}\n",
    ],
)
def test_a_class_deriving_from_a_dbcontext_makes_hw05_apply(tmp_path: Path, code: str) -> None:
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
def test_no_dbcontext_base_in_code_means_hw05_does_not_apply(tmp_path: Path, code: str) -> None:
    assert _applies(tmp_path, code) is False


# ---------------------------------------------------------------- 3. notes only


def test_every_hw05_requirement_is_notes_only_and_two_depend_on_the_registration() -> None:
    assert all(r.feedback is Feedback.NOTES_ONLY for r in HW05.requirements)
    assert requirement("hw05-repository-takes-dbcontext").depends_on == ("hw05-add-dbcontext",)
    assert requirement("hw05-no-new-dbcontext").depends_on == ("hw05-add-dbcontext",)


# ---------------------------------------------------------------- 4. three patterns


def _blocking() -> list[re.Pattern[str]]:
    return _compiled(tuple(patterns("hw05-no-blocking-calls")), ("Users",))


def _matches(compiled: list[re.Pattern[str]], text: str) -> bool:
    return any(pattern.search(text) for pattern in compiled)


@pytest.mark.parametrize(
    "code",
    [
        "Users.Find(1)",
        "Users.ToList()",
        "Users.Where(u => u.Age > 3).ToList()",
        "Users.Include(u => u.Orders).FirstOrDefault()",
        "Users\n    .Where(x => x.Id == 1)\n    .Any()",
        "context.SaveChanges();",
        "var x = task.Result;",
        "task.Wait();",
        "task.GetAwaiter().GetResult();",
    ],
)
def test_the_blocking_patterns_match_a_synchronous_call(code: str) -> None:
    assert _matches(_blocking(), code)


@pytest.mark.parametrize(
    "code",
    [
        "await Users.ToListAsync()",
        "await Users.Where(u => u.Age > 3).ToListAsync()",
        "Users.Add(user);",
        "var x = Users.Where(u => u.Age > 3);",
        "list.ToList()",
        "Users.Add(a); other.ToList();",
        "await context.SaveChangesAsync();",
    ],
)
def test_the_blocking_patterns_leave_async_and_non_dbset_code(code: str) -> None:
    assert not _matches(_blocking(), code)


def _old_file() -> list[re.Pattern[str]]:
    assert requirement("hw05-no-old-file-name").params["where"] == "strings"
    return _compiled(tuple(patterns("hw05-no-old-file-name")), ())


@pytest.mark.parametrize(
    "text", ["users.txt", "C:\\\\data\\\\users.txt", "Data/users.json", "people.csv"]
)
def test_the_old_file_name_patterns_match_a_data_file(text: str) -> None:
    assert _matches(_old_file(), text)


@pytest.mark.parametrize(
    "text", ["/openapi/v1.json", "/swagger/v1/swagger.json", "application/json", "Name"]
)
def test_the_old_file_name_patterns_leave_other_strings(text: str) -> None:
    assert not _matches(_old_file(), text)


def test_methods_async_leaves_out_what_the_assignment_allows() -> None:
    exclude = [re.compile(p) for p in strings("hw05-methods-async", "exclude")]
    exclude_methods = [re.compile(p) for p in strings("hw05-methods-async", "exclude_methods")]

    def class_excluded(name: str) -> bool:
        return any(pattern.search(name) for pattern in exclude)

    assert class_excluded("PasswordService") and class_excluded("UserDto")
    assert not class_excluded("UserService")
    assert [any(p.search(m) for p in exclude_methods) for m in ("Main", "Dispose")] == [True, True]
    assert not any(p.search("GetAll") for p in exclude_methods)
    assert {"override", "static"} <= set(strings("hw05-methods-async", "exclude_modifiers"))


# ---------------------------------------------------------------- 5. HW05 and HW06 do not collide


def test_hw05_keeps_the_course_connection_string_rule_and_replaces_only_the_ef_one() -> None:
    replaced = {rule.replaces for rule in HW05.review_rules.rules if rule.replaces}
    in_round, _, _ = _round(HW05)

    assert replaced == {"no-entity-framework"}
    assert "connection-string" in in_round


def test_the_connection_string_rule_and_note_end_after_hw05() -> None:
    (rule,) = [r for r in HW05.review_rules.rules if r.id == "hw05-connection-string-in-context"]
    ending = [n.text for n in HW05.lenient_note_ends]

    assert rule.until == "hw05"
    assert [n.until for n in HW05.lenient_note_ends] == ["hw05"]
    assert len(ending) == 1 and "connection string" in ending[0]
    in_hw05, notes_hw05, _ = _round(HW05)
    in_later, notes_later, _ = _round(LATER)
    assert rule.id in in_hw05 and ending[0] in notes_hw05
    assert rule.id not in in_later and ending[0] not in notes_later


def test_the_ef_is_taught_rule_replaces_the_course_rule_in_an_hw05_round() -> None:
    (taught,) = [r for r in HW05.review_rules.rules if r.id == "hw05-ef-now-taught"]
    assert taught.replaces == "no-entity-framework"

    in_hw04, _, _ = _round(HW04)
    in_hw05, _, _ = _round(HW05)

    assert "no-entity-framework" in in_hw04 and "hw05-ef-now-taught" not in in_hw04
    assert "no-entity-framework" not in in_hw05 and "hw05-ef-now-taught" in in_hw05
    taught_start = "Entity Framework is taught in HW05, so a note"
    for role in ROLES:
        texts = role_policy(COURSE, HW05, ALL, role).rules
        assert any(text.startswith(taught_start) for text in texts)
        assert not any(
            text.startswith("Entity Framework is taught in HW05. Never") for text in texts
        )


# ---------------------------------------------------------------- 6. the text-file items end


def test_the_text_file_items_of_hw01_and_hw02_are_not_in_an_hw05_round() -> None:
    in_round, notes, requirements = _round(HW05)
    ended = {note.text for a in ALL for note in a.lenient_note_ends if note.until == "hw04"}

    assert ended and not ended & set(notes)
    assert not {"hw01-data-file-in-repo", "hw02-file-access-in-repositories"} & requirements
    assert not {"no-file-exists", "file-access-note"} & in_round


# ---------------------------------------------------------------- 7. the rules point at real items


def test_every_when_found_id_of_an_hw05_rule_is_an_hw05_requirement() -> None:
    ids = {r.id for r in HW05.requirements}
    found = {item for rule in HW05.review_rules.rules for item in rule.when_found}

    assert found and found <= ids


def test_every_approved_note_of_an_hw05_rule_appears_in_its_example_or_text() -> None:
    for rule in HW05.review_rules.rules:
        shown = rule.text + (rule.example.replace if rule.example else "")
        for note in rule.approved_notes:
            assert note.words.lower() in shown.lower(), (rule.id, note.words)


def test_the_old_data_file_check_excludes_logs_and_build_output() -> None:
    assert patterns("hw05-old-data-file-removed") == ["*.txt"]
    assert strings("hw05-old-data-file-removed", "exclude") == [
        "obj/",
        "bin/",
        "logger-*.txt",
        "nlog*.txt",
        "staticwebassets*.txt",
        "*.FileListAbsolute.txt",
    ]


def test_the_general_not_committed_params_are_unchanged() -> None:
    general = next(a for a in ALL if a.id == "_general")
    uses = [r for r in general.requirements if r.check == "not_committed"]

    assert [dict(r.params) for r in uses] == [{"patterns": ("bin/", "obj/", ".vs/", "*.user")}]
