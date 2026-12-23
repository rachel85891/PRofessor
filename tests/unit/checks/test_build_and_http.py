from pathlib import Path

import pytest

from hw_checker.checks.deterministic.build import (
    evaluate_build,
    first_compiler_error,
    first_startup_crash,
)
from hw_checker.checks.deterministic.http import evaluate_http
from hw_checker.domain import (
    Assignment,
    BodyAdaptation,
    BodyFieldNote,
    BodyFieldOutcome,
    CheckInput,
    ExecutionResult,
    ExpectedJson,
    FailureKind,
    Finding,
    HttpMethod,
    HttpProbe,
    NotEvaluatedOutcome,
    NotEvaluatedReason,
    PathFixKind,
    PathNotRewrittenReason,
    PathRewrite,
    ProbeCapture,
    ProbeResult,
    Requirement,
    RequirementKind,
    ResponseEvidence,
    ResponseShape,
    RouteResolution,
    Severity,
    StepStatus,
)

OK, FAILED, SKIPPED = StepStatus.SUCCEEDED, StepStatus.FAILED, StepStatus.SKIPPED
BUILD_LOG = (
    "/work/src/Controllers/ProductsController.cs(3,20): error CS0103: The name 'produts' does "
    "not exist in the current context [/work/src/SampleWebApi.csproj]"
)


def probe(
    path: str, expected: int, allowed: tuple[int, ...] = (), method: HttpMethod = HttpMethod.GET
) -> HttpProbe:
    return HttpProbe(
        requirement_id="hw01-r3",
        assignment_id="hw01",
        method=method,
        path=path,
        expected_status=expected,
        allowed_statuses=allowed,
    )


GET_ALL = probe("/api/products", 200)
GET_MISSING = probe("/api/products/999", 404, (404, 204))
CREATE = probe("/api/products", 201, (201, 200), HttpMethod.POST)
BUILD_REQUIREMENT = Requirement(
    id="hw01-r2", title="Builds", severity=Severity.CRITICAL, kind=RequirementKind.BUILD
)
HTTP_REQUIREMENT = Requirement(
    id="hw01-r3",
    title="Products API answers",
    severity=Severity.MAJOR,
    kind=RequirementKind.HTTP,
    http_probes=(GET_ALL, GET_MISSING, CREATE),
)
ASSIGNMENT = Assignment(
    id="hw01", order=1, title="Products", requirements=(BUILD_REQUIREMENT, HTTP_REQUIREMENT)
)


def check_input(
    requirement: Requirement, execution: ExecutionResult | None, repo: Path = Path("repo")
) -> CheckInput:
    return CheckInput(
        repo_dir=repo, assignment=ASSIGNMENT, requirement=requirement, execution=execution
    )


def run_ok(*results: ProbeResult) -> ExecutionResult:
    return ExecutionResult(build_status=OK, run_status=OK, probe_results=results)


def result(probe_: HttpProbe, status: int | None) -> ProbeResult:
    return ProbeResult(probe=probe_, actual_status=status, passed=status in probe_.allowed_statuses)


# ---------------------------------------------------------------- build


def failure(kind: FailureKind) -> ExecutionResult:
    if kind is FailureKind.PROJECT_NOT_FOUND:
        return ExecutionResult(
            prepare_status=FAILED, build_status=SKIPPED, run_status=SKIPPED, failure_kind=kind
        )
    if kind in (FailureKind.STARTUP_FAILED, FailureKind.DB_UNREACHABLE):
        return ExecutionResult(build_status=OK, run_status=FAILED, failure_kind=kind)
    return ExecutionResult(
        build_status=FAILED, run_status=SKIPPED, failure_kind=kind, logs_excerpt=BUILD_LOG
    )


EXPECTED_BUILD = {
    FailureKind.BUILD_FAILED: "finding",
    FailureKind.STARTUP_FAILED: "finding",
    FailureKind.DB_UNREACHABLE: "pass",
    FailureKind.HARDCODED_CONNECTION_UNRESOLVED: NotEvaluatedReason.ENVIRONMENT_ISSUE,
    FailureKind.TIMEOUT: NotEvaluatedReason.ENVIRONMENT_ISSUE,
    FailureKind.ENVIRONMENT_ERROR: NotEvaluatedReason.ENVIRONMENT_ISSUE,
    FailureKind.PROJECT_NOT_FOUND: NotEvaluatedReason.ENVIRONMENT_ISSUE,
}


def test_every_failure_kind_has_an_expected_build_outcome() -> None:
    assert set(EXPECTED_BUILD) == set(FailureKind)


@pytest.mark.parametrize("kind", list(FailureKind))
def test_build_outcome_per_failure_kind(kind: FailureKind) -> None:
    outcome = evaluate_build(check_input(BUILD_REQUIREMENT, failure(kind)))

    expected = EXPECTED_BUILD[kind]
    if expected == "finding":
        assert isinstance(outcome, tuple) and len(outcome) == 1
    elif expected == "pass":
        assert outcome == ()
    else:
        assert reason_of(outcome) is expected


