"""The committed HW08 (a Rating middleware and an ADO.NET insert), approved through the
authoring flow on 2026-12-31: its decisions on made-up names and code."""

from pathlib import Path

import pytest
import yaml

from hw_checker.adapters.architecture_evidence import LocalArchitectureEvidenceReader
from hw_checker.config.settings import REPO_ROOT
from hw_checker.domain import (
    CheckInput,
    Feedback,
    ItemStatus,
    NotEvaluatedReason,
    Requirement,
    Severity,
)
from hw_checker.services.deterministic_checks import DeterministicCheckService
from tests.unit.repo_content.test_hw05_assignment import ALL, COURSE, _round
from tests.unit.repo_content.test_hw06_assignment import CHECKER, LIB, WEB, write
from tests.unit.repo_content.test_hw07_assignment import HW07

HW08 = next(a for a in ALL if a.id == "hw08")
IDS = (
    "hw08-entity-namespace",
    "hw08-sqlconnection-disposed",
    "hw08-rating-entity",
    "hw08-ratingbl-interface",
    "hw08-ratingbl-class",
    "hw08-rating-dl-interface",
    "hw08-rating-dl-method",
    "hw08-dl-adonet",
    "hw08-dl-no-dbcontext",
    "hw08-invoke-takes-bl",
    "hw08-ctor-not-takes-bl",
    "hw08-invoke-fills",
    "hw08-api-branch",
    "hw08-routing-order",
    "hw08-calls-next",
    "hw08-sql-parameters",
    "hw08-sql-no-concat",
    "hw08-sql-names",
    "hw08-no-rating-id",
    "hw08-save-awaited",
)
NOTES = (
    "hw08-rating-entity-note",
    "hw08-rating-layers-note",
    "hw08-adonet-note",
    "hw08-middleware-note",
)
NEVER = (
    "hw08-async-ado-not-asked",
    "hw08-rating-mapping-not-judged",
    "hw08-rating-table-not-judged",
    "hw08-rating-connection-string-not-judged",
    "hw08-ioptions-not-taught",
)
PROJECTS = {
    "Shop.Api/Shop.Api.csproj": WEB,
    "Shop.Entities/Shop.Entities.csproj": LIB,
    "Shop.Services/Shop.Services.csproj": LIB,
    "Shop.Repositories/Shop.Repositories.csproj": LIB,
}
PROPERTIES = ("RatingId", "Host", "Method", "Path", "Referer", "UserAgent", "RecordDate")


def requirement(requirement_id: str) -> Requirement:
    return next(r for r in HW08.requirements if r.id == requirement_id)


def passes(requirement_id: str, root: Path, files: dict[str, str]) -> bool:
    """Whether the real check of the requirement finds nothing wrong in the made-up repo."""
    write(root, {**PROJECTS, **files})
    outcome = CHECKER.check(
        CheckInput(
            repo_dir=root,
            assignment=HW08,
            requirement=requirement(requirement_id),
            architecture=LocalArchitectureEvidenceReader().scan(root),
        )
    )
    assert isinstance(outcome, tuple), outcome
    return not outcome


def entity(*names: str, namespace: str = "Shop.Entities") -> str:
    body = "".join(f"    public string {name} {{ get; set; }}\n" for name in names)
    return f"namespace {namespace};\npublic class Rating\n{{\n{body}}}\n"


def clean(requirement_id: str, tmp_path: Path, files: dict[str, str]) -> bool:
    return passes(requirement_id, tmp_path, files)


# ---------------------------------------------------------------- 1. approved and routed


def test_hw08_is_approved_latest_and_applies_to_every_repo() -> None:
    folder = REPO_ROOT / "assignments" / "hw08"
    raw = yaml.safe_load((folder / "requirements.yaml").read_text("utf-8"))
    rules = yaml.safe_load((folder / "review_rules.yaml").read_text("utf-8"))
    raw_items = [*rules["rules"], *rules["examples"]]

    assert (HW08.id, HW08.order) == ("hw08", 8)
    assert [item["status"] for item in raw["requirements"]] == ["approved"] * len(HW08.requirements)
    assert [item["status"] for item in raw_items] == ["approved"] * len(raw_items)
    assert all(r.status is ItemStatus.APPROVED for r in HW08.requirements)
    assert all(r.status is ItemStatus.APPROVED for r in HW08.review_rules.rules)
    assert HW08.ends_when is None
    assert HW08.applies_when is None and HW08.skip_when is None
    assert [r.id for r in HW08.requirements] == list(IDS)


