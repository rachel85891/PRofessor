"""A generic code-pattern check: a pattern that must appear nowhere, or at least once.

The mechanism is here; the patterns, roles and wording are each requirement's params (ADR
0023). Patterns are matched on code (comments and string contents masked), on the text
inside string literals, or on both. A pattern may hold placeholders, replaced before
matching by names the repo declares, so it speaks only about those: `{dbset}` (the
`DbSet<T>` properties), `{dbset_types}` (their `T`) and `{role_types:<role>}` (the types
declared in the projects of a role `roles` defines). A pattern with a named group `type`
shows only that group in a finding, and `message` replaces the finding's wording. The
architecture evidence is needed for `roles`/`in` and for a placeholder only: a check that
uses neither runs from the files alone.

A placeholder with no value (no `DbSet`, or no type in that role) stands for a token that
never matches, `(?!)`. A pattern that looks for those names then matches nothing, and a
pattern that holds one in a negative lookahead (`(?!{dbset_types}\b)`, "any type but
those") matches every type, so it still reports in a repo with no `DbSet`.
"""

import re
import string
from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from hw_checker.checks.deterministic.findings import deterministic_finding
from hw_checker.checks.deterministic.layer_support import (
    Problem,
    Role,
    joined,
    line_evidence,
    make_finding,
    read_evidence,
    signals_of,
    subject,
)
from hw_checker.checks.deterministic.layers import Layers, Roles, layers
from hw_checker.checks.deterministic.messages import (
    PATTERN_FOUND,
    PATTERN_MISSING,
    PATTERN_SCOPE_FILES,
    PATTERN_SCOPE_ROLES,
    PATTERN_WHERE,
    Localized,
    MessageTemplate,
)
from hw_checker.checks.deterministic.repository import (
    Suffix,
    checked_files,
    code,
    read_source,
)
from hw_checker.checks.deterministic.source_text import SourceScan, scan_source
from hw_checker.checks.registry import CheckResult, check
from hw_checker.domain import (
    ArchitectureEvidence,
    ArchitectureSignalKind,
    CheckInput,
    NotEvaluatedReason,
)
from hw_checker.domain.assignment import glob_pattern

PLACEHOLDER = "{dbset}"
"""In a pattern: the names of the repo's `DbSet<T>` properties, as an alternation."""
TYPES_PLACEHOLDER = "{dbset_types}"
"""In a pattern: the `T` of the repo's `DbSet<T>` properties (simple names), as an alternation."""
_PLACEHOLDER = re.compile(r"\{(?:dbset|dbset_types|role_types:(?P<role>\w+))\}")
"""A placeholder: `{role_types:<role>}` is the simple names of the types declared in the
projects of that role."""
TYPE_GROUP = "type"
"""A pattern's named group that a finding shows instead of the whole match."""
MESSAGE_FIELDS = frozenset({"examples", "count"})
NO_NAME = "(?!)"
"""What a placeholder with no value stands for: it matches nothing."""
_DUMMY_NAME = "DbSetName"
MAX_MATCH_CHARS = 80
"""A matched text longer than this is cut in a finding's example."""
_CUT = "…"