def test_successful_build_passes() -> None:
    assert evaluate_build(check_input(BUILD_REQUIREMENT, run_ok())) == ()


def test_build_without_execution_is_not_evaluated() -> None:
    assert evaluate_build(check_input(BUILD_REQUIREMENT, None)) is NotEvaluatedReason.NO_EXECUTION


def test_build_finding_names_the_first_compiler_error_with_evidence(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "Controllers").mkdir(parents=True)
    (repo / "Controllers" / "ProductsController.cs").write_text(
        "public class C {\n  int x;\n  public object Get() => Ok(produts);\n}\n", encoding="utf-8"
    )

    (finding,) = _findings(
        evaluate_build(check_input(BUILD_REQUIREMENT, failure(FailureKind.BUILD_FAILED), repo))
    )

    assert finding.message_en == (
        "The project does not build. First compiler error: CS0103: The name 'produts' does not "
        "exist in the current context"
    )
    assert finding.severity is Severity.CRITICAL
    assert finding.evidence is not None
    assert (finding.evidence.file_path, finding.evidence.line_start) == (
        "Controllers/ProductsController.cs",
        3,
    )
    assert finding.evidence.quote == "public object Get() => Ok(produts);"


def test_build_finding_without_a_readable_file_has_no_evidence() -> None:
    (finding,) = _findings(
        evaluate_build(check_input(BUILD_REQUIREMENT, failure(FailureKind.BUILD_FAILED)))
    )

    assert finding.evidence is None


def test_build_failure_without_a_compiler_error_uses_the_generic_message() -> None:
    execution = ExecutionResult(
        build_status=FAILED,
        run_status=SKIPPED,
        failure_kind=FailureKind.BUILD_FAILED,
        logs_excerpt="error MSB4025: The project file could not be loaded.",
    )

    (finding,) = _findings(evaluate_build(check_input(BUILD_REQUIREMENT, execution)))

    assert finding.message_en == "The project does not build. The build log has the details."


def test_compiler_error_outside_the_working_copy_is_ignored() -> None:
    assert first_compiler_error("/usr/share/dotnet/x.cs(1,1): error CS0001: boom") is None


STARTUP_LOG = (
    "info: Microsoft.Hosting.Lifetime[0]\n"
    "Unhandled exception. System.InvalidOperationException: Unable to resolve service for type "
    "'IProductService'.\n"
    "   at Microsoft.Extensions.DependencyInjection.ServiceProvider.GetService(Type t)\n"
    "   at Program.<Main>$(String[] args) in /work/src/Program.cs:line 2\n"
)


def startup_crash(log: str) -> ExecutionResult:
    return ExecutionResult(
        build_status=OK,
        run_status=FAILED,
        failure_kind=FailureKind.STARTUP_FAILED,
        logs_excerpt=log,
    )


def test_startup_crash_finding_names_the_exception_line_with_evidence(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Program.cs").write_text(
        "var app = WebApplication.Create();\napp.Services.GetRequiredService<IProductService>();\n",
        encoding="utf-8",
    )

    (finding,) = _findings(
        evaluate_build(check_input(BUILD_REQUIREMENT, startup_crash(STARTUP_LOG), repo))
    )

    assert finding.message_en == (
        "The project builds but crashes on startup. The exception: Unhandled exception. "
        "System.InvalidOperationException: Unable to resolve service for type 'IProductService'."
    )
    assert "System.InvalidOperationException" in (finding.message_he or "")
    assert finding.severity is Severity.CRITICAL
    assert finding.evidence is not None
    assert (finding.evidence.file_path, finding.evidence.line_start) == ("Program.cs", 2)
    assert finding.evidence.quote == "app.Services.GetRequiredService<IProductService>();"


def test_startup_crash_without_a_file_in_the_working_copy_has_no_evidence() -> None:
    (finding,) = _findings(
        evaluate_build(check_input(BUILD_REQUIREMENT, startup_crash(STARTUP_LOG)))
    )

    assert finding.evidence is None


def test_startup_crash_without_an_exception_line_uses_the_generic_message() -> None:
    execution = startup_crash("info: Microsoft.Hosting.Lifetime[0]\nApplication is shutting down")

    (finding,) = _findings(evaluate_build(check_input(BUILD_REQUIREMENT, execution)))

    assert finding.message_en == (
        "The project builds but crashes on startup. The run log has the details."
    )
    assert finding.evidence is None


