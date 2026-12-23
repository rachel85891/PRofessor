"""Fully populated domain objects for storage tests: every optional field set, Hebrew text."""

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from hw_checker.domain import (
    AssignmentResult,
    AssignmentVersion,
    BodyAdaptation,
    BodyFieldNote,
    BodyFieldOutcome,
    CaptureFailure,
    CaptureResult,
    CodeFacts,
    DatabaseLocation,
    DatabaseUnresolvedReason,
    DatabaseUse,
    DatabaseUseStatus,
    DeclaredRoute,
    Evidence,
    ExecutionResult,
    FailureKind,
    FileFact,
    Finding,
    FindingSource,
    FixProposal,
    HttpMethod,
    HttpProbe,
    JudgedFinding,
    MemberFact,
    NotEvaluated,
    NotEvaluatedReason,
    Patch,
    ProbeResult,
    ProposalStatus,
    PublishOutcome,
    PublishRecord,
    RepoRunResult,
    RepoRunStatus,
    RepoTarget,
    ResponseShape,
    ReviewDecision,
    ReviewOutcome,
    RouteResolution,
    RouteTable,
    Run,
    RunStatus,
    Severity,
    StepStatus,
    Student,
    TypeFact,
    TypeKind,
    UnresolvedDatabaseUse,
    UnsupportedRouting,
    Verdict,
)

ISRAEL = timezone(timedelta(hours=3))
HEBREW_MESSAGE = "הפעולה מחזירה 200 עם null במקום 404"


def repo_target(owner: str) -> RepoTarget:
    url = f"https://github.com/{owner}/api"
    return RepoTarget(
        repo_id=f"{owner}__api",
        owner=owner,
        name="api",
        url=url,
        student=Student(name=f"תלמיד {owner}", github_url=url),
        pair_id=f"{owner}__api",
    )


def finding(
    finding_id: str,
    severity: Severity = Severity.MAJOR,
    *,
    llm: bool = True,
    message_he: str | None = HEBREW_MESSAGE,
) -> Finding:
    return Finding(
        id=finding_id,
        requirement_id="hw01-r2",
        assignment_id="hw01",
        severity=severity,
        message_he=message_he,
        message_en="The action returns 200 with null instead of 404.",
        evidence=Evidence(
            file_path="Controllers/ProductsController.cs",
            line_start=19,
            line_end=21,
            quote="return Ok(product);",
        )
        if llm
        else None,
        source=FindingSource.LLM if llm else FindingSource.DETERMINISTIC,
        confidence=0.875,
    )


def probe(path: str, status: int) -> HttpProbe:
    return HttpProbe(
        requirement_id="hw01-r3",
        assignment_id="hw01",
        method=HttpMethod.POST,
        path=path,
        body='{"name":"שולחן","price":250}',
        expected_status=status,
        allowed_statuses=(status, 200),
        notes="Body must be JSON",
        path_alternatives=(path.replace("products", "product"),),
    )


