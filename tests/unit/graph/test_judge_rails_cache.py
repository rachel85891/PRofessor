"""The reply cache of the judge rails (stage J5): `review_repo` and `judge_findings` reuse
their replies for a prompt they already answered (fakes only, made-up data, a real
`SqliteCache` in a temp folder)."""

import logging
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from langgraph.cache.memory import InMemoryCache
from langgraph.cache.sqlite import SqliteCache

from hw_checker import bootstrap
from hw_checker.adapters.jinja_templates import JinjaTextTemplates
from hw_checker.adapters.local_files import LocalSourceFiles
from hw_checker.config.settings import LlmRole, LlmSettings, Settings
from hw_checker.domain import Assignment, RepoRunResult, RequirementKind, Severity
from hw_checker.domain.errors import LLMError, LLMOutputError
from hw_checker.graph import GraphServices, build_repo_graph, build_round_graph
from hw_checker.graph.reply_cache import SuccessOnlyCache
from hw_checker.prompts import TEMPLATES_DIR
from hw_checker.services.judging import JudgeConfig, JudgeService
from hw_checker.services.reviewing import ReviewService
from hw_checker.services.validation import ValidationService
from tests.fakes.git import FakeGitClient
from tests.fakes.llm import FakeLLMClient
from tests.unit.domain import builders
from tests.unit.graph.harness import CATALOG, Harness, url
from tests.unit.graph.rails_data import (
    CA,
    CB,
    QuoteRejectingValidator,
    every_kind_reply,
    every_kind_verdicts,
    reviewer_reply,
    with_code,
)
from tests.unit.services.fixer_data import COURSE
from tests.unit.services.reviewer_data import config

NAMES = ("avigail", "batya")
TEXTS = {"avigail": "class Alpha { }\n", "batya": "class Beta { }\n"}
NO_CACHE_POLICY_NODES = ("review_repo", "judge_findings")


def _cache(path: Path) -> SqliteCache[object]:
    return SqliteCache(path=str(path), serde=bootstrap.checkpoint_serializer())


def _with_extra_requirement(catalog: tuple[Assignment, ...]) -> tuple[Assignment, ...]:
    extra = builders.requirement(id="r-e", kind=RequirementKind.CODE, severity=Severity.MINOR)
    return tuple(
        a.model_copy(update={"requirements": (*a.requirements, extra)}) if a.id == "hw02" else a
        for a in catalog
    )


def _with_requirement_text(catalog: tuple[Assignment, ...]) -> tuple[Assignment, ...]:
    return tuple(
        a.model_copy(
            update={
                "requirements": tuple(
                    r.model_copy(update={"description": "A new wording."}) if r.id == "r-a" else r
                    for r in a.requirements
                )
            }
        )
        for a in catalog
    )


def _services(
    reviewer: FakeLLMClient,
    judge: FakeLLMClient,
    templates_dir: Path = TEMPLATES_DIR,
    reviewer_limits: dict[str, Any] | None = None,
    judge_limits: dict[str, Any] | None = None,
) -> dict[str, Any]:
    templates = JinjaTextTemplates(templates_dir)
    judge_config = JudgeConfig(
        **({"max_prompt_chars": 80_000, "context_lines": 8} | (judge_limits or {}))
    )
    return {
        "reviewing": ReviewService(
            reviewer, LocalSourceFiles(), templates, config(**(reviewer_limits or {})), COURSE
        ),
        "validating": ValidationService(QuoteRejectingValidator()),
        "judging": JudgeService(judge, LocalSourceFiles(), templates, judge_config, COURSE),
    }


@dataclass
class Play:
    """One round over the fakes."""

    harness: Harness
    run_id: str
    output: dict[str, Any]
    reviewer: FakeLLMClient
    judge: FakeLLMClient

    def repo(self, name: str) -> RepoRunResult:
        run = self.harness.storage.runs.get(self.run_id)
        return next(r for r in run.repo_runs if r.repo.repo_id == f"{name}__api")


