"""The report edit service applies, checks and records edits (made-up data)."""

import pytest

from hw_checker.domain import EditAction, Severity
from hw_checker.domain.errors import NotFoundError, ReviewError
from tests.fakes.clock import DEFAULT_NOW
from tests.unit.services.report_edit_data import (
    ACTOR,
    DETERMINISTIC,
    LOWERED,
    NOT_JUDGED,
    REJECTED,
    REPO_ID,
    RUN_ID,
    edit_service,
    stored_storage,
)


def shown_ids(view_effective: object) -> list[str]:
    return [item.finding.id for item in view_effective.shown]  # type: ignore[attr-defined]


def test_view_without_edits_shows_the_judged_findings() -> None:
    service, _ = edit_service(stored_storage())
    view = service.view(RUN_ID, REPO_ID)
    assert view.assignment_id == "hw03"
    assert shown_ids(view.effective) == [DETERMINISTIC, LOWERED]
    assert [item.finding.id for item in view.effective.rejected] == [REJECTED]
    assert [item.id for item in view.effective.not_judged] == [NOT_JUDGED]
    assert view.edits == ()


def test_remove_then_restore() -> None:
    service, _ = edit_service(stored_storage())
    view = service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REMOVE, actor=ACTOR)
    assert shown_ids(view.effective) == [DETERMINISTIC]
    assert [item.finding.id for item in view.effective.removed_by_user] == [LOWERED]
    view = service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.RESTORE, actor=ACTOR)
    restored = next(item for item in view.effective.shown if item.finding.id == LOWERED)
    assert restored.severity is Severity.CRITICAL
    assert restored.message == restored.finding.message_en
    assert restored.edited_by_user


def test_restore_a_judge_rejected_finding_at_its_original_values() -> None:
    service, _ = edit_service(stored_storage())
    view = service.apply(RUN_ID, REPO_ID, REJECTED, EditAction.RESTORE, actor=ACTOR)
    restored = next(item for item in view.effective.shown if item.finding.id == REJECTED)
    assert restored.severity is restored.finding.severity
    assert restored.message == restored.finding.message_en
    assert view.effective.rejected == ()


def test_raising_a_judge_lowered_severity_shows_the_developers_value() -> None:
    service, _ = edit_service(stored_storage())
    view = service.apply(
        RUN_ID, REPO_ID, LOWERED, EditAction.SET_SEVERITY, severity=Severity.MAJOR, actor=ACTOR
    )
    item = next(item for item in view.effective.shown if item.finding.id == LOWERED)
    assert item.severity is Severity.MAJOR
    assert item.edited_by_user
    assert view.edits[0].before_severity is Severity.MINOR
    assert view.edits[0].after_severity is Severity.MAJOR


def test_lowering_a_severity_records_the_value_before() -> None:
    service, _ = edit_service(stored_storage())
    view = service.apply(
        RUN_ID, REPO_ID, DETERMINISTIC, EditAction.SET_SEVERITY, severity=Severity.MINOR,
        actor=ACTOR,
    )  # fmt: skip
    assert view.edits[0].before_severity is Severity.CRITICAL


def test_reword_records_the_effective_message_before_and_strips() -> None:
    service, _ = edit_service(stored_storage())
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REWORD, message="  First.  ", actor=ACTOR)
    view = service.apply(
        RUN_ID, REPO_ID, LOWERED, EditAction.REWORD, message="Second.", actor=ACTOR
    )
    assert [e.before_message for e in view.edits] == [
        "Message of c-1.\nSecond line.",
        "First.",
    ]
    assert view.edits[0].after_message == "First."
    item = next(item for item in view.effective.shown if item.finding.id == LOWERED)
    assert item.message == "Second."


def test_remove_carries_no_before_or_after() -> None:
    service, _ = edit_service(stored_storage())
    edit = service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REMOVE, actor=ACTOR).edits[0]
    assert (edit.before_severity, edit.after_severity) == (None, None)
    assert (edit.before_message, edit.after_message) == (None, None)


def test_undo_twice_then_nothing_to_undo() -> None:
    service, _ = edit_service(stored_storage())
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REMOVE, actor=ACTOR)
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.RESTORE, actor=ACTOR)
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.UNDO, actor=ACTOR)
    view = service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.UNDO, actor=ACTOR)
    assert shown_ids(view.effective) == [DETERMINISTIC, LOWERED]
    assert not next(i for i in view.effective.shown if i.finding.id == LOWERED).edited_by_user
    with pytest.raises(ReviewError):
        service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.UNDO, actor=ACTOR)
    assert len(view.edits) == 4  # undo is recorded, never a delete