# ---------------------------------------------------------------- 2. notes only


def test_every_requirement_is_notes_only_with_its_severity_and_dependencies() -> None:
    assert all(r.feedback is Feedback.NOTES_ONLY for r in HW08.requirements)
    severities = {r.id: r.severity for r in HW08.requirements}
    for critical in ("hw08-dl-adonet", "hw08-dl-no-dbcontext"):
        assert severities.pop(critical) is Severity.CRITICAL
    for minor in (
        "hw08-entity-namespace",
        "hw08-sqlconnection-disposed",
        "hw08-api-branch",
        "hw08-save-awaited",
    ):
        assert severities.pop(minor) is Severity.MINOR
    assert set(severities.values()) == {Severity.MAJOR} and len(severities) == 14
    depending = {r.id: r.depends_on for r in HW08.requirements if r.depends_on}
    assert depending == {
        "hw08-sqlconnection-disposed": ("hw08-dl-adonet",),
        "hw08-sql-parameters": ("hw08-dl-adonet",),
        "hw08-sql-names": ("hw08-dl-adonet",),
        "hw08-ctor-not-takes-bl": ("hw08-invoke-takes-bl",),
        "hw08-invoke-fills": ("hw08-invoke-takes-bl",),
        "hw08-calls-next": ("hw08-invoke-takes-bl",),
        "hw08-save-awaited": ("hw08-invoke-takes-bl",),
        "hw08-api-branch": ("hw08-invoke-takes-bl",),
        "hw08-routing-order": ("hw08-api-branch",),
    }


def test_no_requirement_is_for_the_code_reviewer() -> None:
    assert all(r.kind.value == "custom" and r.check is not None for r in HW08.requirements)
    for item in HW08.requirements:
        expected = "namespace_matches_project" if item.id == "hw08-entity-namespace" else None
        assert item.check == (expected or "code_patterns"), item.id


# the `where`, `must` and role of each pattern requirement, as the task states them
SETTINGS = {
    "hw08-sqlconnection-disposed": ("code", "present", "repositories"),
    "hw08-rating-entity": ("code", "present", None),
    "hw08-ratingbl-interface": ("code", "present", "services"),
    "hw08-ratingbl-class": ("code", "present", "services"),
    "hw08-rating-dl-interface": ("code", "present", "repositories"),
    "hw08-rating-dl-method": ("code", "present", "repositories"),
    "hw08-dl-adonet": ("code", "present", "repositories"),
    "hw08-dl-no-dbcontext": ("code", "absent", None),
    "hw08-invoke-takes-bl": ("code", "present", None),
    "hw08-ctor-not-takes-bl": ("code", "absent", None),
    "hw08-invoke-fills": ("code", "present", None),
    "hw08-api-branch": ("code", "present", None),
    "hw08-routing-order": ("code", "present", None),
    "hw08-calls-next": ("code", "present", None),
    "hw08-sql-parameters": ("code", "present", "repositories"),
    "hw08-sql-no-concat": ("both", "absent", "repositories"),
    "hw08-sql-names": ("strings", "present", "repositories"),
    "hw08-no-rating-id": ("strings", "absent", "repositories"),
    "hw08-save-awaited": ("code", "present", None),
}


@pytest.mark.parametrize("requirement_id", list(SETTINGS))
def test_each_pattern_requirement_has_its_where_must_and_role(requirement_id: str) -> None:
    where, must, role = SETTINGS[requirement_id]
    params = requirement(requirement_id).params

    assert (params["where"], params["must"]) == (where, must)
    roles = params.get("in")
    assert (roles[0] if isinstance(roles, tuple) else None) == role
    patterns = params["patterns"]
    assert isinstance(patterns, tuple) and len(patterns) >= 1


# ---------------------------------------------------------------- 3. patterns, on made-up text