def _pattern(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    try:
        re.compile(_PLACEHOLDER.sub(_DUMMY_NAME, value))
    except re.error as error:
        raise ValueError(f"not a valid regular expression ({error})") from error
    return value


def _glob(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


def _message_text(value: str) -> str:
    try:
        fields = {name for _, name, _, _ in string.Formatter().parse(value) if name is not None}
    except ValueError as error:
        raise ValueError(f"not a valid message ({error})") from error
    unknown = fields - MESSAGE_FIELDS
    if not value.strip() or unknown:
        raise ValueError(
            "must not be blank"
            if not value.strip()
            else f"may only use {{examples}} and {{count}}, not {', '.join(sorted(unknown))}"
        )
    return value


Pattern = Annotated[str, AfterValidator(_pattern)]
PathGlob = Annotated[str, AfterValidator(_glob)]
MessageText = Annotated[str, AfterValidator(_message_text)]


class PatternMessage(BaseModel):
    """The wording of a `must: absent` finding, in both languages; `{examples}` (the
    matches, or each pattern's `type` group, with their place) and `{count}` stand for
    what was found."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    he: MessageText
    en: MessageText


class CodePatternsParams(BaseModel):
    """`patterns`: C# regular expressions (`{dbset}` stands for the repo's `DbSet<T>`
    property names); `where`: `code` (comments and strings masked), `strings` (the text
    inside string literals) or `both`; `must`: `absent` (a finding per match) or `present`
    (a finding when nothing matches); `roles` and `in`: search only the projects of the
    `in` roles (`roles` defines them); `suffixes`: the files searched; `exclude_paths`:
    globs of files left out."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    patterns: tuple[Pattern, ...] = Field(min_length=1)
    where: Literal["code", "strings", "both"] = "code"
    must: Literal["absent", "present"] = "absent"
    roles: Roles | None = None
    in_: tuple[Role, ...] = Field(default=(), alias="in")
    suffixes: tuple[Suffix, ...] = Field(default=(".cs",), min_length=1)
    exclude_paths: tuple[PathGlob, ...] = ()
    message: PatternMessage | None = None

    @model_validator(mode="after")
    def _roles_and_in_go_together(self) -> Self:
        if self.in_ and self.roles is None:
            raise ValueError("`in` names roles, so `roles` must define them")
        if self.roles is not None and not self.in_ and not self.placeholder_roles:
            raise ValueError("`roles` is only used with `in` or `{role_types:<role>}`")
        named = (*self.in_, *self.placeholder_roles)
        unknown = [role for role in named if self.roles is None or role not in self.roles]
        if unknown:
            raise ValueError(f"roles not defined in roles: {', '.join(dict.fromkeys(unknown))}")
        if self.message is not None and self.must != "absent":
            raise ValueError("`message` words the finding of `must: absent`")
        return self

    @property
    def placeholder_roles(self) -> tuple[str, ...]:
        """The roles named by `{role_types:<role>}` in a pattern, each once."""
        found = (m["role"] for pattern in self.patterns for m in _PLACEHOLDER.finditer(pattern))
        return tuple(dict.fromkeys(role for role in found if role))

    @property
    def uses_placeholders(self) -> bool:
        """Whether a pattern holds a placeholder, which needs the evidence's signals."""
        return any(_PLACEHOLDER.search(pattern) for pattern in self.patterns)

    @property
    def uses_db_sets(self) -> bool:
        """Whether a pattern holds `{dbset}`."""
        return any(PLACEHOLDER in pattern for pattern in self.patterns)


@check(
    "code_patterns",
    CodePatternsParams,
    "A code pattern appears nowhere (must: absent) or at least once (must: present): "
    "patterns are C# regexes matched on code without comments and strings (where: code), on "
    "the text inside string literals (strings) or both. in: roles whose projects are "
    "searched (defined in roles), else every file; suffixes, exclude_paths: globs left out. "
    "{dbset} in a pattern stands for the names of the repo's DbSet<T> properties, {dbset_types} "
    "for their T, {role_types:ROLE} for the types declared in the projects of a role (roles). "
    "A named group (?P<type>...) is all a finding shows of a match; message: {he, en} words the "
    "finding ({examples}, {count}).",
    reads_architecture=True,
)
def code_patterns(check_input: CheckInput, params: CodePatternsParams) -> CheckResult:
    """One finding locating the matches (`absent`), or saying nothing matched (`present`).
    With `in`, a file in no project, or in an unassigned one, is not judged."""
    prepared = _prepare(check_input, params)
    if isinstance(prepared, NotEvaluatedReason):
        return prepared
    patterns, found_layers = prepared
    excluded = [glob_pattern(glob) for glob in params.exclude_paths]
    suffixes = tuple(suffix.lower() for suffix in params.suffixes)
    problems: list[Problem] = []
    for path in checked_files(check_input):
        if not path.lower().endswith(suffixes) or any(g.fullmatch(path) for g in excluded):
            continue
        if params.in_ and found_layers is not None and found_layers.role_of(path) not in params.in_:
            continue
        text = read_source(check_input.repo_dir, path)
        if text is not None:
            problems += _file_problems(path, scan_source(text), patterns, params.where)
    fields = {"where": PATTERN_WHERE[params.where], "scope": _scope(params)}
    if params.must == "present":
        if problems:
            return ()
        message = PATTERN_MISSING.render(**fields)
        return (deterministic_finding(check_input, message, [message.en, *params.patterns]),)
    located = problems[0] if problems else None
    quoted = line_evidence(check_input, located) if located else None
    return make_finding(check_input, _template(params), problems, quoted, **fields)


def _prepare(
    check_input: CheckInput, params: CodePatternsParams
) -> tuple[list[re.Pattern[str]], Layers | None] | NotEvaluatedReason:
    """The compiled patterns (a placeholder with no value is `(?!)`) and the projects by
    role, or why the check is not evaluated."""
    evidence: ArchitectureEvidence | None = None
    if params.in_ or params.uses_placeholders:
        evidence = read_evidence(check_input, signals=params.uses_placeholders)
        if evidence is None:
            return NotEvaluatedReason.EVIDENCE_UNAVAILABLE
    found_layers = None
    if evidence is not None and params.roles is not None:
        found_layers = layers(evidence, params.roles)
        if found_layers.missing(params.in_):
            return NotEvaluatedReason.DEPENDENCY_FAILED
    names = _db_set_names(evidence) if params.uses_db_sets and evidence is not None else ()
    values = _type_values(evidence, found_layers, params) if evidence is not None else {}
    return _compiled(params.patterns, names, values), found_layers


def _db_set_names(evidence: ArchitectureEvidence) -> tuple[str, ...]:
    signals = signals_of(evidence, ArchitectureSignalKind.DB_SET_PROPERTY)
    return tuple(sorted({signal.name for signal in signals if signal.name}))


def _type_values(
    evidence: ArchitectureEvidence, found_layers: Layers | None, params: CodePatternsParams
) -> dict[str, tuple[str, ...]]:
    """The values of `{dbset_types}` and of each `{role_types:<role>}` the patterns hold."""
    values: dict[str, tuple[str, ...]] = {}
    db_sets = signals_of(evidence, ArchitectureSignalKind.DB_SET_PROPERTY)
    values[TYPES_PLACEHOLDER] = tuple(sorted({subject(signal) for signal in db_sets} - {""}))
    declarations = signals_of(evidence, ArchitectureSignalKind.TYPE_DECLARATION)
    for role in params.placeholder_roles:
        declared = {
            subject(signal)
            for signal in declarations
            if found_layers is not None and found_layers.role_of(signal.file_path) == role
        }
        values[role_types_placeholder(role)] = tuple(sorted(declared - {""}))
    return values


def role_types_placeholder(role: str) -> str:
    return f"{{role_types:{role}}}"


def _compiled(
    patterns: tuple[str, ...],
    names: tuple[str, ...],
    values: Mapping[str, tuple[str, ...]] | None = None,
) -> list[re.Pattern[str]]:
    """Each pattern with its placeholders replaced (`{dbset}` by `names`, the others by
    `values`): the names escaped and joined with `|`, or `(?!)` when there are none."""
    known = {PLACEHOLDER: names, **(values or {})}
    return [
        re.compile(_PLACEHOLDER.sub(lambda m: _alternation(known.get(m[0], ())), p))
        for p in patterns
    ]


def _alternation(names: tuple[str, ...]) -> str:
    return "|".join(re.escape(name) for name in names) or NO_NAME


def _file_problems(
    path: str, scan: SourceScan, patterns: list[re.Pattern[str]], where: str
) -> list[Problem]:
    found: list[tuple[int, str]] = []
    if where in ("code", "both"):
        found += _matches(scan.masked, 0, patterns)
    if where in ("strings", "both"):
        found += _string_matches(scan, patterns)
    return [
        Problem(_example(matched), path, scan.line_of(offset)) for offset, matched in sorted(found)
    ]


def _matches(text: str, base: int, patterns: list[re.Pattern[str]]) -> list[tuple[int, str]]:
    """(offset, matched text) of each non-empty match; `base` is where `text` starts. A
    pattern with a `type` group that took part in the match gives that group alone."""
    found: list[tuple[int, str]] = []
    for pattern in patterns:
        for match in pattern.finditer(text):
            if not match.group(0):
                continue
            shown = TYPE_GROUP if TYPE_GROUP in pattern.groupindex and match[TYPE_GROUP] else 0
            found.append((base + match.start(shown), match.group(shown)))
    return found


def _string_matches(scan: SourceScan, patterns: list[re.Pattern[str]]) -> list[tuple[int, str]]:
    """Matches in each literal's fixed parts; a part's offset is searched in the file from
    the end of the one before it (an interpolation's hole is not read)."""
    found: list[tuple[int, str]] = []
    for literal in scan.literals:
        cursor = literal.start
        for part in literal.parts:
            if not part:
                continue
            at = scan.text.find(part, cursor, literal.end)
            if at >= 0:
                cursor = at + len(part)
            found += _matches(part, max(at, literal.start), patterns)
    return found


def _example(matched: str) -> Localized:
    text = " ".join(matched.split())
    if len(text) > MAX_MATCH_CHARS:
        text = text[: MAX_MATCH_CHARS - 1] + _CUT
    return Localized(he=code(text), en=code(text))


def _template(params: CodePatternsParams) -> MessageTemplate:
    """The finding's wording: the requirement's `message`, else the generic one."""
    if params.message is None:
        return PATTERN_FOUND
    return MessageTemplate(name="PATTERN_CUSTOM", he=params.message.he, en=params.message.en)


def _scope(params: CodePatternsParams) -> Localized:
    if not params.in_:
        return PATTERN_SCOPE_FILES.render()
    return PATTERN_SCOPE_ROLES.render(roles=joined(params.in_))