@pytest.mark.parametrize("kind", [FailureKind.TIMEOUT, FailureKind.ENVIRONMENT_ERROR])
def test_run_timeout_or_environment_error_is_not_evaluated(kind: FailureKind) -> None:
    execution = ExecutionResult(
        build_status=OK, run_status=FAILED, failure_kind=kind, logs_excerpt=STARTUP_LOG
    )

    outcome = evaluate_build(check_input(BUILD_REQUIREMENT, execution))

    assert reason_of(outcome) is NotEvaluatedReason.ENVIRONMENT_ISSUE


def test_startup_finding_id_depends_on_the_exception_type() -> None:
    def finding_id(log: str) -> str:
        (finding,) = _findings(evaluate_build(check_input(BUILD_REQUIREMENT, startup_crash(log))))
        return finding.id

    other_type = STARTUP_LOG.replace("InvalidOperationException", "ArgumentNullException")

    assert finding_id(STARTUP_LOG) == finding_id(STARTUP_LOG)
    assert finding_id(STARTUP_LOG) != finding_id(other_type)
    assert finding_id(STARTUP_LOG) != finding_id("no exception here")


def test_startup_crash_parsing() -> None:
    crash = first_startup_crash(STARTUP_LOG)

    assert crash is not None
    assert crash.exception_type == "System.InvalidOperationException"
    assert (crash.path, crash.source_line) == ("Program.cs", 2)
    assert first_startup_crash("Unhandled exception.") == first_startup_crash(
        "x\nUnhandled exception.\n   at A.B() in /usr/lib/x.cs:line 3"
    )
    assert first_startup_crash("all good") is None


REWRITTEN = PathRewrite(
    file_path="Store.cs",
    line=4,
    kind=PathFixKind.ABSOLUTE,
    original="C:\\Projects\\Shop\\users.txt",
    rewritten="users.txt",
)
UNRESOLVED = PathRewrite(
    file_path="Store.cs",
    line=9,
    kind=PathFixKind.ABSOLUTE,
    original="C:\\Projects\\Shop\\orders.txt",
    not_rewritten_reason=PathNotRewrittenReason.NO_MATCH,
)


def with_paths(execution: ExecutionResult, *rewrites: PathRewrite) -> ExecutionResult:
    return execution.model_copy(update={"path_rewrites": rewrites})


def test_startup_crash_with_an_unresolved_path_is_not_evaluated() -> None:
    execution = with_paths(startup_crash(STARTUP_LOG), REWRITTEN, UNRESOLVED)

    outcome = evaluate_build(check_input(BUILD_REQUIREMENT, execution))

    assert reason_of(outcome) is NotEvaluatedReason.ENVIRONMENT_ISSUE