MIDDLEWARE = "Shop.Api/Middleware/RatingMiddleware.cs"
PROGRAM = "Shop.Api/Program.cs"
REPO = "Shop.Repositories/RatingRepository.cs"
BL = "Shop.Services/RatingBL.cs"


def test_the_rating_entity_with_its_seven_properties_passes(tmp_path: Path) -> None:
    files = {"Shop.Entities/Rating.cs": entity(*PROPERTIES)}
    assert clean("hw08-rating-entity", tmp_path, files)


@pytest.mark.parametrize(
    "names",
    [
        ("rating_id", "host", "method", "path", "referer", "user_agent", "record_date"),
        ("RatingID", "Host", "Method", "Path", "Referer", "User_Agent", "RecordDate"),
    ],
)
def test_the_rating_entity_with_another_spelling_passes(
    tmp_path: Path, names: tuple[str, ...]
) -> None:
    files = {"Shop.Entities/Rating.cs": entity(*names)}
    assert clean("hw08-rating-entity", tmp_path, files)


def test_the_rating_entity_with_a_missing_property_fails(tmp_path: Path) -> None:
    files = {"Shop.Entities/Rating.cs": entity(*(p for p in PROPERTIES if p != "Referer"))}
    assert not clean("hw08-rating-entity", tmp_path, files)


def _evaluated(root: Path, files: dict[str, str]) -> tuple[set[str], set[str]]:
    """The ids that failed and the ids not checked (dependency failed) in a made-up repo."""
    write(root, {**PROJECTS, **files})
    service = DeterministicCheckService(CHECKER, architecture=LocalArchitectureEvidenceReader())
    result = service.evaluate(HW08, root, None)
    held_back = {
        n.requirement_id
        for n in result.not_evaluated
        if n.reason is NotEvaluatedReason.DEPENDENCY_FAILED
    }
    return {f.requirement_id for f in result.findings}, held_back


def test_the_middleware_items_are_not_checked_after_the_dependency_failed(tmp_path: Path) -> None:
    failed, held_back = _evaluated(tmp_path / "none", {PROGRAM: "app.MapControllers();"})
    assert "hw08-invoke-takes-bl" in failed
    assert {
        "hw08-invoke-fills",
        "hw08-calls-next",
        "hw08-save-awaited",
        "hw08-api-branch",
        "hw08-routing-order",
    } <= held_back
    assert not held_back & failed

    code = invoke("HttpContext httpContext, IRatingBL ratingBL")
    failed, held_back = _evaluated(
        tmp_path / "no-branch",
        {MIDDLEWARE: code, PROGRAM: "app.UseMiddleware<RatingMiddleware>();"},
    )
    assert "hw08-invoke-takes-bl" not in failed
    assert "hw08-api-branch" in failed and "hw08-routing-order" in held_back
    assert "hw08-api-branch" not in held_back and "hw08-routing-order" not in failed


def test_the_rating_namespace_is_its_projects_one_or_not(tmp_path: Path) -> None:
    good = {"Shop.Entities/Rating.cs": entity(*PROPERTIES)}
    sub = {"Shop.Entities/Models/Rating.cs": entity(*PROPERTIES)}
    other = {"Shop.Entities/Rating.cs": entity(*PROPERTIES, namespace="Shop.Entities.Models")}

    assert clean("hw08-entity-namespace", tmp_path / "good", good)
    assert clean("hw08-entity-namespace", tmp_path / "sub", sub)
    assert not clean("hw08-entity-namespace", tmp_path / "other", other)


@pytest.mark.parametrize(
    "code",
    [
        "interface IRatingBL { void Add(Rating rating); }",
        "interface IRatingService { Task Add(Rating rating); }",
        "public interface IRatingService\n{\n    Task<int> Add(Models.Rating rating);\n}",
    ],
)
def test_a_rating_interface_with_a_method_taking_a_rating_passes(tmp_path: Path, code: str) -> None:
    assert clean("hw08-ratingbl-interface", tmp_path, {BL: code})


def test_a_rating_interface_without_such_a_method_or_outside_services_fails(
    tmp_path: Path,
) -> None:
    nothing = "interface IRatingBL { void Add(Order order); void Save(); }"
    elsewhere = {"Shop.Entities/I.cs": "interface IRatingBL { void Add(Rating rating); }"}

    assert not clean("hw08-ratingbl-interface", tmp_path / "a", {BL: nothing})
    assert not clean("hw08-ratingbl-interface", tmp_path / "b", elsewhere)


