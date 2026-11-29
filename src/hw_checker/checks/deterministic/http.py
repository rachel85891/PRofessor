"""Evaluator for `http` requirements: one finding per requirement for failed probes."""

from collections.abc import Callable
from dataclasses import dataclass

from hw_checker.checks.deterministic.environment import (
    build_failed,
    not_probed,
    prepare_failed,
    probe_failed_with_paths,
    run_failed,
)
from hw_checker.checks.deterministic.findings import deterministic_finding
from hw_checker.checks.deterministic.messages import (
    BODY_REJECTED_DETAIL,
    HTTP_PROBES_FAILED,
    HTTP_PROBES_WRONG_ANSWER,
    PROBE_MISSING_VALUES,
    PROBE_NO_ANSWER,
    PROBE_PLAIN_VALUES_LIST,
    PROBE_WRONG_SHAPE,
    PROBE_WRONG_STATUS,
    SHAPE_NAMES,
    STATUS_SEPARATOR,
    Localized,
)
from hw_checker.domain import (
    CheckInput,
    ExecutionResult,
    ExpectedJson,
    Finding,
    NotEvaluatedOutcome,
    NotEvaluatedReason,
    ProbeResult,
    ResponseEvidence,
    ResponseShape,
    RouteResolution,
    StepStatus,
    schema_blocks_probes,
    schema_detail,
)

UNJUDGEABLE_WHEN_NOT_SUCCESS = frozenset({ResponseShape.NOT_JSON, ResponseShape.EMPTY})
ERROR_STATUS_MIN = 400
"""A failed request with a status from here on (4xx, 5xx) keeps its response as evidence."""
SERVER_ERROR_MIN = 500
"""A 5xx answer: with a Windows path in the run log, it may be the container's fault."""


@dataclass(frozen=True)
class _Failure:
    """Why one probe failed: the message line and the facts behind its finding id."""

    line: Localized
    fact: str
    content: bool