def test_startup_crash_with_an_unreachable_database_is_not_evaluated() -> None:
    execution = startup_crash(STARTUP_LOG).model_copy(
        update={"unreachable_databases": ("SQL Server",)}
    )

    outcome = evaluate_build(check_input(BUILD_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.DATABASE_UNAVAILABLE


def test_an_unadapted_path_comes_before_an_unreachable_database_at_startup() -> None:
    execution = with_paths(startup_crash(STARTUP_LOG), UNRESOLVED).model_copy(
        update={"unreachable_databases": ("SQL Server",)}
    )

    outcome = evaluate_build(check_input(BUILD_REQUIREMENT, execution))

    assert reason_of(outcome) is NotEvaluatedReason.ENVIRONMENT_ISSUE


def test_startup_crash_with_every_path_rewritten_is_a_finding() -> None:
    execution = with_paths(startup_crash(STARTUP_LOG), REWRITTEN)

    assert len(_findings(evaluate_build(check_input(BUILD_REQUIREMENT, execution)))) == 1


def test_compile_error_is_a_finding_even_with_an_unresolved_path() -> None:
    execution = with_paths(failure(FailureKind.BUILD_FAILED), UNRESOLVED)

    assert len(_findings(evaluate_build(check_input(BUILD_REQUIREMENT, execution)))) == 1


def _findings(
    outcome: tuple[Finding, ...] | NotEvaluatedReason | NotEvaluatedOutcome,
) -> tuple[Finding, ...]:
    assert isinstance(outcome, tuple)
    return outcome


# ---------------------------------------------------------------- http


def test_all_probes_passing_gives_no_finding() -> None:
    execution = run_ok(result(GET_ALL, 200), result(GET_MISSING, 404), result(CREATE, 201))

    assert evaluate_http(check_input(HTTP_REQUIREMENT, execution)) == ()


def test_allowed_alternative_status_passes() -> None:
    execution = run_ok(result(GET_ALL, 200), result(GET_MISSING, 204), result(CREATE, 200))

    assert evaluate_http(check_input(HTTP_REQUIREMENT, execution)) == ()


def test_one_failing_probe_gives_one_finding() -> None:
    execution = run_ok(result(GET_ALL, 200), result(GET_MISSING, 200), result(CREATE, 201))

    (finding,) = _findings(evaluate_http(check_input(HTTP_REQUIREMENT, execution)))

    assert finding.message_en == (
        "HTTP requests that did not return the expected status:\n"
        "GET /api/products/999: expected 404 or 204, got 200"
    )
    assert "GET /api/products/999: צפוי 404 או 204, התקבל 200" in (finding.message_he or "")
    assert finding.evidence is None


def test_two_failing_probes_give_a_single_finding_naming_both() -> None:
    execution = run_ok(result(GET_ALL, 500), result(GET_MISSING, 404), result(CREATE, None))

    (finding,) = _findings(evaluate_http(check_input(HTTP_REQUIREMENT, execution)))

    assert finding.message_en.splitlines()[1:] == [
        "GET /api/products: expected 200, got 500",
        "POST /api/products: expected 201 or 200, no answer",
    ]


@pytest.mark.parametrize(
    ("execution", "reason"),
    [
        (None, NotEvaluatedReason.NO_EXECUTION),
        (failure(FailureKind.BUILD_FAILED), NotEvaluatedReason.BUILD_FAILED),
        (failure(FailureKind.TIMEOUT), NotEvaluatedReason.ENVIRONMENT_ISSUE),
        (failure(FailureKind.ENVIRONMENT_ERROR), NotEvaluatedReason.ENVIRONMENT_ISSUE),
        (failure(FailureKind.STARTUP_FAILED), NotEvaluatedReason.RUN_NOT_HEALTHY),
        (failure(FailureKind.PROJECT_NOT_FOUND), NotEvaluatedReason.ENVIRONMENT_ISSUE),
        (run_ok(), NotEvaluatedReason.ENVIRONMENT_ISSUE),
    ],
)
def test_http_requirement_not_evaluated_without_a_healthy_run(
    execution: ExecutionResult | None, reason: NotEvaluatedReason
) -> None:
    assert reason_of(evaluate_http(check_input(HTTP_REQUIREMENT, execution))) is reason


def test_failing_probe_with_an_unresolved_path_is_not_evaluated() -> None:
    execution = with_paths(
        run_ok(result(GET_ALL, 500), result(GET_MISSING, 404), result(CREATE, 201)),
        REWRITTEN,
        UNRESOLVED,
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert reason_of(outcome) is NotEvaluatedReason.ENVIRONMENT_ISSUE


def test_passing_probes_with_an_unresolved_path_still_pass() -> None:
    execution = with_paths(
        run_ok(result(GET_ALL, 200), result(GET_MISSING, 404), result(CREATE, 201)), UNRESOLVED
    )

    assert evaluate_http(check_input(HTTP_REQUIREMENT, execution)) == ()


def test_unhealthy_run_with_an_unresolved_path_is_an_environment_issue() -> None:
    execution = with_paths(failure(FailureKind.STARTUP_FAILED), UNRESOLVED)

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert reason_of(outcome) is NotEvaluatedReason.ENVIRONMENT_ISSUE


def test_failing_probe_with_every_path_rewritten_is_a_finding() -> None:
    execution = with_paths(
        run_ok(result(GET_ALL, 500), result(GET_MISSING, 404), result(CREATE, 201)), REWRITTEN
    )

    assert len(_findings(evaluate_http(check_input(HTTP_REQUIREMENT, execution)))) == 1


def not_sent(probe_: HttpProbe) -> ProbeResult:
    return ProbeResult(probe=probe_, passed=False, route_resolution=RouteResolution.ROUTE_NOT_FOUND)


def test_probe_with_no_declared_route_makes_the_requirement_not_evaluated() -> None:
    execution = run_ok(result(GET_ALL, 500), result(GET_MISSING, 404), not_sent(CREATE))

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.ROUTE_NOT_FOUND


def test_resolved_probes_are_evaluated_as_before() -> None:
    def resolved(probe_: HttpProbe, status: int) -> ProbeResult:
        return ProbeResult(
            probe=probe_,
            actual_status=status,
            passed=status in probe_.allowed_statuses,
            sent_path=probe_.path,
            route_resolution=RouteResolution.RESOLVED,
        )

    passing = run_ok(resolved(GET_ALL, 200), resolved(GET_MISSING, 404), resolved(CREATE, 201))
    failing = run_ok(resolved(GET_ALL, 200), resolved(GET_MISSING, 404), resolved(CREATE, 500))

    assert evaluate_http(check_input(HTTP_REQUIREMENT, passing)) == ()
    assert len(_findings(evaluate_http(check_input(HTTP_REQUIREMENT, failing)))) == 1


def with_body(probe_: HttpProbe, status: int, *outcomes: BodyFieldOutcome) -> ProbeResult:
    notes = tuple(BodyFieldNote(field=f"f{i}", outcome=o) for i, o in enumerate(outcomes))
    return ProbeResult(
        probe=probe_,
        actual_status=status,
        passed=status in probe_.allowed_statuses,
        sent_path=probe_.path,
        route_resolution=RouteResolution.RESOLVED,
        sent_body="{}",
        body_adaptation=BodyAdaptation(adapted=True, model="User", notes=notes),
    )


@pytest.mark.parametrize("outcome", [BodyFieldOutcome.UNMATCHED, BodyFieldOutcome.NOT_CONVERTIBLE])
def test_failing_probe_with_a_mismatched_body_is_not_evaluated(
    outcome: BodyFieldOutcome,
) -> None:
    execution = run_ok(
        result(GET_ALL, 200),
        result(GET_MISSING, 404),
        with_body(CREATE, 400, BodyFieldOutcome.MATCHED, outcome),
    )

    assert evaluate_http(check_input(HTTP_REQUIREMENT, execution)) is (
        NotEvaluatedReason.BODY_MISMATCH
    )


def test_failing_probe_with_a_matched_or_filled_body_is_a_finding() -> None:
    execution = run_ok(
        result(GET_ALL, 200),
        result(GET_MISSING, 404),
        with_body(CREATE, 500, BodyFieldOutcome.MATCHED, BodyFieldOutcome.FILLED),
    )

    assert len(_findings(evaluate_http(check_input(HTTP_REQUIREMENT, execution)))) == 1


def test_passing_probe_with_a_mismatched_body_still_passes() -> None:
    execution = run_ok(
        result(GET_ALL, 200),
        result(GET_MISSING, 404),
        with_body(CREATE, 201, BodyFieldOutcome.UNMATCHED),
    )

    assert evaluate_http(check_input(HTTP_REQUIREMENT, execution)) == ()


def rejected(probe_: HttpProbe, status: int, type_name: str | None) -> ProbeResult:
    return ProbeResult(
        probe=probe_,
        actual_status=status,
        passed=status in probe_.allowed_statuses,
        sent_path=probe_.path,
        route_resolution=RouteResolution.RESOLVED,
        sent_body='"Desk"',
        body_adaptation=BodyAdaptation(adapted=False, reason="the action takes no model"),
        body_rejected=True,
        rejected_type=type_name,
    )


def test_a_body_the_app_could_not_convert_at_all_is_a_body_mismatch_naming_the_type() -> None:
    execution = run_ok(
        result(GET_ALL, 200), result(GET_MISSING, 404), rejected(CREATE, 400, "Product")
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert isinstance(outcome, NotEvaluatedOutcome)
    assert outcome.reason is NotEvaluatedReason.BODY_MISMATCH
    assert outcome.detail == "the app could not convert the request body as a whole to `Product`"


def test_a_rejected_body_without_a_named_type_is_a_plain_body_mismatch() -> None:
    execution = run_ok(result(GET_ALL, 200), result(GET_MISSING, 404), rejected(CREATE, 400, None))

    assert evaluate_http(check_input(HTTP_REQUIREMENT, execution)) is (
        NotEvaluatedReason.BODY_MISMATCH
    )


def test_a_passing_probe_marked_rejected_still_passes() -> None:
    execution = run_ok(result(GET_ALL, 200), result(GET_MISSING, 404), rejected(CREATE, 201, None))

    assert evaluate_http(check_input(HTTP_REQUIREMENT, execution)) == ()


def test_a_400_without_a_whole_body_rejection_stays_a_finding() -> None:
    execution = run_ok(
        result(GET_ALL, 200),
        result(GET_MISSING, 404),
        with_body(CREATE, 400, BodyFieldOutcome.MATCHED),
    )

    assert len(_findings(evaluate_http(check_input(HTTP_REQUIREMENT, execution)))) == 1


def test_probe_with_a_missing_dependency_makes_the_requirement_not_evaluated() -> None:
    dependent = ProbeResult(
        probe=GET_MISSING, passed=False, route_resolution=RouteResolution.DEPENDENCY_MISSING
    )
    execution = run_ok(result(GET_ALL, 500), dependent, result(CREATE, 500))

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.DEPENDENCY_FAILED


def test_probes_of_other_requirements_are_ignored() -> None:
    other = HttpProbe(
        requirement_id="hw01-r9",
        assignment_id="hw01",
        method=HttpMethod.GET,
        path="/x",
        expected_status=200,
    )
    execution = run_ok(result(GET_ALL, 200), result(other, 500))

    assert evaluate_http(check_input(HTTP_REQUIREMENT, execution)) == ()


def test_http_finding_id_is_stable_and_depends_on_the_failure() -> None:
    first = run_ok(result(GET_ALL, 500))
    other = run_ok(result(GET_ALL, 404))

    a = _findings(evaluate_http(check_input(HTTP_REQUIREMENT, first)))[0].id
    b = _findings(evaluate_http(check_input(HTTP_REQUIREMENT, first)))[0].id
    c = _findings(evaluate_http(check_input(HTTP_REQUIREMENT, other)))[0].id

    assert a == b != c


# ---------------------------------------------------------------- response content

LIST = probe("/api/users", 200)
LIST_OF_OBJECTS = LIST.model_copy(update={"expect_json": ExpectedJson.ARRAY_OF_OBJECTS})
READ = probe("/api/users/3", 200).model_copy(
    update={"expect_json": ExpectedJson.OBJECT, "expect_values": ("probe.user@example.com",)}
)
CONTENT_REQUIREMENT = Requirement(
    id="hw01-r3",
    title="Users API content",
    severity=Severity.MAJOR,
    kind=RequirementKind.HTTP,
    http_probes=(LIST_OF_OBJECTS, READ),
)


def answered(
    probe_: HttpProbe,
    status: int,
    shape: ResponseShape | None,
    missing: tuple[str, ...] = (),
) -> ProbeResult:
    return ProbeResult(
        probe=probe_,
        actual_status=status,
        passed=status in probe_.allowed_statuses,
        response_shape=shape,
        missing_values=missing,
    )


def content_outcome(
    *results: ProbeResult,
) -> tuple[Finding, ...] | NotEvaluatedReason | NotEvaluatedOutcome:
    return evaluate_http(
        CheckInput(
            repo_dir=Path("repo"),
            assignment=Assignment(
                id="hw01", order=1, title="Users", requirements=(CONTENT_REQUIREMENT,)
            ),
            requirement=CONTENT_REQUIREMENT,
            execution=run_ok(*results),
        )
    )


def test_content_that_fits_passes() -> None:
    assert (
        content_outcome(
            answered(LIST_OF_OBJECTS, 200, ResponseShape.ARRAY_OF_OBJECTS),
            answered(READ, 200, ResponseShape.OBJECT),
        )
        == ()
    )


def test_a_list_of_plain_values_is_named_as_template_code() -> None:
    (finding,) = _findings(
        content_outcome(
            answered(LIST_OF_OBJECTS, 200, ResponseShape.ARRAY_OF_SCALARS),
            answered(READ, 200, ResponseShape.OBJECT),
        )
    )

    assert finding.message_en == (
        "HTTP requests that did not return the expected answer:\n"
        "GET /api/users: the list returns plain values (such as text) instead of objects; "
        "this is probably still the project template's code"
    )
    assert "תבנית הפרויקט" in (finding.message_he or "")


@pytest.mark.parametrize(
    ("list_shape", "read_shape", "line"),
    [
        (
            ResponseShape.OBJECT,
            ResponseShape.OBJECT,
            "GET /api/users: expected a list of objects in JSON, got an object",
        ),
        (
            ResponseShape.ARRAY_OF_OBJECTS,
            ResponseShape.SCALAR,
            "GET /api/users/3: expected an object in JSON, got a single value",
        ),
        (
            ResponseShape.ARRAY_OF_OBJECTS,
            ResponseShape.NOT_JSON,
            "GET /api/users/3: expected an object in JSON, got a response that is not JSON",
        ),
        (
            ResponseShape.ARRAY_OF_OBJECTS,
            ResponseShape.EMPTY,
            "GET /api/users/3: expected an object in JSON, got an empty response",
        ),
    ],
)
def test_a_wrong_shape_is_a_finding(
    list_shape: ResponseShape, read_shape: ResponseShape, line: str
) -> None:
    (finding,) = _findings(
        content_outcome(answered(LIST_OF_OBJECTS, 200, list_shape), answered(READ, 200, read_shape))
    )

    assert finding.message_en.endswith(line)


def test_missing_values_are_named() -> None:
    (finding,) = _findings(
        content_outcome(
            answered(LIST_OF_OBJECTS, 200, ResponseShape.ARRAY_OF_OBJECTS),
            answered(READ, 200, ResponseShape.OBJECT, ("probe.user@example.com",)),
        )
    )

    assert finding.message_en.endswith(
        'GET /api/users/3: the response does not contain "probe.user@example.com"'
    )
    assert '"probe.user@example.com"' in (finding.message_he or "")


@pytest.mark.parametrize(
    ("list_result", "read_result"),
    [
        (
            answered(LIST_OF_OBJECTS, 200, ResponseShape.CUT),
            answered(READ, 200, ResponseShape.CUT, ()),
        ),
        (
            answered(LIST_OF_OBJECTS, 200, ResponseShape.EMPTY_ARRAY),
            answered(READ, 200, ResponseShape.OBJECT),
        ),
    ],
)
def test_content_that_cannot_be_judged_passes(
    list_result: ProbeResult, read_result: ProbeResult
) -> None:
    assert content_outcome(list_result, read_result) == ()


def test_no_json_body_on_an_allowed_non_success_answer_passes() -> None:
    missing = probe("/api/users/99999", 404, (404, 204)).model_copy(
        update={"expect_json": ExpectedJson.OBJECT, "expect_values": ("x",)}
    )
    requirement = CONTENT_REQUIREMENT.model_copy(update={"http_probes": (missing,)})

    outcome = evaluate_http(
        CheckInput(
            repo_dir=Path("repo"),
            assignment=Assignment(id="hw01", order=1, title="Users", requirements=(requirement,)),
            requirement=requirement,
            execution=run_ok(answered(missing, 404, ResponseShape.EMPTY, ("x",))),
        )
    )

    assert outcome == ()


def test_a_wrong_status_is_reported_before_content() -> None:
    (finding,) = _findings(
        content_outcome(
            answered(LIST_OF_OBJECTS, 500, ResponseShape.ARRAY_OF_SCALARS),
            answered(READ, 200, ResponseShape.OBJECT, ("probe.user@example.com",)),
        )
    )

    assert finding.message_en == (
        "HTTP requests that did not return the expected answer:\n"
        "GET /api/users: expected 200, got 500\n"
        'GET /api/users/3: the response does not contain "probe.user@example.com"'
    )


def test_status_only_failures_keep_their_message_and_id() -> None:
    before = _findings(
        content_outcome(
            answered(LIST_OF_OBJECTS, 500, None), answered(READ, 200, ResponseShape.OBJECT)
        )
    )
    plain = CONTENT_REQUIREMENT.model_copy(
        update={"http_probes": (LIST, probe("/api/users/3", 200))}
    )
    without_expectations = evaluate_http(
        CheckInput(
            repo_dir=Path("repo"),
            assignment=Assignment(id="hw01", order=1, title="Users", requirements=(plain,)),
            requirement=plain,
            execution=run_ok(
                answered(LIST, 500, None), answered(probe("/api/users/3", 200), 200, None)
            ),
        )
    )

    (finding,) = before
    assert finding.message_en.startswith("HTTP requests that did not return the expected status")
    assert finding.id == _findings(without_expectations)[0].id


def test_content_finding_ids_follow_the_failure() -> None:
    def finding_id(*results: ProbeResult) -> str:
        return _findings(content_outcome(*results))[0].id

    plain = answered(LIST_OF_OBJECTS, 200, ResponseShape.ARRAY_OF_SCALARS)
    read_ok = answered(READ, 200, ResponseShape.OBJECT)
    missing = answered(READ, 200, ResponseShape.OBJECT, ("probe.user@example.com",))
    good_list = answered(LIST_OF_OBJECTS, 200, ResponseShape.ARRAY_OF_OBJECTS)

    assert finding_id(plain, read_ok) == finding_id(plain, read_ok)
    assert finding_id(plain, read_ok) != finding_id(good_list, missing)


def test_every_judged_shape_has_a_name_in_both_languages() -> None:
    from hw_checker.checks.deterministic.messages import SHAPE_NAMES

    assert set(SHAPE_NAMES) == {shape.value for shape in ResponseShape} - {"cut"}


# ---------------------------------------------------------------- response evidence

VALIDATION_ERROR = (
    '{"title":"One or more validation errors occurred.","errors":{"Name":["required"]}}'
)


def test_a_failed_request_keeps_the_start_of_the_response_as_evidence() -> None:
    failed = result(CREATE, 400).model_copy(
        update={"sent_path": "/api/products", "response_excerpt": VALIDATION_ERROR}
    )
    passed = result(GET_ALL, 200).model_copy(update={"response_excerpt": "[]"})

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, run_ok(passed, failed)))
    assert isinstance(outcome, tuple)
    [finding] = outcome

    assert finding.responses == (
        ResponseEvidence(
            method=HttpMethod.POST, path="/api/products", status=400, body=VALIDATION_ERROR
        ),
    )


def test_only_4xx_and_5xx_answers_are_kept_as_response_evidence() -> None:
    no_answer = result(CREATE, None)
    redirect = result(GET_ALL, 302).model_copy(update={"response_excerpt": "moved"})
    crashed = result(GET_MISSING, 500)

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, run_ok(redirect, no_answer, crashed)))
    assert isinstance(outcome, tuple)
    [finding] = outcome

    assert [(r.status, r.body) for r in finding.responses] == [(500, "")]