@pytest.mark.parametrize(
    "code",
    [
        "class RatingBL : IRatingBL { public void Add(Rating rating) {} }",
        "class RatingService : IRatingService\n{\n    public async Task Add(Rating rating) { }\n}",
        "class RatingService(IRepo repo) : IRatingService { Task Add(Rating rating) => null; }",
    ],
)
def test_a_rating_class_naming_an_interface_with_a_method_taking_a_rating_passes(
    tmp_path: Path, code: str
) -> None:
    assert clean("hw08-ratingbl-class", tmp_path, {BL: code})


@pytest.mark.parametrize(
    "code",
    [
        "class RatingBL { public void Add(Rating rating) {} }",
        "class RatingBL : IRatingBL { public void Add(Order order) {} }",
        "class RatingBL : IBase { public void Add(Rating rating) {} }",
    ],
)
def test_a_rating_class_without_the_interface_or_the_method_fails(
    tmp_path: Path, code: str
) -> None:
    assert not clean("hw08-ratingbl-class", tmp_path, {BL: code})


@pytest.mark.parametrize(
    "interface",
    ["interface IRatingDL { void Add(Rating rating); }", "interface IStore { int Put(Rating r); }"],
)
def test_a_data_interface_of_any_name_with_a_method_taking_a_rating_passes(
    tmp_path: Path, interface: str
) -> None:
    assert clean("hw08-rating-dl-interface", tmp_path, {REPO: interface})


def test_a_data_interface_without_such_a_method_or_none_at_all_fails(tmp_path: Path) -> None:
    other = {REPO: "interface IStore { void Put(Order order); }"}
    nothing = {REPO: "class RatingRepository { }"}

    assert not clean("hw08-rating-dl-interface", tmp_path / "a", other)
    assert not clean("hw08-rating-dl-interface", tmp_path / "b", nothing)


@pytest.mark.parametrize(
    "code",
    [
        "class RatingDL { public void Add(Rating rating) { } }",
        "class Storage { public async Task Insert(Rating rating) { } }",
        "class Storage { public Task<int> Insert(Rating rating) => Task.FromResult(1); }",
    ],
)
def test_a_data_class_of_any_name_with_a_method_taking_a_rating_passes(
    tmp_path: Path, code: str
) -> None:
    assert clean("hw08-rating-dl-method", tmp_path, {REPO: code})


@pytest.mark.parametrize(
    "code",
    [
        "class Storage { public void Insert(Order order) { } }",
        "interface IStore { void Put(Rating rating); }",
    ],
)
def test_a_data_class_without_a_method_taking_a_rating_fails(tmp_path: Path, code: str) -> None:
    assert not clean("hw08-rating-dl-method", tmp_path, {REPO: code})


ADO = (
    "class RatingDL\n{\n    void Add(Rating rating)\n    {\n"
    "        using var conn = new SqlConnection(cs);\n"
    '        using var cmd = new SqlCommand("INSERT INTO RATING (HOST) VALUES (@Host)", conn);\n'
    "    }\n}\n"
)
EF = (
    "class RatingRepository\n{\n    void Add(Rating rating)\n    {\n"
    "        _context.Ratings.Add(rating);\n        _context.SaveChanges();\n    }\n}\n"
)


def test_a_data_class_using_sqlconnection_and_sqlcommand_passes_and_an_ef_one_fails(
    tmp_path: Path,
) -> None:
    assert clean("hw08-dl-adonet", tmp_path / "a", {REPO: ADO})
    assert not clean("hw08-dl-adonet", tmp_path / "b", {REPO: EF})


@pytest.mark.parametrize(
    "code",
    [
        EF,
        EF.replace("SaveChanges()", "SaveChangesAsync()"),
        "class RatingRepository { void Add(Rating r) { _context.Ratings.Add(r); "
        "_context.SaveChanges(); } }",
        "class RatingRepository { async Task Add(Rating r) { _context.Ratings.Add(r); "
        "await _context.SaveChangesAsync(); } }",
    ],
)
def test_a_rating_file_with_savechanges_is_found(tmp_path: Path, code: str) -> None:
    assert not clean("hw08-dl-no-dbcontext", tmp_path, {REPO: code})


