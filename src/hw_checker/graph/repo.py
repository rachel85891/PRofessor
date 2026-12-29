"""Level 2: the subgraph that checks one repo against every assignment of the round."""

import hashlib
import logging
from collections.abc import Callable

from langgraph.cache.base import BaseCache
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import CachePolicy, RetryPolicy

from hw_checker.config.errors import ConfigurationError
from hw_checker.domain import Assignment, RepoRunResult, RepoRunStatus
from hw_checker.domain.effective_run import effective_run
from hw_checker.domain.errors import HwCheckerError, LLMOutputError
from hw_checker.domain.judge_merge import dedupe_judged, merge_review
from hw_checker.graph.assignment import assignment_node_name, build_assignment_graph
from hw_checker.graph.fix import build_fix_graph
from hw_checker.graph.guard import Update, guarded
from hw_checker.graph.reply_cache import RAILS_FAILURE_CHANNELS, SuccessOnlyCache
from hw_checker.graph.services import GraphServices
from hw_checker.graph.state import RepoInput, RepoOutput, RepoState
from hw_checker.services.dependencies import hold_back_dependents

RepoGraph = CompiledStateGraph[RepoState, None, RepoInput, RepoOutput]
logger = logging.getLogger(__name__)
DRAWING = "drawing"
"""Stands for the missing inputs in the cache key of a partial state (graph drawing only)."""
NOTHING_TO_ASK = "nothing-to-ask"
"""The cache key of a repo for which the node asks nothing and returns no update."""
UNRENDERABLE = "unrenderable"
"""The cache key part of a repo whose prompt cannot be built; the step then fails, uncached."""
REVIEW_KEY_INPUTS = ("repo", "selected_assignment_ids")
JUDGE_KEY_INPUTS = ("repo", "selected_assignment_ids")


