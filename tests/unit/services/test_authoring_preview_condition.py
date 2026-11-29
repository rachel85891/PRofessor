"""The authoring preview with an assignment condition: the repos it does not apply to (or
whose condition cannot be evaluated) are counted apart and left out of the requirement
counts. Synthetic repos only."""

from pathlib import Path
from typing import Any

from hw_checker.domain.authoring import Preview
from hw_checker.services.authoring import AuthoringService
from tests.fakes.execution import FakeCodeRunner
from tests.unit.services.authoring_data import (
    INTAKE,
    build_service,
    make_folders,
    make_repo,
    valid_reply,
    write,
)
from tests.unit.services.condition_data import MARKER, UNKNOWN_SUFFIX, marker_file

CONDITION: dict[str, Any] = {"check": "marker_file", "params": {"name": MARKER}}
LINE = "does not apply to"


def _setup(
    root: Path, key: str | None = "applies_when", runner: FakeCodeRunner | None = None
) -> AuthoringService:
    extra = {key: CONDITION} if key else {}
    make_folders(root, {**INTAKE, **extra})
    clones = root / "workspace" / "clones"
    make_repo(clones / "a", 4)  # applies, passes
    make_repo(clones / "b", 1)  # applies, fails
    make_repo(clones / "c", 1)  # marker missing: does not apply
    make_repo(clones / "d", 1)  # marker missing: does not apply
    make_repo(clones / "e", 4)  # condition cannot be evaluated
    for name in ("a", "b"):
        write(clones / name / MARKER, "x")
    write(clones / "e" / f"{MARKER}{UNKNOWN_SUFFIX}", "x")
    return build_service(root, runner=runner, checks=(marker_file,))


def _preview(service: AuthoringService, with_execution: bool = False) -> Preview:
    return service.validate(service.load_intake("hw02"), valid_reply(), with_execution).preview


def test_repos_it_does_not_apply_to_are_counted_apart_and_left_out_of_the_counts(
    tmp_path: Path,
) -> None:
    preview = _preview(_setup(tmp_path))

    assert preview.repos == 5
    assert (preview.not_applicable, preview.condition_unknown) == (2, 1)
    assert preview.condition == "applies_when marker_file"
    count = preview.count("hw02-projects")
    assert count is not None
    assert (count.failed, count.passed, count.not_evaluated) == (1, 1, 0)


def test_skip_when_counts_the_repos_where_it_holds(tmp_path: Path) -> None:
    preview = _preview(_setup(tmp_path, "skip_when"))

    assert (preview.not_applicable, preview.condition_unknown) == (2, 1)
    count = preview.count("hw02-projects")
    assert count is not None
    assert (count.failed, count.passed) == (2, 0)
    assert preview.condition == "skip_when marker_file"


def test_an_unevaluable_condition_is_never_counted_as_applying(tmp_path: Path) -> None:
    preview = _preview(_setup(tmp_path))

    count = preview.count("hw02-projects")
    assert count is not None
    assert count.failed + count.passed + count.not_evaluated == 2
    assert preview.condition_unknown == 1


def test_a_repo_it_does_not_apply_to_is_not_built(tmp_path: Path) -> None:
    runner = FakeCodeRunner()

    _preview(_setup(tmp_path, runner=runner), with_execution=True)

    assert sorted(r.repo_id for r in runner.requests) == ["a", "b"]


def test_the_report_has_one_line_for_the_repos_it_does_not_apply_to(tmp_path: Path) -> None:
    service = _setup(tmp_path)
    intake = service.load_intake("hw02")
    reply = valid_reply()

    path = service.write_report(intake, reply, service.validate(intake, reply), 1, 3)

    text = path.read_text(encoding="utf-8")
    assert "Does not apply to 2 of 5 repos" in text
    assert "could not be evaluated in 1 of 5 repos" in text


def test_without_a_condition_there_is_no_such_line(tmp_path: Path) -> None:
    service = _setup(tmp_path, key=None)
    intake = service.load_intake("hw02")
    reply = valid_reply()
    report = service.validate(intake, reply)

    path = service.write_report(intake, reply, report, 1, 3)

    assert report.preview.not_applicable == 0
    assert report.preview.condition == ""
    assert LINE not in path.read_text(encoding="utf-8").lower()