def test_the_entity_a_file_without_rating_and_an_ado_class_are_not_found(tmp_path: Path) -> None:
    other_file = "class OrderRepository { void Add(Order o) { _context.SaveChanges(); } }"
    cases = {
        "entity": {"Shop.Entities/Rating.cs": entity(*PROPERTIES)},
        "other": {"Shop.Repositories/OrderRepository.cs": other_file},
        "ado": {REPO: ADO},
    }
    for name, files in cases.items():
        assert clean("hw08-dl-no-dbcontext", tmp_path / name, files), name


def invoke(parameters: str, constructor: str = "RequestDelegate next") -> str:
    return (
        "public class RatingMiddleware\n{\n"
        f"    public RatingMiddleware({constructor}) {{ _next = next; }}\n"
        f"    public async Task Invoke({parameters})\n    {{\n"
        "        await _next(httpContext);\n    }\n}\n"
    )


@pytest.mark.parametrize("interface", ["IRatingService", "IRatingBL"])
def test_invoke_taking_the_rating_interface_passes(tmp_path: Path, interface: str) -> None:
    code = invoke(f"HttpContext httpContext, {interface} ratingService")
    assert clean("hw08-invoke-takes-bl", tmp_path, {MIDDLEWARE: code})


def test_invoke_without_the_rating_interface_fails_when_it_is_only_in_the_constructor(
    tmp_path: Path,
) -> None:
    code = invoke("HttpContext httpContext", "RequestDelegate next, IRatingBL bl")
    assert not clean("hw08-invoke-takes-bl", tmp_path, {MIDDLEWARE: code})


@pytest.mark.parametrize(
    "code",
    [
        "public RatingMiddleware(RequestDelegate next, IRatingService service) { }",
        "public class RatingMiddleware(RequestDelegate next, IRatingBL bl) { }",
        "class RatingMiddleware(RequestDelegate next, IRatingBL bl) { }",
    ],
)
def test_a_middleware_constructor_taking_the_rating_interface_is_found(
    tmp_path: Path, code: str
) -> None:
    assert not clean("hw08-ctor-not-takes-bl", tmp_path, {MIDDLEWARE: code})


@pytest.mark.parametrize(
    "code",
    [
        "public class RatingController(IRatingService service) { }",
        "public class RatingController { public RatingController(IRatingBL bl) { } }",
        invoke("HttpContext httpContext, IRatingService ratingService"),
    ],
)
def test_a_controller_or_a_middleware_taking_it_only_in_invoke_is_not_found(
    tmp_path: Path, code: str
) -> None:
    assert clean("hw08-ctor-not-takes-bl", tmp_path, {MIDDLEWARE: code})


FILLS = {
    "Host": "Host = httpContext.Request.Host.ToString()",
    "Method": "Method = httpContext.Request.Method",
    "Path": "Path = httpContext.Request.Path",
    "Referer": 'Referer = httpContext.Request.Headers["Referer"].ToString()',
    "UserAgent": "UserAgent = httpContext.Request.Headers.UserAgent.ToString()",
    "RecordDate": "RecordDate = DateTime.Now",
}


def fills(**changes: str | None) -> dict[str, str]:
    lines = {**FILLS, **changes}
    body = ",\n            ".join(line for line in lines.values() if line is not None)
    code = (
        "public class RatingMiddleware\n{\n"
        "    public async Task Invoke(HttpContext httpContext, IRatingService ratingService)\n"
        "    {\n"
        f"        var rating = new Rating\n        {{\n            {body}\n        }};\n"
        "        await ratingService.Add(rating);\n    }\n}\n"
    )
    return {MIDDLEWARE: code}


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"RecordDate": "RecordDate = DateTime.UtcNow"},
        {"Host": "host = httpContext.Request.Host.ToString()"},
        {"UserAgent": 'user_agent = httpContext.Request.Headers["User-Agent"].ToString()'},
        {"RecordDate": "Record_Date = DateTime.Now"},
    ],
)
def test_a_middleware_filling_the_six_fields_passes(
    tmp_path: Path, changes: dict[str, str]
) -> None:
    assert clean("hw08-invoke-fills", tmp_path, fills(**changes))