def test_an_unadapted_hard_coded_path_stays_an_environment_issue_before_a_windows_path() -> None:
    crashed = result(GET_MISSING, 500)
    execution = run_ok(crashed).model_copy(
        update={
            "path_rewrites": (UNRESOLVED,),
            "windows_paths": ("/app/C:\\Projects\\Shop\\orders.txt",),
        }
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert reason_of(outcome) is NotEvaluatedReason.ENVIRONMENT_ISSUE


def test_a_server_error_with_a_windows_path_in_the_log_is_not_evaluated() -> None:
    execution = run_ok(result(GET_MISSING, 500)).model_copy(
        update={"windows_paths": ("/app/..\\data\\users.txt",)}
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.WINDOWS_PATH


SQL_SERVER = ("SQL Server",)


def test_a_server_error_with_an_unreachable_database_in_the_log_is_not_evaluated() -> None:
    execution = run_ok(result(GET_MISSING, 500)).model_copy(
        update={"unreachable_databases": SQL_SERVER}
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.DATABASE_UNAVAILABLE


def test_a_server_error_without_a_database_failure_in_the_log_is_a_finding() -> None:
    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, run_ok(result(GET_MISSING, 500))))

    assert isinstance(outcome, tuple) and len(outcome) == 1


# Any failure next to an unreachable database: no answer, a wrong 2xx, a client error.
ANY_FAILURE = [
    pytest.param(result(CREATE, None), id="no-answer"),
    pytest.param(result(GET_MISSING, 200), id="wrong-2xx"),
    pytest.param(result(GET_MISSING, 400), id="client-error"),
    pytest.param(result(GET_MISSING, 500), id="server-error"),
]


@pytest.mark.parametrize("failed", ANY_FAILURE)
def test_any_failure_next_to_an_unreachable_database_is_not_evaluated(
    failed: ProbeResult,
) -> None:
    execution = run_ok(result(GET_ALL, 200), failed).model_copy(
        update={"unreachable_databases": SQL_SERVER}
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.DATABASE_UNAVAILABLE


@pytest.mark.parametrize("failed", ANY_FAILURE)
def test_any_failure_without_a_database_failure_in_the_log_is_a_finding(
    failed: ProbeResult,
) -> None:
    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, run_ok(result(GET_ALL, 200), failed)))

    assert isinstance(outcome, tuple) and len(outcome) == 1