def build_repo_graph(
    assignments: tuple[Assignment, ...],
    services: GraphServices,
    cache: BaseCache[object] | None = None,
    rails_cache: BaseCache[object] | None = None,
) -> RepoGraph:
    """Build `fetch_repo → build_and_run → assignment_<id> (in parallel) →
    hold_back_dependents → record_repo → write_report`, then `fix_repo → update_report`
    when the fixer is on. With the judge rails on (`services.reviewing`), `review_repo` runs
    between the assignment nodes and `hold_back_dependents`: one reviewer call per repo, which
    leaves its candidate findings in the state (ADR 0025). `validate_findings`,
    `judge_findings` and `merge_findings` follow it, and `effective_findings` runs between
    `write_report` and `fix_repo` when the fixer is on too; without the rails the graph has
    none of these nodes.

    `assignments` is the whole catalog, so every assignment gets a node (ADR 0019); the
    ones outside a round's selection return no result. A failed fetch goes straight to
    `record_repo`; a failed build still runs the assignment nodes. `hold_back_dependents`
    replaces the results of the requirements whose `depends_on` names one that did not pass,
    in any assignment, so what is stored, reported and fixed reports it once. The fixer runs only on
    a fetched repo with assignment results (ADR 0021); `cache` keeps its LLM replies.

    `rails_cache` keeps the replies of `review_repo` and `judge_findings` (never a failed
    step), keyed by the prompt each would send, so a round on unchanged commits asks nothing.
    It is compiled into this graph itself (in LangGraph 1.2.18 a subgraph does not inherit
    its parent's cache). Without it, or without the rails, no node has a cache policy.

    Raises:
        ConfigurationError: `services.reviewing` is set without `validating` or `judging`.
    """
    by_id = {assignment.id: assignment for assignment in assignments}

    def selected(state: RepoState) -> tuple[Assignment, ...]:
        return tuple(by_id[i] for i in state["selected_assignment_ids"] if i in by_id)

    def fetch_repo(state: RepoState) -> Update:
        return guarded(
            "fetch_repo",
            state["run_id"],
            state["repo"].repo_id,
            lambda: {
                "fetched": services.fetch.fetch(state["repo"], by_id.get(state["assignment_id"]))
            },
        )

    def build_and_run(state: RepoState) -> Update:
        return guarded(
            "build_and_run",
            state["run_id"],
            state["repo"].repo_id,
            lambda: {
                "execution": services.execution.execute(
                    state["run_id"],
                    state["repo"].repo_id,
                    state["fetched"].working_copy,
                    selected(state),
                )
            },
        )

    def review_repo(state: RepoState) -> Update:
        reviewing = services.reviewing
        results = state.get("assignment_results", [])
        if (
            reviewing is None
            or "fetched" not in state
            or state.get("errors")
            or not reviewing.pending(selected(state), results)
        ):
            return {}
        repo_id = state["repo"].repo_id

        def review() -> Update:
            if rails_cache is not None:
                logger.info("Cache miss: asking the reviewer")
            outcome = reviewing.review(
                state["run_id"], selected(state), results, state["fetched"].working_copy
            )
            update: Update = {
                "review_candidates": list(outcome.findings),
                "reviewed_ids": list(outcome.checked),
                "review_dropped": list(outcome.dropped),
            }
            if outcome.usage is not None:
                update["llm_usage"] = [outcome.usage]
            return update

        # A reviewer that fails is a round error, like the fixer's: the repo keeps its status
        # and its results, and the `code` requirements stay awaiting the reviewer.
        return guarded(
            "review_repo",
            state["run_id"],
            repo_id,
            review,
            on_error=lambda message: {"round_errors": [f"{repo_id}: {message}"]},
            retry_on=lambda error: isinstance(error, LLMOutputError),
            max_attempts=reviewing.reply_attempts,
        )

    def validate_findings(state: RepoState) -> Update:
        validating = services.validating
        if validating is None or "reviewed_ids" not in state:
            return {}
        repo_id = state["repo"].repo_id

        def validate() -> Update:
            outcome = validating.validate(
                state["fetched"].working_copy,
                selected(state),
                state.get("assignment_results", []),
                state.get("review_candidates", []),
            )
            return {
                "validated_findings": list(outcome.accepted),
                "validator_rejections": list(outcome.rejected),
            }

        # A validation that fails is a round error and sets nothing, so nothing is merged:
        # a candidate that was not validated is never accepted.
        return guarded(
            "validate_findings",
            state["run_id"],
            repo_id,
            validate,
            on_error=lambda message: {"round_errors": [f"{repo_id}: {message}"]},
        )

    def judge_findings(state: RepoState) -> Update:
        judging = services.judging
        candidates = state.get("validated_findings", [])
        if judging is None or not candidates:
            return {}
        repo_id = state["repo"].repo_id

        def judge() -> Update:
            if rails_cache is not None:
                logger.info("Cache miss: asking the judge")
            outcome = judging.judge(
                state["run_id"],
                selected(state),
                state.get("assignment_results", []),
                state["fetched"].working_copy,
                candidates,
            )
            update: Update = {"judge_verdicts": list(outcome.verdicts)}
            if outcome.usage is not None:
                update["llm_usage"] = [outcome.usage]
            return update

        # A judge that fails is a round error: no verdicts are set, so the candidates are
        # merged as "not judged" and the repo keeps its status and results.
        return guarded(
            "judge_findings",
            state["run_id"],
            repo_id,
            judge,
            on_error=lambda message: {"round_errors": [f"{repo_id}: {message}"]},
            retry_on=lambda error: isinstance(error, LLMOutputError),
            max_attempts=judging.reply_attempts,
        )

    def merge_findings(state: RepoState) -> Update:
        if "validated_findings" not in state:
            return {}
        repo_id = state["repo"].repo_id

        def merge() -> Update:
            merged = merge_review(
                state.get("assignment_results", []),
                state["validated_findings"],
                state.get("reviewed_ids", []),
            )
            placed = {finding.id for finding in merged.placed}
            # A rejection never shadows the verdict of a placed candidate with the same id.
            rejections = [
                item
                for item in state.get("validator_rejections", [])
                if item.finding.id not in placed
            ]
            verdicts = [
                item for item in state.get("judge_verdicts", []) if item.finding.id in placed
            ]
            logger.info(
                "Merge: %d candidates placed, %d unplaced", len(merged.placed), len(merged.unplaced)
            )
            return {
                "assignment_results": list(merged.results),
                "judged_findings": list(dedupe_judged([*rejections, *verdicts])),
            }

        return guarded(
            "merge_findings",
            state["run_id"],
            repo_id,
            merge,
            on_error=lambda message: {"round_errors": [f"{repo_id}: {message}"]},
        )

    def hold_back(state: RepoState) -> Update:
        # With the rails on, what blocks a dependent is the effective view, so a candidate the
        # judge rejected does not hold anyone back as a finding would.
        def hold() -> Update:
            basis = (
                effective_run(repo_run_result(state)).assignment_results
                if services.reviewing is not None
                else None
            )
            results = state.get("assignment_results", [])
            return {
                "assignment_results": list(hold_back_dependents(selected(state), results, basis))
            }

        return guarded("hold_back_dependents", state["run_id"], state["repo"].repo_id, hold)

    def record_repo(state: RepoState) -> Update:
        repo_id = state["repo"].repo_id

        def record() -> Update:
            services.run_records.record_repo(state["run_id"], repo_run_result(state))
            return {"recorded_repos": [repo_id]}

        return guarded(
            "record_repo",
            state["run_id"],
            repo_id,
            record,
            on_error=lambda message: {"round_errors": [f"{repo_id}: {message}"]},
        )

    def write_report(state: RepoState) -> Update:
        repo_id = state["repo"].repo_id

        def write() -> Update:
            path = services.reports.write_repo_report(
                state["run_id"],
                state["assignment_id"],
                repo_run_result(state),
                selected(state),
                state.get("partner"),
            )
            return {"report_paths": {repo_id: str(path)}}

        # A report that cannot be written is a round error; the repo keeps its status.
        return guarded(
            "write_report",
            state["run_id"],
            repo_id,
            write,
            on_error=lambda message: {"round_errors": [f"{repo_id}: {message}"]},
        )

    def update_report(state: RepoState) -> Update:
        repo_id = state["repo"].repo_id
        outcomes = state.get("fix_outcomes", [])

        def write() -> Update:
            path = services.reports.write_repo_report(
                state["run_id"],
                state["assignment_id"],
                repo_run_result(state),
                selected(state),
                state.get("partner"),
                outcomes[-1] if outcomes else None,
            )
            return {"report_paths": {repo_id: str(path)}}

        return guarded(
            "update_report",
            state["run_id"],
            repo_id,
            write,
            on_error=lambda message: {"round_errors": [f"{repo_id}: {message}"]},
        )

    def effective_findings(state: RepoState) -> Update:
        # From here on the state holds the effective view (the judge's work applied), so the
        # fixer and the updated report never see a candidate the judge rejected.
        repo_id = state["repo"].repo_id
        return guarded(
            "effective_findings",
            state["run_id"],
            repo_id,
            lambda: {
                "assignment_results": list(effective_run(repo_run_result(state)).assignment_results)
            },
            on_error=lambda message: {"round_errors": [f"{repo_id}: {message}"]},
        )

    def after_report(state: RepoState) -> str:
        fixable = "fetched" in state and bool(state.get("assignment_results"))
        if services.fixing is None or not fixable:
            return END
        return "fix_repo" if services.reviewing is None else "effective_findings"

    # To draw the graph (Studio), LangGraph runs these on a state that may be partial or
    # empty; then they return a fixed key. The service renders the prompt the node would
    # send; the key is a hash of it, so the key never holds the student's code.
    def review_key(state: RepoState) -> str:
        reviewing = services.reviewing
        if _partial(state, REVIEW_KEY_INPUTS):
            return _fixed_key("review_repo", DRAWING)
        results = state.get("assignment_results", [])
        if (
            reviewing is None
            or "fetched" not in state
            or state.get("errors")
            or not reviewing.pending(selected(state), results)
        ):
            return _fixed_key("review_repo", NOTHING_TO_ASK)
        try:
            return reviewing.cache_key(selected(state), results, state["fetched"].working_copy)
        except HwCheckerError as error:
            return _fixed_key("review_repo", UNRENDERABLE, state["repo"].repo_id, str(error))

    def judge_key(state: RepoState) -> str:
        judging = services.judging
        candidates = state.get("validated_findings", [])
        if _partial(state, JUDGE_KEY_INPUTS):
            return _fixed_key("judge_findings", DRAWING)
        if judging is None or not candidates or "fetched" not in state:
            return _fixed_key("judge_findings", NOTHING_TO_ASK)
        try:
            return judging.cache_key(
                selected(state),
                state.get("assignment_results", []),
                state["fetched"].working_copy,
                candidates,
            )
        except HwCheckerError as error:
            return _fixed_key("judge_findings", UNRENDERABLE, state["repo"].repo_id, str(error))

    def policy(
        key_func: Callable[[RepoState], str],
    ) -> CachePolicy[Callable[[RepoState], str]] | None:
        return CachePolicy(key_func=key_func) if rails_cache is not None else None

    builder = StateGraph(RepoState, input_schema=RepoInput, output_schema=RepoOutput)
    builder.add_node("fetch_repo", fetch_repo)
    builder.add_node("build_and_run", build_and_run)
    builder.add_node("hold_back_dependents", hold_back)
    builder.add_node("record_repo", record_repo)
    builder.add_node("write_report", write_report)
    builder.add_edge(START, "fetch_repo")
    builder.add_conditional_edges("fetch_repo", _after_fetch, ["build_and_run", "record_repo"])
    node_names = [assignment_node_name(assignment.id) for assignment in assignments]
    for assignment, node_name in zip(assignments, node_names, strict=True):
        builder.add_node(node_name, build_assignment_graph(assignment, services))
        builder.add_edge("build_and_run", node_name)
    if services.reviewing is None:
        builder.add_edge(node_names or "build_and_run", "hold_back_dependents")
    else:
        judge_attempts = _judge_attempts(services)
        builder.add_node(
            "review_repo",
            review_repo,
            retry_policy=RetryPolicy(
                max_attempts=services.reviewing.reply_attempts,
                retry_on=lambda error: isinstance(error, LLMOutputError),
            ),
            cache_policy=policy(review_key),
        )
        builder.add_node("validate_findings", validate_findings)
        builder.add_node(
            "judge_findings",
            judge_findings,
            retry_policy=RetryPolicy(
                max_attempts=judge_attempts,
                retry_on=lambda error: isinstance(error, LLMOutputError),
            ),
            cache_policy=policy(judge_key),
        )
        builder.add_node("merge_findings", merge_findings)
        builder.add_edge(node_names or "build_and_run", "review_repo")
        builder.add_edge("review_repo", "validate_findings")
        builder.add_edge("validate_findings", "judge_findings")
        builder.add_edge("judge_findings", "merge_findings")
        builder.add_edge("merge_findings", "hold_back_dependents")
    builder.add_edge("hold_back_dependents", "record_repo")
    builder.add_edge("record_repo", "write_report")
    if services.fixing is None:
        builder.add_edge("write_report", END)
    else:
        builder.add_node("fix_repo", build_fix_graph(assignments, services.fixing, cache))
        builder.add_node("update_report", update_report)
        if services.reviewing is None:
            builder.add_conditional_edges("write_report", after_report, ["fix_repo", END])
        else:
            builder.add_node("effective_findings", effective_findings)
            builder.add_conditional_edges("write_report", after_report, ["effective_findings", END])
            builder.add_edge("effective_findings", "fix_repo")
        builder.add_edge("fix_repo", "update_report")
        builder.add_edge("update_report", END)
    reply_cache = (
        SuccessOnlyCache(rails_cache, RAILS_FAILURE_CHANNELS)
        if rails_cache is not None and services.reviewing is not None
        else None
    )
    return builder.compile(cache=reply_cache, name="check_repo")