@pytest.mark.parametrize("missing", list(FILLS))
def test_a_middleware_missing_one_field_fails(tmp_path: Path, missing: str) -> None:
    assert not clean("hw08-invoke-fills", tmp_path, fills(**{missing: None}))


@pytest.mark.parametrize("value", ["DateTime.Today", "DateTime.MinValue", "date"])
def test_a_record_date_from_something_else_fails(tmp_path: Path, value: str) -> None:
    assert not clean("hw08-invoke-fills", tmp_path, fills(RecordDate=f"RecordDate = {value}"))


@pytest.mark.parametrize(
    "code",
    [
        'app.Map("/api", branch => { branch.UseMiddleware<RatingMiddleware>(); });',
        'app.MapWhen(c => c.Request.Path.Value.Contains("api"), b => { });',
        'app.UseWhen(c => c.Request.Path.StartsWithSegments("/api"), b => { });',
    ],
)
def test_a_branch_for_the_api_urls_passes(tmp_path: Path, code: str) -> None:
    assert clean("hw08-api-branch", tmp_path, {PROGRAM: code})


@pytest.mark.parametrize(
    "code",
    [
        "app.MapControllers();",
        "app.UseMiddleware<RatingMiddleware>();",
        '// app.Map("/api", branch => { });',
        '/* app.UseWhen(c => c.Request.Path.StartsWithSegments("/api"), b => { }); */',
    ],
)
def test_no_branch_a_comment_or_mapcontrollers_does_not_count(tmp_path: Path, code: str) -> None:
    assert not clean("hw08-api-branch", tmp_path, {PROGRAM: code})


def pipeline(*lines: str) -> dict[str, str]:
    return {PROGRAM: "\n".join(f"app.{line};" for line in lines)}


ENDPOINTS = "UseEndpoints(e => { e.MapControllers(); })"


def test_routing_then_the_middleware_then_endpoints_passes(tmp_path: Path) -> None:
    code = pipeline("UseRouting()", "UseMiddleware<RatingMiddleware>()", ENDPOINTS)
    branch = pipeline(
        "UseRouting()", 'Map("/api", b => { b.UseMiddleware<RatingMiddleware>(); })', ENDPOINTS
    )

    assert clean("hw08-routing-order", tmp_path / "a", code)
    assert clean("hw08-routing-order", tmp_path / "b", branch)


def test_endpoints_before_the_middleware_or_no_routing_fails(tmp_path: Path) -> None:
    late = pipeline("UseRouting()", ENDPOINTS, "UseMiddleware<RatingMiddleware>()")
    no_routing = pipeline("UseMiddleware<RatingMiddleware>()", ENDPOINTS)

    assert not clean("hw08-routing-order", tmp_path / "a", late)
    assert not clean("hw08-routing-order", tmp_path / "b", no_routing)


@pytest.mark.parametrize("call", ["await _next(httpContext);", "return _next(httpContext);"])
def test_calling_the_next_step_passes(tmp_path: Path, call: str) -> None:
    code = f"class RatingMiddleware {{ Task Invoke(HttpContext httpContext) {{ {call} }} }}"
    assert clean("hw08-calls-next", tmp_path, {MIDDLEWARE: code})


@pytest.mark.parametrize(
    "body", ["", "// await _next(httpContext);", "/* return _next(httpContext); */"]
)
def test_no_call_to_the_next_step_or_a_comment_fails(tmp_path: Path, body: str) -> None:
    code = f"class RatingMiddleware {{ Task Invoke(HttpContext httpContext) {{ {body} }} }}"
    assert not clean("hw08-calls-next", tmp_path, {MIDDLEWARE: code})


def insert(statement: str, body: str = "") -> str:
    return (
        "class RatingDL\n{\n    void Add(Rating rating)\n    {\n"
        f"        using var conn = new SqlConnection(cs);\n{statement}\n{body}    }}\n}}\n"
    )


