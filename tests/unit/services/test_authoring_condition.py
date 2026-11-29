"""An assignment's `applies_when` / `skip_when` through the authoring flow: the intake states
it, the draft, the review of hand edits and the approval carry it, and the loader reads it
back. Synthetic data only."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from hw_checker.adapters.assignments_yaml import YamlAssignmentSource
from hw_checker.domain.authoring import AssignmentIntake, AuthorReply
from hw_checker.domain.errors import InvalidAssignmentError
from hw_checker.services.authoring import AuthoringService
from tests.unit.services.authoring_data import INTAKE, build_service, make_folders, valid_reply

CONDITION: dict[str, Any] = {"check": "folder_exists", "params": {"path": "Data"}}
EDIT_INTAKE = "it comes from intake.yaml"


def _service(root: Path, **fields: Any) -> tuple[AuthoringService, AssignmentIntake]:
    make_folders(root, {**INTAKE, **fields})
    service = build_service(root)
    return service, service.load_intake("hw02")


def _file_data(text: str) -> dict[str, Any]:
    data = yaml.safe_load(text)
    assert isinstance(data, dict)
    return data


@pytest.mark.parametrize("key", ["applies_when", "skip_when"])
def test_the_draft_and_the_approval_carry_the_condition(tmp_path: Path, key: str) -> None:
    service, intake = _service(tmp_path, **{key: CONDITION})

    staged = service.stage(intake, valid_reply())
    written = service.approve(intake, valid_reply(), staged)

    assert _file_data(staged.requirements)[key] == CONDITION
    assert _file_data(written_text(written))[key] == CONDITION
    loaded = YamlAssignmentSource(tmp_path / "assignments", tmp_path / "course").load_all()
    assignment = next(a for a in loaded if a.id == "hw02")
    condition = getattr(assignment, key)
    assert condition is not None
    assert condition.check == "folder_exists"
    assert dict(condition.params) == {"path": "Data"}
    assert condition == getattr(intake, key)


def written_text(paths: tuple[Path, ...]) -> str:
    return paths[0].read_text(encoding="utf-8")


def test_without_a_condition_the_files_have_neither_key(tmp_path: Path) -> None:
    service, intake = _service(tmp_path)

    staged = service.stage(intake, valid_reply())

    data = _file_data(staged.requirements)
    assert "applies_when" not in data
    assert "skip_when" not in data


def test_both_conditions_are_a_clear_problem(tmp_path: Path) -> None:
    make_folders(tmp_path, {**INTAKE, "applies_when": CONDITION, "skip_when": CONDITION})

    with pytest.raises(InvalidAssignmentError, match="give applies_when or skip_when, not both"):
        build_service(tmp_path).load_intake("hw02")


def test_a_hand_edit_that_leaves_the_condition_is_no_problem(tmp_path: Path) -> None:
    service, intake = _service(tmp_path, applies_when=CONDITION)
    staged = service.stage(intake, valid_reply())

    _, changed, report = service.review_edits(intake, valid_reply(), staged)

    assert changed == ()
    assert report.passed, report.reasons


@pytest.mark.parametrize("edit", ["change", "remove"])
def test_a_hand_edit_of_the_condition_says_to_edit_the_intake(tmp_path: Path, edit: str) -> None:
    service, intake = _service(tmp_path, applies_when=CONDITION)
    staged = service.stage(intake, valid_reply())
    data = _file_data(staged.requirements)
    if edit == "change":
        data["applies_when"]["params"]["path"] = "Other"
    else:
        del data["applies_when"]
    edited = staged.model_copy(update={"requirements": yaml.safe_dump(data, sort_keys=False)})

    _, _, report = service.review_edits(intake, valid_reply(), edited)

    assert any("'applies_when'" in p and EDIT_INTAKE in p for p in report.problems)


def test_a_hand_added_condition_is_a_problem_naming_the_intake(tmp_path: Path) -> None:
    service, intake = _service(tmp_path)
    staged = service.stage(intake, valid_reply())
    data = {**_file_data(staged.requirements), "skip_when": CONDITION}
    edited = staged.model_copy(update={"requirements": yaml.safe_dump(data, sort_keys=False)})

    _, _, report = service.review_edits(intake, valid_reply(), edited)

    assert any("'skip_when'" in p and EDIT_INTAKE in p for p in report.problems)


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ({"check": "no_such_check", "params": {}}, "no_such_check"),
        ({"check": "folder_exists", "params": {"nope": 1}}, "applies_when, check 'folder_exists'"),
    ],
)
def test_an_unknown_check_or_bad_params_in_the_condition_is_a_problem_naming_it(
    tmp_path: Path, condition: dict[str, Any], expected: str
) -> None:
    service, intake = _service(tmp_path, applies_when=condition)

    report = service.validate(intake, valid_reply())

    assert not report.passed
    assert any(expected in problem for problem in report.problems), report.problems


def test_the_author_cannot_set_the_condition() -> None:
    data = valid_reply().model_dump(mode="json")

    with pytest.raises(ValidationError):
        AuthorReply.model_validate({**data, "applies_when": CONDITION})