def play(
    tmp_path: Path,
    cache: SqliteCache[object] | None,
    run_id: str = "run-1",
    names: Sequence[str] = NAMES,
    texts: dict[str, str] | None = None,
    catalog: tuple[Assignment, ...] | None = None,
    reviewer: FakeLLMClient | None = None,
    judge: FakeLLMClient | None = None,
    **services: Any,
) -> Play:
    """One round of `names` over fresh fakes (the repo's files are `texts`), with `cache`."""
    harness = Harness(tmp_path / run_id, catalog=catalog or with_code(), names=tuple(names))
    folders = {}
    for name, text in (texts or TEXTS).items():
        folder = tmp_path / "sources" / name
        folder.mkdir(parents=True, exist_ok=True)
        # The candidates quote `alpha.cs`, so the judge's prompt shows the repo's own text.
        for file_name in ("Program.cs", "alpha.cs"):
            (folder / file_name).write_text(text, encoding="utf-8")
        folders[url(name)] = folder
    harness.git = FakeGitClient(sources=folders)
    reviewer = reviewer or FakeLLMClient({"reviewer": [every_kind_reply()]})
    judge = judge or FakeLLMClient({"judge": [every_kind_verdicts()]})
    graph = build_round_graph(
        harness.catalog,
        harness.services(**_services(reviewer, judge, **services)),
        2,
        rails_cache=cache,
    )
    output = harness.run(graph, assignment_id="hw02", run_id=run_id)
    return Play(harness, run_id, output, reviewer, judge)


# ---- a second round on the same commits asks nothing