def test_sql_parameters_pass_and_none_fails(tmp_path: Path) -> None:
    good = insert(
        '        var cmd = new SqlCommand("INSERT INTO RATING (HOST) VALUES (@Host)", conn);',
        '        cmd.Parameters.AddWithValue("@Host", rating.Host);\n',
    )
    none = insert(
        '        var cmd = new SqlCommand("INSERT INTO RATING (HOST) VALUES (@Host)", conn);'
    )
    api = {"Shop.Api/A.cs": 'class A { void M() { cmd.Parameters.AddWithValue("@Host", h); } }'}

    assert clean("hw08-sql-parameters", tmp_path / "a", {REPO: good})
    assert not clean("hw08-sql-parameters", tmp_path / "b", {REPO: none})
    assert not clean("hw08-sql-parameters", tmp_path / "c", api)


HEAD = "INSERT INTO RATING (HOST) VALUES ("
IN = "        "


@pytest.mark.parametrize(
    "statement",
    [
        IN + 'var cmd = new SqlCommand("' + HEAD + '\'" + rating.Host + "\')", conn);',
        IN + 'var cmd = new SqlCommand($"' + HEAD + '{rating.Host})", conn);',
        IN + 'var sql = $"' + HEAD + '{rating.Host})";',
        IN + 'var sql = $"' + HEAD + '{rating.Host}, {rating.Path})";',
        IN + 'var sql = $"' + HEAD + "'{rating.Host}')\";",
        IN + 'cmd.CommandText = "' + HEAD + '\'" + rating.Host + "\')";',
    ],
)
def test_an_insert_joined_from_the_values_is_found(tmp_path: Path, statement: str) -> None:
    assert not clean("hw08-sql-no-concat", tmp_path, {REPO: insert(statement)})


@pytest.mark.parametrize(
    "statement",
    [
        IN + 'var cmd = new SqlCommand("' + HEAD + '@Host)", conn);',
        IN + 'var sql = "' + HEAD + '@Host, @Method)";',
        IN + 'var sql = @"INSERT INTO RATING (HOST)\n    VALUES (@Host, @Method)";',
        IN + 'var sql = $"INSERT INTO {table} (HOST) VALUES (@Host)";',
        IN + 'var sql = $"SELECT * FROM RATING WHERE HOST = {host}";',
    ],
)
def test_an_insert_with_parameters_or_another_statement_is_not_found(
    tmp_path: Path, statement: str
) -> None:
    assert clean("hw08-sql-no-concat", tmp_path, {REPO: insert(statement)})


COLUMNS = "HOST, METHOD, PATH, REFERER, USER_AGENT, Record_Date"


def sql(text: str) -> dict[str, str]:
    return {REPO: insert(f'        var cmd = new SqlCommand("{text}", conn);')}


@pytest.mark.parametrize(
    "text",
    [
        f"INSERT INTO RATING ({COLUMNS}) VALUES (@Host, @Method, @Path, @Referer, @Ua, @Date)",
        f"INSERT INTO dbo.RATING ({COLUMNS}) VALUES (@Host)",
    ],
)
def test_an_insert_naming_the_table_and_the_six_columns_passes(tmp_path: Path, text: str) -> None:
    assert clean("hw08-sql-names", tmp_path, sql(text))


@pytest.mark.parametrize(
    "text",
    [
        f"INSERT INTO LOGS ({COLUMNS}) VALUES (@Host)",
        "INSERT INTO RATING (HOST, METHOD, PATH, USER_AGENT, Record_Date) VALUES (@Host)",
    ],
)
def test_an_insert_of_another_table_or_missing_a_column_fails(tmp_path: Path, text: str) -> None:
    assert not clean("hw08-sql-names", tmp_path, sql(text))


def test_an_insert_of_rating_id_is_found_and_one_without_it_is_not(tmp_path: Path) -> None:
    with_id = sql("INSERT INTO RATING (RATING_ID, HOST) VALUES (@Id, @Host)")
    without = sql(f"INSERT INTO RATING ({COLUMNS}) VALUES (@Host)")

    assert not clean("hw08-no-rating-id", tmp_path / "a", with_id)
    assert clean("hw08-no-rating-id", tmp_path / "b", without)