def successful_execution() -> ExecutionResult:
    return ExecutionResult(
        build_status=StepStatus.SUCCEEDED,
        run_status=StepStatus.SUCCEEDED,
        logs_excerpt="info: Microsoft.Hosting.Lifetime[14]\n      Now listening on: http://[::]:8080",
        logs_path=Path("workspace") / "logs" / "run-1" / "dana__api",
        probe_results=(
            ProbeResult(
                probe=probe("/api/products", 201),
                actual_status=201,
                passed=True,
                sent_path="/api/product",
                route_resolution=RouteResolution.RESOLVED,
                controller="ProductController",
                sent_body='{"name":"שולחן","price":250,"sku":"probe-sku"}',
                response_excerpt='{"id":7,"name":"שולחן"}',
                capture=CaptureResult(name="productId", value="7", source_field="productId"),
                response_shape=ResponseShape.OBJECT,
                missing_values=("שולחן לבן",),
                body_adaptation=BodyAdaptation(
                    adapted=True,
                    model="Product",
                    notes=(
                        BodyFieldNote(
                            field="name", property_name="Name", outcome=BodyFieldOutcome.MATCHED
                        ),
                        BodyFieldNote(
                            field="price", property_name="Price", outcome=BodyFieldOutcome.CONVERTED
                        ),
                        BodyFieldNote(field="colour", outcome=BodyFieldOutcome.UNMATCHED),
                        BodyFieldNote(
                            field="Sku", property_name="Sku", outcome=BodyFieldOutcome.FILLED
                        ),
                    ),
                ),
            ),
            ProbeResult(
                probe=probe("/api/products/1", 204),
                actual_status=None,
                passed=False,
                error="timed out",
            ),
            ProbeResult(
                probe=probe("/api/products/2", 200),
                passed=False,
                route_resolution=RouteResolution.ROUTE_NOT_FOUND,
            ),
            ProbeResult(
                probe=probe("/api/products/{productId}/stock", 200),
                passed=False,
                route_resolution=RouteResolution.DEPENDENCY_MISSING,
                capture=CaptureResult(name="stock", failure=CaptureFailure.NOT_SENT),
            ),
            ProbeResult(
                probe=probe("/api/products", 200),
                actual_status=200,
                passed=True,
                capture=CaptureResult(
                    name="anyId",
                    failure=CaptureFailure.AMBIGUOUS,
                    candidates=("productId", "categoryId"),
                ),
                response_shape=ResponseShape.ARRAY_OF_SCALARS,
            ),
            ProbeResult(
                probe=probe("/api/products", 201),
                actual_status=201,
                passed=True,
                capture=CaptureResult(
                    name="paid", failure=CaptureFailure.NOT_AN_IDENTIFIER, source_field="isPaid"
                ),
                response_shape=ResponseShape.CUT,
            ),
        ),
        primary_controller="ProductController",
        database_use=DatabaseUse(
            status=DatabaseUseStatus.USED,
            connection_names=("DefaultConnection",),
            rewritten_literals=(DatabaseLocation(file_path="Data/ShopContext.cs", line=12),),
            unresolved=(
                UnresolvedDatabaseUse(reason=DatabaseUnresolvedReason.BUILT_LITERAL, count=2),
            ),
        ),
        code_facts=CodeFacts(
            types=(
                TypeFact(
                    name="ProductController",
                    kind=TypeKind.CLASS,
                    file_path="Api/Controllers/Products.cs",
                    line=8,
                    is_controller=True,
                ),
            ),
            properties=(
                MemberFact(name="שם", declaring_type="Product", file_path="Api/Product.cs", line=4),
            ),
            methods=(
                MemberFact(
                    name="get",
                    declaring_type="ProductController",
                    file_path="Api/Controllers/Products.cs",
                    line=12,
                ),
            ),
            locals=(MemberFact(name="FilePath", file_path="Program.cs", line=3),),
            files=(
                FileFact(file_path="Api/Controllers/Products.cs", types=("ProductController",)),
            ),
            truncated=("locals",),
        ),
        target_framework="net8.0",
        framework_outdated=True,
        serving_controllers=("ProductController", "ProductsController"),
        routes=RouteTable(
            routes=(
                DeclaredRoute(
                    method=HttpMethod.POST,
                    template="api/Product",
                    controller="ProductController",
                    action="Post",
                    file_path="Api/Controllers/ProductController.cs",
                    line=12,
                ),
                DeclaredRoute(
                    method=None,
                    template="api/Product/{email} {password}",
                    controller="ProductController",
                    action="Login",
                    file_path="Api/Controllers/ProductController.cs",
                    line=30,
                ),
            ),
            unsupported=(
                UnsupportedRouting(file_path="Api/Program.cs", line=9, form="minimal API (MapGet)"),
            ),
        ),
    )


def failed_build() -> ExecutionResult:
    return ExecutionResult(
        build_status=StepStatus.FAILED,
        run_status=StepStatus.SKIPPED,
        failure_kind=FailureKind.BUILD_FAILED,
        logs_excerpt="Program.cs(3,1): error CS0103: The name 'x' does not exist",
        logs_path=Path("workspace") / "logs" / "run-1" / "noa__api",
    )


def judged(
    finding_id: str,
    verdict: Verdict,
    adjusted: Severity | None = None,
    severity: Severity = Severity.MAJOR,
    *,
    edited_message: str | None = None,
    message_he: str | None = HEBREW_MESSAGE,
) -> JudgedFinding:
    return JudgedFinding(
        finding=finding(finding_id, severity, message_he=message_he),
        verdict=verdict,
        reason="מקובל לפי הדרישה" if verdict is Verdict.ACCEPTED else "Allowed alternative",
        adjusted_severity=adjusted or severity,
        edited_message=edited_message,
    )


def repo_run_with_findings(run_id: str = "run-1") -> RepoRunResult:
    return RepoRunResult(
        repo_run_id=f"{run_id}/dana__api",
        repo=repo_target("dana"),
        commit_sha="0f6db0d" + "a" * 33,
        status=RepoRunStatus.DONE,
        execution=successful_execution(),
        assignment_results=(
            AssignmentResult(
                assignment_id="_general",
                not_evaluated=(
                    NotEvaluated(
                        requirement_id="gen-r1", reason=NotEvaluatedReason.ENVIRONMENT_ISSUE
                    ),
                ),
            ),
            AssignmentResult(
                assignment_id="hw01",
                findings=(finding("f-1"), finding("f-2", Severity.MINOR, llm=False)),
                not_evaluated=(
                    NotEvaluated(
                        requirement_id="hw01-r4", reason=NotEvaluatedReason.RUN_NOT_HEALTHY
                    ),
                ),
            ),
        ),
        judged_findings=(
            judged("f-1", Verdict.ACCEPTED, adjusted=Severity.MINOR, severity=Severity.CRITICAL),
            judged("f-2", Verdict.REJECTED, severity=Severity.MINOR),
        ),
        score=87.5,
        errors=("Partner hint skipped: partner repo failed",),
    )


