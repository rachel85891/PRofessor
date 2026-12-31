"""The reviewer's and the judge's cache keys: the SHA-256 of the salt and the rendered prompt."""

import hashlib
from typing import Any

import pytest

from hw_checker.domain import AssignmentResult, Finding
from hw_checker.domain.errors import FixError
from tests.fakes.llm import FakeLLMClient
from tests.unit.services import judge_data, reviewer_data
from tests.unit.services.judge_data import finding, second
from tests.unit.services.reviewer_data import (
    ASSIGNMENTS,
    CONTROLLER,
    CONTROLLER_TEXT,
    RESULTS,
    ROOT,
    awaiting,
)

LLM = FakeLLMClient()


def _review_key(salt: str = "", files: dict[str, bytes] | None = None, **limits: Any) -> str:
    reviewer = reviewer_data.service(LLM, files, real_templates=True, cache_salt=salt, **limits)
    return reviewer.cache_key(ASSIGNMENTS, RESULTS, ROOT)


def _judge_key(salt: str = "", candidates: tuple[Finding, ...] = (), **limits: Any) -> str:
    judge = judge_data.service(LLM, real_templates=True, cache_salt=salt, **limits)
    return judge.cache_key(
        judge_data.ASSIGNMENTS,
        judge_data.RESULTS_ALL,
        ROOT,
        candidates or (finding(), second()),
    )


def test_the_reviewer_key_is_the_hash_of_the_salt_and_the_prompt() -> None:
    reviewer = reviewer_data.service(LLM, real_templates=True, cache_salt="salt")
    prompt = reviewer.prompt(ASSIGNMENTS, RESULTS, ROOT)

    expected = hashlib.sha256(f"salt|{prompt}".encode()).hexdigest()

    assert reviewer.cache_key(ASSIGNMENTS, RESULTS, ROOT) == expected


def test_the_judge_key_is_the_hash_of_the_salt_and_the_prompt() -> None:
    judge = judge_data.service(LLM, real_templates=True, cache_salt="salt")
    candidates = (finding(), second())
    prompt = judge.prompt(judge_data.ASSIGNMENTS, judge_data.RESULTS_ALL, ROOT, candidates)

    expected = hashlib.sha256(f"salt|{prompt}".encode()).hexdigest()

    assert judge.cache_key(judge_data.ASSIGNMENTS, judge_data.RESULTS_ALL, ROOT, candidates) == (
        expected
    )


def test_rendering_is_deterministic() -> None:
    reviewer = reviewer_data.service(LLM, real_templates=True)
    judge = judge_data.service(LLM, real_templates=True)
    candidates = (finding(), second())

    assert reviewer.prompt(ASSIGNMENTS, RESULTS, ROOT) == reviewer.prompt(
        ASSIGNMENTS, RESULTS, ROOT
    )
    assert judge.prompt(judge_data.ASSIGNMENTS, RESULTS, ROOT, candidates) == judge.prompt(
        judge_data.ASSIGNMENTS, RESULTS, ROOT, candidates
    )
    assert _review_key("a") == _review_key("a") and _judge_key("a") == _judge_key("a")


def test_a_different_salt_is_a_different_key() -> None:
    assert _review_key("a") != _review_key("b")
    assert _judge_key("a") != _judge_key("b")


def test_a_changed_file_is_a_different_reviewer_key() -> None:
    changed = {**reviewer_data.FILES, CONTROLLER: CONTROLLER_TEXT.encode() + b"// edited\n"}

    assert _review_key(files=changed) != _review_key()


def test_a_changed_pending_set_is_a_different_reviewer_key() -> None:
    reviewer = reviewer_data.service(LLM, real_templates=True)
    fewer = (AssignmentResult(assignment_id="hw04", not_evaluated=awaiting("hw04-interface")),)

    assert reviewer.cache_key(ASSIGNMENTS, fewer, ROOT) != reviewer.cache_key(
        ASSIGNMENTS, RESULTS, ROOT
    )


def test_a_changed_reviewer_limit_that_the_prompt_shows_is_a_different_key() -> None:
    assert _review_key(max_findings_per_repo=3) != _review_key()


def test_a_changed_candidate_is_a_different_judge_key() -> None:
    other = finding(message_en="A different complaint.")

    assert _judge_key(candidates=(other, second())) != _judge_key()


def test_a_changed_judge_context_is_a_different_key() -> None:
    assert _judge_key(context_lines=0, max_file_chars=0) != _judge_key(max_file_chars=0)


def test_a_prompt_that_cannot_be_built_raises_what_the_prompt_raises() -> None:
    with pytest.raises(FixError, match="longer than"):
        _judge_key(max_prompt_chars=50)
    with pytest.raises(FixError, match="longer than"):
        _review_key(max_prompt_chars=50)