def test_a_second_round_on_unchanged_commits_calls_neither_the_reviewer_nor_the_judge(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cache.sqlite"
    first = play(tmp_path, _cache(path))

    # A new cache object on the same file, the repos in the other order: a new process.
    second = play(tmp_path, _cache(path), run_id="run-2", names=tuple(reversed(NAMES)))

    assert (len(first.reviewer.calls), len(first.judge.calls)) == (2, 2)
    assert (len(second.reviewer.calls), len(second.judge.calls)) == (0, 0)
    for name in NAMES:
        assert second.repo(name).assignment_results == first.repo(name).assignment_results
        assert second.repo(name).judged_findings == first.repo(name).judged_findings
        assert second.repo(name).judged_findings != ()
    assert second.harness.report_writer.repo_reports and len(
        second.harness.report_writer.repo_reports
    ) == len(first.harness.report_writer.repo_reports)
    for report in second.harness.report_writer.repo_reports:
        before = next(
            r
            for r in first.harness.report_writer.repo_reports
            if r.repo_run.repo.repo_id == report.repo_run.repo.repo_id
        )
        assert report.repo_run.assignment_results == before.repo_run.assignment_results
        assert report.repo_run.judged_findings == before.repo_run.judged_findings
    assert (first.output["summary"].llm_calls, first.output["summary"].llm_input_tokens) == (
        4,
        4 * 100,
    )
    summary = second.output["summary"]
    assert (summary.llm_calls, summary.llm_input_tokens, summary.llm_output_tokens) == (0, 0, 0)


def test_the_log_says_hit_or_miss_with_the_node_and_never_the_prompt(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "cache.sqlite"
    caplog.set_level(logging.INFO)

    play(tmp_path, _cache(path), names=("avigail",))
    play(tmp_path, _cache(path), run_id="run-2", names=("avigail",))

    lines = [record.getMessage() for record in caplog.records]
    assert "Cache miss: asking the reviewer" in lines
    assert "Cache miss: asking the judge" in lines
    assert lines.count("Cache hit: review_repo") == 1
    assert lines.count("Cache hit: judge_findings") == 1
    assert not [line for line in lines if "student_file" in line or "class Alpha" in line]


def test_without_a_cache_every_round_asks_again(tmp_path: Path) -> None:
    first = play(tmp_path, None)
    second = play(tmp_path, None, run_id="run-2")

    assert len(first.reviewer.calls) == len(second.reviewer.calls) == 2
    assert len(second.judge.calls) == 2
    assert second.output["summary"].llm_calls == 4


# ---- a different input misses


def _edited_file(tmp_path: Path) -> dict[str, Any]:
    return {"texts": {**TEXTS, "avigail": "class Alpha { int x; }\n"}}


def _template_edit(tmp_path: Path) -> dict[str, Any]:
    folder = tmp_path / "templates"
    shutil.copytree(TEMPLATES_DIR, folder, ignore=shutil.ignore_patterns("__pycache__"))
    with (folder / "reviewer.md.j2").open("a", encoding="utf-8") as template:
        template.write("\nOne more line.\n")
    return {"templates_dir": folder}


def _reviewer_model(role: LlmRole, model: str = "other/model") -> dict[str, Any]:
    settings = Settings()
    other = settings.model_copy(
        update={
            "llm": LlmSettings(roles={**settings.llm.roles, role: model}),
        }
    )
    return {"salt": bootstrap.reviewer_cache_salt(other)}


CHANGES: dict[str, Callable[[Path], dict[str, Any]]] = {
    "a changed file": lambda tmp: _edited_file(tmp),
    "a changed requirement text": lambda tmp: {"catalog": _with_requirement_text(with_code())},
    "a changed pending set": lambda tmp: {"catalog": _with_extra_requirement(with_code())},
    "a changed reviewer config field": lambda tmp: {
        "reviewer_limits": {"max_findings_per_repo": 3}
    },
    "a changed prompt template": lambda tmp: _template_edit(tmp),
    "a changed reviewer model": lambda tmp: {
        "reviewer_limits": {"cache_salt": _reviewer_model("reviewer")["salt"]}
    },
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_changed_input_makes_the_reviewer_ask_again(tmp_path: Path, change: str) -> None:
    path = tmp_path / "cache.sqlite"
    first = play(tmp_path, _cache(path), names=("avigail",))
    assert len(first.reviewer.calls) == 1

    second = play(
        tmp_path, _cache(path), run_id="run-2", names=("avigail",), **CHANGES[change](tmp_path)
    )

    assert len(second.reviewer.calls) == 1


def test_an_unchanged_repo_still_hits_when_another_repo_changed(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    play(tmp_path, _cache(path))

    second = play(
        tmp_path, _cache(path), run_id="run-2", texts={**TEXTS, "batya": "class Beta { int y; }\n"}
    )

    assert len(second.reviewer.calls) == 1
    assert "Beta { int y; }" in second.reviewer.calls[0].prompt


def test_a_changed_judge_model_asks_the_judge_again_but_not_the_reviewer(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    settings = Settings()
    other = settings.model_copy(
        update={
            "llm": LlmSettings(roles={**settings.llm.roles, "judge": "other/model"}),
        }
    )
    play(tmp_path, _cache(path), names=("avigail",))

    second = play(
        tmp_path,
        _cache(path),
        run_id="run-2",
        names=("avigail",),
        judge_limits={"cache_salt": bootstrap.judge_cache_salt(other)},
    )

    assert len(second.reviewer.calls) == 0
    assert len(second.judge.calls) == 1


def test_a_changed_reviewer_model_leaves_the_judge_key_alone_until_the_candidates_change(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cache.sqlite"
    salt: dict[str, Any] = {"reviewer_limits": {"cache_salt": _reviewer_model("reviewer")["salt"]}}
    third: dict[str, Any] = {
        "reviewer_limits": {"cache_salt": _reviewer_model("reviewer", "third/model")["salt"]}
    }
    play(tmp_path, _cache(path), names=("avigail",))

    same_candidates = play(tmp_path, _cache(path), run_id="run-2", names=("avigail",), **salt)
    fewer_candidates = play(
        tmp_path,
        _cache(path),
        run_id="run-3",
        names=("avigail",),
        reviewer=FakeLLMClient({"reviewer": [reviewer_reply(CA, CB)]}),
        **third,
    )

    assert (len(same_candidates.reviewer.calls), len(same_candidates.judge.calls)) == (1, 0)
    assert (len(fewer_candidates.reviewer.calls), len(fewer_candidates.judge.calls)) == (1, 1)


# ---- a failure is never cached


def test_a_reviewer_reply_that_cannot_be_read_is_not_cached(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    broken = FakeLLMClient(errors={"reviewer": LLMOutputError("not json")})

    first = play(
        tmp_path,
        _cache(path),
        names=("avigail",),
        reviewer=broken,
        reviewer_limits={"reply_attempts": 2},
    )
    second = play(tmp_path, _cache(path), run_id="run-2", names=("avigail",))

    assert len(broken.calls) == 2
    assert len(first.output["round_errors"]) == 1
    assert len(second.reviewer.calls) == 1
    assert second.output.get("round_errors", []) == []
    assert len(second.judge.calls) == 1


def test_a_reviewer_call_that_failed_is_not_cached(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    down = FakeLLMClient(errors={"reviewer": LLMError("the seat is used up")})

    play(tmp_path, _cache(path), names=("avigail",), reviewer=down)
    second = play(tmp_path, _cache(path), run_id="run-2", names=("avigail",))

    assert len(second.reviewer.calls) == 1


def test_a_judge_failure_is_not_cached_but_the_reviewers_reply_is(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    broken = FakeLLMClient(errors={"judge": LLMOutputError("not json")})

    first = play(
        tmp_path,
        _cache(path),
        names=("avigail",),
        judge=broken,
        judge_limits={"reply_attempts": 2},
    )
    second = play(tmp_path, _cache(path), run_id="run-2", names=("avigail",))

    assert len(broken.calls) == 2
    assert len(first.output["round_errors"]) == 1
    assert (len(second.reviewer.calls), len(second.judge.calls)) == (0, 1)
    assert second.output.get("round_errors", []) == []


def test_a_prompt_that_cannot_be_built_is_a_round_error_and_not_cached(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"

    first = play(
        tmp_path, _cache(path), names=("avigail",), reviewer_limits={"max_prompt_chars": 50}
    )
    second = play(tmp_path, _cache(path), run_id="run-2", names=("avigail",))

    assert first.reviewer.calls == []
    (error,) = first.output["round_errors"]
    assert "review_repo" in error and "longer than 50 characters" in error
    assert len(second.reviewer.calls) == 1


def test_a_repo_with_nothing_to_review_asks_nothing_with_the_cache_on(tmp_path: Path) -> None:
    harness = Harness(tmp_path, catalog=CATALOG, names=("avigail",))
    reviewer = FakeLLMClient({"reviewer": [every_kind_reply()]})
    judge = FakeLLMClient({"judge": [every_kind_verdicts()]})
    graph = build_round_graph(
        harness.catalog,
        harness.services(**_services(reviewer, judge)),
        2,
        rails_cache=InMemoryCache(),
    )

    harness.run(graph, assignment_id="hw02")

    assert reviewer.calls == [] and judge.calls == []


# ---- off means today's graph


def _repo_graph(tmp_path: Path, rails: bool = True, **graph_args: Any) -> Any:
    harness = Harness(tmp_path, catalog=with_code())
    values: dict[str, Any] = (
        _services(FakeLLMClient(), FakeLLMClient()) if rails else {"validating": None}
    )
    services: GraphServices = harness.services(**values)
    return build_repo_graph(harness.catalog, services, **graph_args)


def _shape(graph: Any) -> tuple[set[str], set[tuple[str, str]]]:
    drawn = graph.get_graph()
    return set(drawn.nodes), {(e.source, e.target) for e in drawn.edges}


def test_the_rails_without_a_rails_cache_have_no_cache_policy_and_no_cache(
    tmp_path: Path,
) -> None:
    graph = _repo_graph(tmp_path)

    assert all(graph.builder.nodes[name].cache_policy is None for name in NO_CACHE_POLICY_NODES)
    assert graph.cache is None


def test_the_rails_cache_changes_neither_the_nodes_nor_the_edges(tmp_path: Path) -> None:
    plain = _repo_graph(tmp_path / "a")
    cached = _repo_graph(tmp_path / "b", rails_cache=InMemoryCache())

    assert _shape(cached) == _shape(plain)


def test_with_a_rails_cache_the_two_nodes_have_a_policy_and_no_other_node_has_one(
    tmp_path: Path,
) -> None:
    graph = _repo_graph(tmp_path, rails_cache=InMemoryCache())

    with_policy = {name for name, node in graph.builder.nodes.items() if node.cache_policy}
    assert with_policy == set(NO_CACHE_POLICY_NODES)
    assert isinstance(graph.cache, SuccessOnlyCache)


def test_the_rails_off_have_today_s_graph_even_with_a_rails_cache(tmp_path: Path) -> None:
    plain = _repo_graph(tmp_path / "a", rails=False)
    cached = _repo_graph(tmp_path / "b", rails=False, rails_cache=InMemoryCache())

    assert _shape(cached) == _shape(plain)
    assert not {"review_repo", "judge_findings"} & set(_shape(cached)[0])
    assert all(node.cache_policy is None for node in cached.builder.nodes.values())
    assert cached.cache is None


# ---- drawing


@pytest.mark.parametrize("xray", [1, 2, True])
def test_the_round_graph_with_the_rails_cache_can_be_drawn(
    tmp_path: Path, xray: int | bool
) -> None:
    harness = Harness(tmp_path, catalog=with_code())
    graph = build_round_graph(
        harness.catalog,
        harness.services(**_services(FakeLLMClient(), FakeLLMClient())),
        2,
        rails_cache=InMemoryCache(),
    )

    nodes = graph.get_graph(xray=xray).nodes

    if xray != 1:
        assert any(name.endswith("check_repo:review_repo") for name in nodes)


@pytest.mark.parametrize("node", NO_CACHE_POLICY_NODES)
def test_a_key_function_on_a_partial_state_gives_a_stable_fixed_key(
    tmp_path: Path, node: str
) -> None:
    graph = _repo_graph(tmp_path, rails_cache=InMemoryCache())
    policy = graph.builder.nodes[node].cache_policy
    key = policy.key_func

    assert key({}) == key({})
    assert key({"repo": builders.repo_target()}) == key({})  # still missing the selection
    nothing = key({"repo": builders.repo_target(), "selected_assignment_ids": ["hw02"]})
    assert nothing != key({})