def failed_repo_run(run_id: str = "run-1") -> RepoRunResult:
    return RepoRunResult(
        repo_run_id=f"{run_id}/noa__api",
        repo=repo_target("noa"),
        commit_sha="1" * 40,
        status=RepoRunStatus.FAILED,
        execution=failed_build(),
        assignment_results=(
            AssignmentResult(
                assignment_id="hw01",
                not_evaluated=(
                    NotEvaluated(requirement_id="hw01-r3", reason=NotEvaluatedReason.BUILD_FAILED),
                    NotEvaluated(requirement_id="hw01-r5", reason=NotEvaluatedReason.BUILD_FAILED),
                    NotEvaluated(
                        requirement_id="hw01-r6", reason=NotEvaluatedReason.ROUTE_NOT_FOUND
                    ),
                ),
            ),
        ),
        score=0.0,
        errors=("build failed",),
    )


def proposal_repo_run(run_id: str = "run-1") -> RepoRunResult:
    return RepoRunResult(
        repo_run_id=f"{run_id}/avi__api",
        repo=repo_target("avi"),
        commit_sha="2" * 40,
        status=RepoRunStatus.DONE,
        execution=successful_execution(),
        assignment_results=(AssignmentResult(assignment_id="hw01", findings=(finding("f-3"),)),),
        judged_findings=(judged("f-3", Verdict.ACCEPTED),),
        score=92.0,
    )


def full_run(run_id: str = "run-1", started_at: datetime | None = None) -> Run:
    return Run(
        run_id=run_id,
        assignment_id="hw01",
        started_at=started_at or datetime(2026, 10, 21, 12, 30, 15, 250000, tzinfo=ISRAEL),
        status=RunStatus.COMPLETED,
        repo_runs=(
            failed_repo_run(run_id),
            repo_run_with_findings(run_id),
            proposal_repo_run(run_id),
        ),
        assignment_versions=(
            AssignmentVersion(assignment_id="_general", source_hash="a" * 64),
            AssignmentVersion(assignment_id="hw01", source_hash="b" * 64),
        ),
    )


def empty_run(run_id: str, started_at: datetime) -> Run:
    return Run(run_id=run_id, assignment_id="hw01", started_at=started_at, status=RunStatus.RUNNING)


def proposal(proposal_id: str, repo_run_id: str, status: ProposalStatus) -> FixProposal:
    return FixProposal(
        proposal_id=proposal_id,
        repo_run_id=repo_run_id,
        repo=repo_target("avi"),
        branch_name="hw-review/hw01-2026-10-21",
        base_sha="2" * 40,
        head_sha="3" * 40,
        local_repo_dir=Path("workspace/clones/avi__api"),
        pr_title="HW1 review: small fixes and questions",
        pr_body="Your API builds and runs.\n\n## Fixed in this PR\n- A missing break.",
        patches=(
            Patch(
                file_path="Controllers/ProductsController.cs",
                search="return Ok(product);",
                replace="return product is null ? NotFound() : Ok(product);",
                requirement_id="hw01-r2",
                explanation="Return 404 when the product does not exist.",
            ),
        ),
        diff="--- a/Controllers/ProductsController.cs\n+++ b/Controllers/ProductsController.cs\n",
        verified=True,
        status=status,
    )


def decision(repo_run_id: str, outcome: ReviewOutcome, notes: str = "") -> ReviewDecision:
    return ReviewDecision(repo_run_id=repo_run_id, outcome=outcome, reviewer_notes=notes)


def publish_record(
    repo_run_id: str, outcome: PublishOutcome = PublishOutcome.PUBLISHED, number: int = 7
) -> PublishRecord:
    published = outcome in {PublishOutcome.PUBLISHED, PublishOutcome.UPDATED}
    return PublishRecord(
        repo_run_id=repo_run_id,
        repo_id="avi__api",
        branch_name="hw-review/hw01-2026-10-21",
        fork="review-bot/check_avi" if published else None,
        pr_url=f"https://github.com/avi/api/pull/{number}" if published else None,
        pr_number=number if published else None,
        published_at=datetime(2026, 11, 1, 10, 0, tzinfo=ISRAEL),
        outcome=outcome,
        message="" if published else "The student pushed new commits since the check.",
    )


STARTED = datetime(2026, 10, 21, 9, 0, tzinfo=UTC)