def evaluate_http(
    check_input: CheckInput,
) -> tuple[Finding, ...] | NotEvaluatedReason | NotEvaluatedOutcome:
    """Return one finding naming every failed probe of the requirement.

    Only a successful run is judged, so a build failure never cascades into HTTP findings.
    A probe passes when its status is in the probe's `allowed_statuses` and its response
    holds what the probe expects (`expect_json`, `expect_values`). A response whose content
    cannot be judged (cut at the size limit, an empty list where objects are expected, or no
    JSON body on a non-success answer) passes the content part; it is never a finding.
    When a hard-coded path could not be adapted to the container, an unhealthy run or a
    failing probe may be our environment's fault, so it is not evaluated instead. A probe
    that was not sent because none of its paths is declared in the code makes the whole
    requirement not evaluated (`route_not_found`): the route may just be named differently.
    A request that failed with a 5xx while the run log names a path written with Windows
    folder separators is not evaluated (`windows_path`): it likely works on Windows, so it is
    not held against the student; neither is a probe left unsent because it needed a value
    from such a request. While the run log shows the app could not connect to its database
    (likely a server on the student's own computer), any failing request is not evaluated
    (`database_unavailable`), whatever its answer: a 5xx, no answer, or a wrong status from
    code that catches the error. No failing answer from such a run tells what the code does.
    The same holds for a probe left unsent because its capturing probe failed, and when the
    app did not start. A passing request still passes.
    The same holds when the checker could not create the tables of the student's model (the
    run's `schema_state` is `failed` or `unknown`): every probe touches them, so a failing
    one is not evaluated (`database_unavailable`, the detail naming the schema state and the
    exception's type, never its message). `no_context`, `created`, `migrated` and
    `not_attempted` change nothing.
    A failing probe whose body did not fit the student's model (a field matched no property
    or could not be converted) is not evaluated either (`body_mismatch`): the request, not
    the student's code, may be what failed. So is one the app answered with a 400 saying
    the body as a whole could not be converted to the action's parameter type (a JSON
    string where the action takes an object); the detail names that type when the error
    does. A probe that was not sent because an earlier probe failed to capture a value it
    needs gives `dependency_failed`: the earlier probe is judged on its own, so the failure
    is never counted twice.
    Every `environment_issue` comes with a detail: which step failed, the paths that could
    not be adapted and why, or why the requirement was not probed.
    """
    execution = check_input.execution
    if execution is None:
        return NotEvaluatedReason.NO_EXECUTION
    if execution.prepare_status is StepStatus.FAILED:
        return prepare_failed(execution)
    if execution.build_status is StepStatus.FAILED:
        kind = execution.failure_kind
        if kind is not None and kind.is_student_issue:
            return NotEvaluatedReason.BUILD_FAILED
        return build_failed(execution)  # a build timeout or environment problem
    if execution.run_status is not StepStatus.SUCCEEDED:
        if execution.has_unresolved_paths:
            return run_failed(execution)
        if execution.unreachable_databases:
            return NotEvaluatedReason.DATABASE_UNAVAILABLE
        return NotEvaluatedReason.RUN_NOT_HEALTHY
    results = [
        result
        for result in execution.probe_results
        if result.requirement_id == check_input.requirement.id
        and result.assignment_id == check_input.assignment.id
    ]
    if not results:
        return not_probed(execution)  # the runner did not probe this requirement
    if any(result.route_resolution is RouteResolution.ROUTE_NOT_FOUND for result in results):
        return NotEvaluatedReason.ROUTE_NOT_FOUND
    if any(result.route_resolution is RouteResolution.DEPENDENCY_MISSING for result in results):
        if execution.windows_paths and _needs_a_failed_capture(execution, results, _server_error):
            return NotEvaluatedReason.WINDOWS_PATH
        if _database_to_blame(execution) and _needs_a_failed_capture(execution, results, _failed):
            return _database_unavailable(execution)
        return NotEvaluatedReason.DEPENDENCY_FAILED
    failures = [(result, failure) for result in results if (failure := _failure(result))]
    if not failures:
        return ()
    if any(result.body_mismatched for result, _ in failures):
        return _body_mismatch([result for result, _ in failures])
    if execution.has_unresolved_paths:
        return probe_failed_with_paths(execution)  # a path the run could not adapt
    if execution.windows_paths and any(_server_error(result) for result, _ in failures):
        return NotEvaluatedReason.WINDOWS_PATH
    if _database_to_blame(execution):
        return _database_unavailable(execution)  # no failing answer can be judged
    lines = [failure.line for _, failure in failures]
    probes = Localized(
        he="\n".join(line.he for line in lines), en="\n".join(line.en for line in lines)
    )
    header = (
        HTTP_PROBES_WRONG_ANSWER
        if any(failure.content for _, failure in failures)
        else HTTP_PROBES_FAILED
    )
    facts = tuple(failure.fact for _, failure in failures)
    responses = tuple(
        evidence for result, _ in failures if (evidence := _response(result)) is not None
    )
    return (
        deterministic_finding(
            check_input, header.render(probes=probes), facts, responses=responses
        ),
    )


def _database_to_blame(execution: ExecutionResult) -> bool:
    """True when a failing probe says nothing about the student's code: the app could not
    connect to its database, or the checker could not create the tables of the model."""
    return bool(execution.unreachable_databases) or schema_blocks_probes(execution.database_use)


def _database_unavailable(execution: ExecutionResult) -> NotEvaluatedReason | NotEvaluatedOutcome:
    """`database_unavailable`; when only the schema step failed, with its state and the
    exception's type as the detail (an unreachable database is named by the service)."""
    use = execution.database_use
    if execution.unreachable_databases or use is None:
        return NotEvaluatedReason.DATABASE_UNAVAILABLE
    return NotEvaluatedOutcome(
        reason=NotEvaluatedReason.DATABASE_UNAVAILABLE, detail=schema_detail(use)
    )