def _judge_attempts(services: GraphServices) -> int:
    """The judge's reply attempts; the rails need the validation service and the judge too."""
    if services.validating is None or services.judging is None:
        raise ConfigurationError(
            "The judge rails need a validation service and a judge along with the reviewer."
        )
    return services.judging.reply_attempts


def _partial(state: RepoState, inputs: tuple[str, ...]) -> bool:
    """Whether `state` lacks one of the keys a cache key is computed from."""
    return any(name not in state for name in inputs)


def _fixed_key(*parts: str) -> str:
    """A cache key that does not depend on the prompt: the SHA-256 of the parts."""
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _after_fetch(state: RepoState) -> str:
    return "build_and_run" if "fetched" in state else "record_repo"


def repo_run_result(state: RepoState) -> RepoRunResult:
    """The repo's result from its state; failed when it was not fetched or had an error.

    Assignment results are ordered like the round's selection.
    """
    fetched = state.get("fetched")
    errors = state.get("errors", [])
    order = {assignment_id: i for i, assignment_id in enumerate(state["selected_assignment_ids"])}
    results = sorted(
        state.get("assignment_results", []),
        key=lambda result: order.get(result.assignment_id, len(order)),
    )
    return RepoRunResult(
        repo_run_id=f"{state['run_id']}/{state['repo'].repo_id}",
        repo=state["repo"],
        commit_sha=fetched.commit_sha if fetched else None,
        checked_commit=fetched.checked if fetched else None,
        status=RepoRunStatus.DONE if fetched and not errors else RepoRunStatus.FAILED,
        execution=state.get("execution"),
        assignment_results=tuple(results),
        judged_findings=tuple(state.get("judged_findings", [])),
        errors=tuple(errors),
    )