def test_passing_probes_next_to_an_unreachable_database_still_pass() -> None:
    execution = run_ok(
        result(GET_ALL, 200), result(GET_MISSING, 404), result(CREATE, 201)
    ).model_copy(update={"unreachable_databases": SQL_SERVER})

    assert evaluate_http(check_input(HTTP_REQUIREMENT, execution)) == ()


def unsent_after_a_timed_out_capture() -> ExecutionResult:
    """CREATE timed out, so GET_MISSING, which needs the id it captures, was not sent."""
    creating = CREATE.model_copy(update={"capture": ProbeCapture(name="id", source="body:id")})
    reading = GET_MISSING.model_copy(update={"path": "/api/products/{id}"})
    return run_ok(
        result(GET_ALL, 200),
        ProbeResult(
            probe=reading, passed=False, route_resolution=RouteResolution.DEPENDENCY_MISSING
        ),
        result(creating, None),
    )


def test_a_probe_unsent_after_a_timed_out_capture_with_an_unreachable_database() -> None:
    execution = unsent_after_a_timed_out_capture().model_copy(
        update={"unreachable_databases": SQL_SERVER}
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.DATABASE_UNAVAILABLE


def test_a_probe_unsent_after_a_timed_out_capture_without_a_database_failure() -> None:
    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, unsent_after_a_timed_out_capture()))

    assert outcome is NotEvaluatedReason.DEPENDENCY_FAILED


