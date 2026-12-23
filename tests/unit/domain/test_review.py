from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from hw_checker.domain import EditAction, ReportEdit, Severity

CREATED = datetime(2026, 12, 23, 9, 30, tzinfo=UTC)


def edit(action: EditAction, **overrides: Any) -> ReportEdit:
    values: dict[str, Any] = {
        "edit_id": "e-1",
        "repo_run_id": "run-1/dana__api",
        "finding_id": "f-1",
        "action": action,
        "actor": "dev",
        "created_at": CREATED,
    }
    return ReportEdit.model_validate(values | overrides)


@pytest.mark.parametrize("action", [EditAction.REMOVE, EditAction.RESTORE, EditAction.UNDO])
def test_actions_without_a_value_need_no_after_values(action: EditAction) -> None:
    assert edit(action).action is action


def test_set_severity_with_after_severity_builds() -> None:
    built = edit(
        EditAction.SET_SEVERITY, before_severity=Severity.MINOR, after_severity=Severity.CRITICAL
    )

    assert built.after_severity is Severity.CRITICAL


def test_reword_with_after_message_builds() -> None:
    built = edit(EditAction.REWORD, before_message="Old", after_message="New", note="Clearer")

    assert built.after_message == "New"
    assert built.note == "Clearer"


def test_set_severity_needs_after_severity() -> None:
    with pytest.raises(ValidationError, match="after_severity is required"):
        edit(EditAction.SET_SEVERITY)


def test_reword_needs_after_message() -> None:
    with pytest.raises(ValidationError, match="after_message is required"):
        edit(EditAction.REWORD)


@pytest.mark.parametrize("action", [EditAction.REMOVE, EditAction.RESTORE, EditAction.UNDO])
@pytest.mark.parametrize(
    "extra", [{"after_severity": Severity.MINOR}, {"after_message": "Some text"}]
)
def test_other_actions_refuse_after_values(action: EditAction, extra: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="not allowed"):
        edit(action, **extra)


def test_reword_refuses_after_severity_and_set_severity_refuses_after_message() -> None:
    with pytest.raises(ValidationError, match="not allowed"):
        edit(EditAction.REWORD, after_message="New", after_severity=Severity.MINOR)
    with pytest.raises(ValidationError, match="not allowed"):
        edit(EditAction.SET_SEVERITY, after_severity=Severity.MINOR, after_message="New")


def test_created_at_must_be_timezone_aware() -> None:
    with pytest.raises(ValidationError):
        edit(EditAction.REMOVE, created_at=datetime(2026, 12, 23, 9, 30))


@pytest.mark.parametrize("field", ["edit_id", "repo_run_id", "finding_id", "actor"])
def test_required_text_fields_refuse_blank_values(field: str) -> None:
    with pytest.raises(ValidationError):
        edit(EditAction.REMOVE, **{field: " "})


def test_blank_note_is_refused() -> None:
    with pytest.raises(ValidationError):
        edit(EditAction.REMOVE, note=" ")


def test_unknown_action_is_refused() -> None:
    with pytest.raises(ValidationError):
        ReportEdit.model_validate(edit(EditAction.REMOVE).model_dump() | {"action": "delete"})


def test_report_edit_is_frozen() -> None:
    built = edit(EditAction.REMOVE)

    with pytest.raises(ValidationError):
        built.note = "Later"  # type: ignore[misc]