@pytest.mark.parametrize(
    "call", ["await ratingService.Add(rating);", "return ratingService.Add(rating);"]
)
def test_an_awaited_or_returned_save_passes(tmp_path: Path, call: str) -> None:
    code = f"class RatingMiddleware {{ Task Invoke(HttpContext c) {{ {call} }} }}"
    assert clean("hw08-save-awaited", tmp_path, {MIDDLEWARE: code})


def test_a_bare_save_call_fails(tmp_path: Path) -> None:
    code = "class RatingMiddleware { Task Invoke(HttpContext c) { ratingService.Add(rating); } }"
    assert not clean("hw08-save-awaited", tmp_path, {MIDDLEWARE: code})


@pytest.mark.parametrize(
    "statement",
    [
        "using (var conn = new SqlConnection(cs)) { }",
        "using var conn = new SqlConnection(cs);",
        "await using var conn = new SqlConnection(cs);",
        "using (SqlConnection conn = new SqlConnection(cs)) { }",
    ],
)
def test_a_connection_in_a_using_passes(tmp_path: Path, statement: str) -> None:
    code = f"using Microsoft.Data.SqlClient;\nclass RatingDL {{ void Add() {{ {statement} }} }}\n"
    assert clean("hw08-sqlconnection-disposed", tmp_path, {REPO: code})


def test_a_connection_that_is_never_in_a_using_fails(tmp_path: Path) -> None:
    code = (
        "using Microsoft.Data.SqlClient;\n"
        "class RatingDL { void Add() { var conn = new SqlConnection(cs); conn.Open(); } }\n"
    )
    assert not clean("hw08-sqlconnection-disposed", tmp_path, {REPO: code})


# ---------------------------------------------------------------- 4. review rules


def test_the_note_only_rules_point_at_hw08_requirements_and_carry_a_note() -> None:
    notes = [r for r in HW08.review_rules.rules if r.kind.value == "note_only"]
    ids = {r.id for r in HW08.requirements}

    assert {r.id for r in notes} == set(NOTES)
    for rule in notes:
        assert rule.when_found and set(rule.when_found) <= ids, rule.id
        assert rule.note_section is not None, rule.id
        assert rule.example is not None and rule.approved_notes, rule.id


def test_the_never_mention_rules_are_in_effect_in_an_hw08_round_and_not_an_hw07_one() -> None:
    in_hw08, _, _ = _round(HW08)
    in_hw07, _, _ = _round(HW07)
    never = [r for r in HW08.review_rules.rules if r.kind.value == "never_mention"]

    assert {r.id for r in never} == set(NEVER)
    assert all({role.value for role in r.applies_to} == {"fixer", "judge", "writer"} for r in never)
    assert set(NEVER) <= in_hw08
    assert not set(NEVER) & in_hw07
    assert all(r.replaces is None for r in HW08.review_rules.rules)


def test_the_rating_layers_note_accepts_any_name_for_the_business_logic() -> None:
    rule = next(r for r in HW08.review_rules.rules if r.id == "hw08-rating-layers-note")
    text = " ".join(rule.text.split())

    assert "but any name is accepted" in text
    assert "When IRatingBL or RatingBL is missing" not in text
    notes = " ".join(HW08.lenient_notes)
    assert "except Rating, IRatingBL" not in notes


# ---------------------------------------------------------------- 5. earlier items regress


def test_the_items_that_ended_before_hw08_are_not_in_an_hw08_round() -> None:
    in_round, notes, requirements = _round(HW08)
    ended = ("hw04", "hw05", "hw06", "hw07")
    ended_notes = {n.text for a in ALL for n in a.lenient_note_ends if n.until in ended}
    ended_requirements = {r.id for a in ALL for r in a.requirements if r.until in ended}
    ended_rules = {
        r.id
        for rules in (COURSE.rules, *(a.review_rules for a in ALL))
        for r in (*rules.rules, *rules.examples)
        if r.until in ended
    }

    assert ended_notes and ended_requirements and ended_rules
    assert not ended_notes & set(notes)
    assert not ended_requirements & requirements
    assert not ended_rules & in_round


def test_earlier_requirements_without_an_end_are_in_an_hw08_round() -> None:
    _, _, requirements = _round(HW08)

    assert "hw05-methods-async" in requirements