def test_a_probe_unsent_after_a_timed_out_capture_with_a_windows_path_is_held_back() -> None:
    execution = unsent_after_a_timed_out_capture().model_copy(
        update={"windows_paths": ("/app/..\\data\\users.txt",)}
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.DEPENDENCY_FAILED


def test_a_wrong_2xx_with_a_windows_path_in_the_log_is_a_finding() -> None:
    execution = run_ok(result(GET_MISSING, 200)).model_copy(
        update={"windows_paths": ("/app/..\\data\\users.txt",)}
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert isinstance(outcome, tuple) and len(outcome) == 1


def test_a_windows_path_comes_before_an_unreachable_database() -> None:
    execution = run_ok(result(GET_MISSING, 500)).model_copy(
        update={
            "windows_paths": ("/app/..\\data\\users.txt",),
            "unreachable_databases": SQL_SERVER,
        }
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.WINDOWS_PATH


def test_an_app_that_did_not_start_with_an_unreachable_database_is_not_evaluated() -> None:
    execution = failure(FailureKind.STARTUP_FAILED).model_copy(
        update={"unreachable_databases": SQL_SERVER}
    )

    outcome = evaluate_http(check_input(HTTP_REQUIREMENT, execution))

    assert outcome is NotEvaluatedReason.DATABASE_UNAVAILABLE


def reason_of(
    outcome: tuple[Finding, ...] | NotEvaluatedReason | NotEvaluatedOutcome,
) -> tuple[Finding, ...] | NotEvaluatedReason:
    """The reason of a not-evaluated outcome; an `environment_issue` always has a detail."""
    if isinstance(outcome, NotEvaluatedOutcome):
        assert outcome.detail.strip()
        return outcome.reason
    assert outcome is not NotEvaluatedReason.ENVIRONMENT_ISSUE, (
        "an environment_issue needs a detail"
    )
    return outcome