def test_id_and_time_come_from_the_factory_and_the_clock_and_history_keeps_order() -> None:
    service, clock = edit_service(stored_storage())
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REMOVE, note=" why ", actor=ACTOR)
    clock.advance(60)
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.UNDO, actor=ACTOR)
    history = service.history(RUN_ID, REPO_ID)
    assert [e.edit_id for e in history] == ["e-1", "e-2"]
    assert history[0].created_at == DEFAULT_NOW
    assert (history[1].created_at - DEFAULT_NOW).total_seconds() == 60
    assert history[0].note == "why"
    assert history[1].note is None
    assert history[0].actor == ACTOR


@pytest.mark.parametrize(
    ("finding_id", "action", "extra"),
    [
        (LOWERED, EditAction.RESTORE, {}),
        (REJECTED, EditAction.REMOVE, {}),
        (NOT_JUDGED, EditAction.REWORD, {"message": "x"}),
        ("no-such", EditAction.REMOVE, {}),
        ("no-such", EditAction.SET_SEVERITY, {"severity": Severity.MINOR}),
        (LOWERED, EditAction.SET_SEVERITY, {"severity": Severity.MINOR}),
        (LOWERED, EditAction.SET_SEVERITY, {}),
        (LOWERED, EditAction.REWORD, {"message": "   "}),
        (LOWERED, EditAction.REWORD, {}),
        (LOWERED, EditAction.UNDO, {}),
    ],
)
def test_a_refused_edit_saves_nothing(
    finding_id: str, action: EditAction, extra: dict[str, object]
) -> None:
    storage = stored_storage()
    service, _ = edit_service(storage)
    with pytest.raises(ReviewError):
        service.apply(RUN_ID, REPO_ID, finding_id, action, actor=ACTOR, **extra)  # type: ignore[arg-type]
    assert service.history(RUN_ID, REPO_ID) == ()


def test_removing_a_removed_finding_is_refused() -> None:
    service, _ = edit_service(stored_storage())
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REMOVE, actor=ACTOR)
    with pytest.raises(ReviewError):
        service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REMOVE, actor=ACTOR)
    assert len(service.history(RUN_ID, REPO_ID)) == 1


def test_a_blank_actor_is_refused() -> None:
    service, _ = edit_service(stored_storage())
    with pytest.raises(ReviewError):
        service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REMOVE, actor="  ")


def test_unknown_repo_and_unknown_run() -> None:
    service, _ = edit_service(stored_storage())
    with pytest.raises(NotFoundError):
        service.view(RUN_ID, "nobody__api")
    with pytest.raises(NotFoundError):
        service.apply("no-run", REPO_ID, LOWERED, EditAction.REMOVE, actor=ACTOR)
    with pytest.raises(NotFoundError):
        service.history("no-run", REPO_ID)


def test_the_stored_run_is_unchanged_by_any_sequence_of_edits() -> None:
    storage = stored_storage()
    before = storage.runs.get(RUN_ID)
    service, _ = edit_service(storage)
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.REMOVE, actor=ACTOR)
    service.apply(RUN_ID, REPO_ID, REJECTED, EditAction.RESTORE, actor=ACTOR)
    service.apply(RUN_ID, REPO_ID, REJECTED, EditAction.REWORD, message="New.", actor=ACTOR)
    service.apply(
        RUN_ID, REPO_ID, DETERMINISTIC, EditAction.SET_SEVERITY, severity=Severity.MINOR,
        actor=ACTOR,
    )  # fmt: skip
    service.apply(RUN_ID, REPO_ID, LOWERED, EditAction.UNDO, actor=ACTOR)
    assert storage.runs.get(RUN_ID) == before


def test_the_service_imports_only_the_domain_and_the_ports() -> None:
    import ast
    from pathlib import Path

    import hw_checker.services.report_edits as module

    tree = ast.parse(Path(module.__file__ or "").read_text(encoding="utf-8"))
    imported = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("hw_checker")
    }
    assert imported
    assert all(name.split(".")[1] in ("domain", "ports") for name in imported)