def _body_mismatch(failed: list[ProbeResult]) -> NotEvaluatedReason | NotEvaluatedOutcome:
    """`body_mismatch`, naming the type a body did not fit when the app's error named it."""
    types = sorted({result.rejected_type for result in failed if result.rejected_type})
    if not types:
        return NotEvaluatedReason.BODY_MISMATCH
    return NotEvaluatedOutcome(
        reason=NotEvaluatedReason.BODY_MISMATCH,
        detail=BODY_REJECTED_DETAIL.format(types=", ".join(f"`{name}`" for name in types)),
    )


def _server_error(result: ProbeResult) -> bool:
    return result.actual_status is not None and result.actual_status >= SERVER_ERROR_MIN


def _failed(result: ProbeResult) -> bool:
    return _failure(result) is not None


def _needs_a_failed_capture(
    execution: ExecutionResult,
    results: list[ProbeResult],
    failed: Callable[[ProbeResult], bool],
) -> bool:
    """True when a probe was not sent for want of a value whose capturing probe `failed`."""
    needed = {
        name
        for result in results
        if result.route_resolution is RouteResolution.DEPENDENCY_MISSING
        for name in result.probe.variables_used
    }
    return any(
        result.probe.capture is not None and result.probe.capture.name in needed and failed(result)
        for result in execution.probe_results
    )


def _response(result: ProbeResult) -> ResponseEvidence | None:
    """The app's answer to a request that failed with a 4xx or 5xx status."""
    status = result.actual_status
    if status is None or status < ERROR_STATUS_MIN:
        return None
    return ResponseEvidence(
        method=result.probe.method,
        path=result.sent_path or result.probe.path,
        status=status,
        body=result.response_excerpt,
    )


def _failure(result: ProbeResult) -> _Failure | None:
    """Why `result` failed: a wrong status first, then wrong content; None when it passed."""
    probe = result.probe
    if not result.passed:
        fact = f"{probe.method.value} {probe.path} {result.actual_status or 'none'}"
        return _Failure(_describe(result), fact, content=False)
    shape = result.response_shape
    if shape is None or shape is ResponseShape.CUT:
        return None
    status = result.actual_status or 0
    if shape in UNJUDGEABLE_WHEN_NOT_SUCCESS and not 200 <= status < 300:
        return None
    fields = {"method": probe.method.value, "path": probe.path}
    head = f"{probe.method.value} {probe.path}"
    expected = probe.expect_json
    if expected is ExpectedJson.ARRAY_OF_OBJECTS and shape is ResponseShape.ARRAY_OF_SCALARS:
        return _Failure(PROBE_PLAIN_VALUES_LIST.render(**fields), f"{head} shape {shape}", True)
    if expected is not None and not _shape_fits(expected, shape):
        line = PROBE_WRONG_SHAPE.render(
            **fields, expected=SHAPE_NAMES[expected.value], actual=SHAPE_NAMES[shape.value]
        )
        return _Failure(line, f"{head} shape {shape}", True)
    if result.missing_values:
        values = ", ".join(f'"{value}"' for value in result.missing_values)
        line = PROBE_MISSING_VALUES.render(**fields, values=values)
        return _Failure(line, f"{head} missing {'|'.join(result.missing_values)}", True)
    return None


def _shape_fits(expected: ExpectedJson, shape: ResponseShape) -> bool:
    if expected is ExpectedJson.OBJECT:
        return shape is ResponseShape.OBJECT
    # An empty list cannot show whether its items would be objects.
    return shape in (ResponseShape.ARRAY_OF_OBJECTS, ResponseShape.EMPTY_ARRAY)


def _describe(result: ProbeResult) -> Localized:
    probe = result.probe
    separator = STATUS_SEPARATOR.render()
    expected = Localized(
        he=separator.he.join(str(status) for status in probe.allowed_statuses),
        en=separator.en.join(str(status) for status in probe.allowed_statuses),
    )
    fields = {"method": probe.method.value, "path": probe.path, "expected": expected}
    if result.actual_status is None:
        return PROBE_NO_ANSWER.render(**fields)
    return PROBE_WRONG_STATUS.render(**fields, actual=result.actual_status)
