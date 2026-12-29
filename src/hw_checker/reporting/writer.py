"""MarkdownReportWriter: the reviewer's reports as Markdown files, and the counts file.

Files go to `<runs_dir>/<run_id>/reports/`: `<repo_id>.md` per repo, `round.md` and
`counts.csv`. The Markdown comes from the Jinja2 templates in `templates/`.
"""

import csv
import io
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from hw_checker.domain import (
    SCHEMA_DETAIL_PREFIX,
    AssignmentResult,
    DatabaseUse,
    Finding,
    NotEvaluated,
    NotEvaluatedReason,
    RepoRunResult,
    RepoSummary,
    RepoTarget,
    RosterStatus,
    schema_blocks_probes,
)
from hw_checker.domain.errors import StorageError
from hw_checker.domain.judge_diff import CandidateChange, CandidateOutcome, RoundJudgeDiff
from hw_checker.domain.run import CONDITION_REASONS
from hw_checker.ports.reporting import RepoReport, RoundReport, RoundReportFiles
from hw_checker.reporting.wording import (
    FAILURE_KINDS,
    NOT_EVALUATED_REASONS,
    ROSTER_STATUS_TEXT,
    SCHEMA_UNAVAILABLE,
    SEVERITY_ORDER,
    database_note,
    describe_checked_commit,
    describe_database_cause,
    describe_database_counts,
    describe_held_back,
    describe_roster_counts,
)

TEMPLATES_DIR = Path(__file__).parent / "templates"
REPORTS_FOLDER = "reports"
ROUND_REPORT = "round.md"
COUNTS_FILE = "counts.csv"
JUDGE_DIFF_REPORT = "judge_diff.md"
EDITED_REPORT_SUFFIX = ".edited"
"""`<repo_id>.edited.md`: the report regenerated after edits, next to the graph's own."""
SHORT_SHA_LENGTH = 7
UNKNOWN_REQUIREMENT = "(requirement not in the round's assignments)"
NOT_SAVED = "not saved"
COUNTS_COLUMNS = (
    "student",
    "partner",
    "repo",
    "status",
    "critical",
    "major",
    "minor",
    "not_evaluated",
    "report",
    "round_status",
)
LEGACY_COUNTS_COLUMNS = COUNTS_COLUMNS[:-1]
"""The counts file's columns of a round whose summary has no roster data: no `round_status`."""
CSV_ENCODING = "utf-8-sig"
"""UTF-8 with a BOM, so Excel shows Hebrew names."""
_BACKTICKS = re.compile(r"`+")


@dataclass(frozen=True)
class _SummaryRow:
    label: str
    count: int
    share: str


@dataclass(frozen=True)
class _DiffItem:
    change: CandidateChange
    title: str

    @property
    def severity(self) -> str:
        change = self.change
        if change.lowered:
            return f"{change.original_severity.value} → {change.severity.value}"
        return change.severity.value

    @property
    def reason(self) -> str:
        """The verdict's reason on one line, for a candidate that was rejected."""
        rejected = self.change.outcome in _REJECTED
        return " ".join((self.change.reason or "").split()) if rejected else ""


@dataclass(frozen=True)
class _DiffSection:
    label: str
    items: tuple[_DiffItem, ...]
    ids_only: bool = False
    """The section lists the requirement ids only (the accepted ones, unchanged)."""

    @property
    def count(self) -> int:
        return len(self.items)

    @property
    def requirement_ids(self) -> list[str]:
        return [item.change.requirement_id for item in self.items]


@dataclass(frozen=True)
class _DiffRepo:
    repo_id: str
    sections: tuple[_DiffSection, ...]


_REJECTED = frozenset({CandidateOutcome.REJECTED_BY_VALIDATOR, CandidateOutcome.REJECTED_BY_JUDGE})

_WITHOUT_COUNTS = frozenset({RosterStatus.NOT_STARTED, RosterStatus.NOT_IN_RUN})
"""A repo whose task was not started, or that was not in the run, has no counts to show."""


@dataclass(frozen=True)
class _FindingItem:
    finding: Finding
    title: str


@dataclass(frozen=True)
class _SeveritySection:
    label: str
    items: tuple[_FindingItem, ...]


@dataclass(frozen=True)
class _NotEvaluatedItem:
    requirement_id: str
    title: str
    reason: str
    reason_id: str
    detail: str


@dataclass(frozen=True)
class _AssignmentLine:
    assignment_id: str
    reason_id: str
    """Empty when the assignment was checked."""
    detail: str


@dataclass(frozen=True)
class _RoundRow:
    repo: RepoTarget
    partner: str | None
    line: RepoSummary | None
    round_status: RosterStatus | None = None
    """None in a round whose summary has no roster data (no round status is shown)."""

    @property
    def status(self) -> str:
        if self.round_status is RosterStatus.NOT_IN_RUN:
            return ""
        return NOT_SAVED if self.line is None else self.line.status.value

    @property
    def round_status_text(self) -> str:
        return "" if self.round_status is None else ROSTER_STATUS_TEXT[self.round_status]

    @property
    def round_status_value(self) -> str:
        return "" if self.round_status is None else self.round_status.value

    @property
    def has_counts(self) -> bool:
        """Whether the row shows finding counts: a repo that was checked, or failed."""
        return self.line is not None and self.round_status not in _WITHOUT_COUNTS

    @property
    def has_report(self) -> bool:
        return self.round_status is not RosterStatus.NOT_IN_RUN

    @property
    def report_name(self) -> str:
        if self.line is None or self.line.report_path is None:
            return ""
        return self.line.report_path.name


class MarkdownReportWriter:
    """`ReportWriter` that renders Markdown reports from templates into the run's folder."""

    def __init__(self, runs_dir: Path) -> None:
        self._runs_dir = runs_dir
        self._templates = Environment(
            loader=FileSystemLoader(TEMPLATES_DIR),
            autoescape=False,  # Markdown, not HTML
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=True,
        )
        self._templates.filters["cell"] = table_cell
        self._templates.filters["fence"] = code_fence

    def write_repo_report(self, report: RepoReport) -> Path:
        """Write `<repo_id>.md` for one repo, or `<repo_id>.edited.md` for an edited report,
        and return its path.

        Raises:
            StorageError: the report cannot be written.
        """
        repo_run = report.repo_run
        text = self._templates.get_template("repo_report.md.j2").render(
            report=report,
            repo=repo_run.repo,
            execution=repo_run.execution,
            short_sha=(repo_run.commit_sha or "")[:SHORT_SHA_LENGTH],
            checked_commit=(
                None
                if repo_run.checked_commit is None
                else describe_checked_commit(repo_run.checked_commit)
            ),
            failure=_failure(repo_run),
            database=_database(repo_run),
            sections=_sections(report),
            assignments=[_assignment_line(result) for result in repo_run.assignment_results],
            not_evaluated=_not_evaluated(report),
        )
        suffix = EDITED_REPORT_SUFFIX if report.edited else ""
        path = self._reports_dir(report.run_id) / f"{repo_run.repo.repo_id}{suffix}.md"
        _write(path, _markdown(text))
        return path

    def write_round_report(self, report: RoundReport) -> RoundReportFiles:
        """Write `round.md` and `counts.csv` for the round and return their paths.

        Raises:
            StorageError: the files cannot be written.
        """
        summary = report.summary
        rows = _round_rows(report)
        text = self._templates.get_template("round_report.md.j2").render(
            summary=summary,
            started=(
                summary.started_at.strftime("%Y-%m-%d %H:%M %Z")
                if summary.started_at
                else "unknown"
            ),
            rows=rows,
            roster_line=describe_roster_counts(summary.roster_counts) if summary.roster else "",
            database=describe_database_counts(summary.database_counts),
            roster_warnings=report.roster_warnings,
            publications=[row for row in rows if row.line and row.line.publication],
            unknown_conditions=[
                item for row in rows if row.line for item in row.line.unknown_conditions
            ],
        )
        reports_dir = self._reports_dir(summary.run_id)
        round_report = reports_dir / ROUND_REPORT
        counts_file = reports_dir / COUNTS_FILE
        _write(round_report, _markdown(text))
        _write(counts_file, _counts_csv(rows, bool(summary.roster)).encode(CSV_ENCODING))
        return RoundReportFiles(
            reports_dir=reports_dir, round_report=round_report, counts_file=counts_file
        )

    def write_judge_diff(self, run_id: str, diff: RoundJudgeDiff) -> Path:
        """Write `judge_diff.md` for the round and return its path.

        Raises:
            StorageError: the file cannot be written.
        """
        text = self._templates.get_template("judge_diff.md.j2").render(
            diff=diff,
            summary=_summary_rows(diff),
            repos=[
                _diff_repo(repo.repo_id, repo.candidates, diff)
                for repo in diff.repos
                if repo.candidates
            ],
        )
        path = self._reports_dir(run_id) / JUDGE_DIFF_REPORT
        _write(path, _markdown(text))
        return path

    def write_diff(self, run_id: str, repo_id: str, diff: str) -> Path:
        """Write `<repo_id>.diff` (the proposal's changes, as UTF-8) and return its path.

        Raises:
            StorageError: the file cannot be written.
        """
        path = self._reports_dir(run_id) / f"{repo_id}.diff"
        _write(path, diff.encode("utf-8"))
        return path

    def _reports_dir(self, run_id: str) -> Path:
        return self._runs_dir / run_id / REPORTS_FOLDER


def table_cell(value: object) -> str:
    """`value` as one Markdown table cell: on one line, with `|` escaped."""
    return " ".join(str(value).split()).replace("|", "\\|")


def code_fence(text: str) -> str:
    """A backtick fence longer than any run of backticks in `text`, so it cannot close early."""
    longest = max((len(run) for run in _BACKTICKS.findall(text)), default=0)
    return "`" * max(3, longest + 1)


def _summary_rows(diff: RoundJudgeDiff) -> list[_SummaryRow]:
    totals, rates = diff.totals, diff.rates
    rows = [
        ("Candidates", totals.candidates, None),
        ("Rejected by the validators", totals.rejected_by_validator, rates.rejected_by_validator),
        ("Rejected by the judge", totals.rejected_by_judge, rates.rejected_by_judge),
        ("Lowered", totals.lowered, rates.lowered),
        ("Reworded", totals.reworded, rates.reworded),
        ("Accepted unchanged", totals.accepted_unchanged, rates.accepted_unchanged),
        ("Not judged", totals.not_judged, rates.not_judged),
    ]
    return [
        _SummaryRow(label, count, "" if rate is None else f"{rate:.1%}")
        for label, count, rate in rows
    ]


def _diff_repo(
    repo_id: str, candidates: tuple[CandidateChange, ...], diff: RoundJudgeDiff
) -> _DiffRepo:
    def items(keep: Callable[[CandidateChange], bool]) -> tuple[_DiffItem, ...]:
        return tuple(
            _DiffItem(
                change, diff.requirement_titles.get(change.requirement_id, UNKNOWN_REQUIREMENT)
            )
            for change in candidates
            if keep(change)
        )

    def outcome(wanted: CandidateOutcome) -> Callable[[CandidateChange], bool]:
        return lambda change: change.outcome is wanted

    accepted = CandidateOutcome.ACCEPTED
    sections = (
        _DiffSection(
            "Rejected by the validators", items(outcome(CandidateOutcome.REJECTED_BY_VALIDATOR))
        ),
        _DiffSection("Rejected by the judge", items(outcome(CandidateOutcome.REJECTED_BY_JUDGE))),
        _DiffSection("Lowered", items(lambda change: change.lowered)),
        _DiffSection("Reworded", items(lambda change: change.reworded)),
        _DiffSection("Not judged", items(outcome(CandidateOutcome.NOT_JUDGED))),
        _DiffSection(
            "Accepted unchanged",
            items(
                lambda change: (
                    change.outcome is accepted and not change.lowered and not change.reworded
                )
            ),
            ids_only=True,
        ),
    )
    return _DiffRepo(repo_id, tuple(section for section in sections if section.items))


def _failure(repo_run: RepoRunResult) -> str | None:
    execution = repo_run.execution
    if execution is None or execution.failure_kind is None:
        return None
    return FAILURE_KINDS[execution.failure_kind]


def _database(repo_run: RepoRunResult) -> tuple[str, ...]:
    """The lines of the "Database" section: none when the run recorded no database use."""
    use = _database_use(repo_run)
    return () if use is None else database_note(use)


def _database_use(repo_run: RepoRunResult) -> DatabaseUse | None:
    return repo_run.execution.database_use if repo_run.execution else None


def _title(report: RepoReport, requirement_id: str) -> str:
    return report.requirement_titles.get(requirement_id, UNKNOWN_REQUIREMENT)


def _sections(report: RepoReport) -> list[_SeveritySection]:
    findings = [
        finding for result in report.repo_run.assignment_results for finding in result.findings
    ]
    sections = []
    for severity in SEVERITY_ORDER:
        items = tuple(
            _FindingItem(finding, _title(report, finding.requirement_id))
            for finding in findings
            if finding.severity is severity
        )
        if items:
            sections.append(_SeveritySection(severity.value.capitalize(), items))
    return sections


def _assignment_line(result: AssignmentResult) -> _AssignmentLine:
    entry = result.not_checked
    if entry is None:
        return _AssignmentLine(result.assignment_id, "", "")
    return _AssignmentLine(result.assignment_id, entry.reason.value, entry.detail)


def _not_evaluated(report: RepoReport) -> list[_NotEvaluatedItem]:
    """The requirements not evaluated, except those of an assignment that was not checked
    at all (the assignments' list says why). One held back for the requirements it needs
    names them, and says whether each failed or was not checked."""
    results = report.repo_run.assignment_results
    not_checked = {entry.requirement_id for result in results for entry in result.not_evaluated}
    use = _database_use(report.repo_run)
    return [
        _NotEvaluatedItem(
            entry.requirement_id,
            _title(report, entry.requirement_id),
            _reason(entry, not_checked, use),
            entry.reason.value,
            entry.detail,
        )
        for result in report.repo_run.assignment_results
        for entry in result.not_evaluated
        if entry.reason not in CONDITION_REASONS
    ]


def _reason(entry: NotEvaluated, not_checked: set[str], use: DatabaseUse | None) -> str:
    """The sentence for why `entry` was not checked; one not evaluated because the
    app could not reach its database also says what the checker did about the database."""
    if entry.reason is NotEvaluatedReason.DEPENDENCY_FAILED:
        held_back = describe_held_back(entry.detail, not_checked)
        if held_back:
            return held_back
    sentence = NOT_EVALUATED_REASONS.get(entry.reason, "")
    if entry.reason is NotEvaluatedReason.DATABASE_UNAVAILABLE and use is not None:
        if entry.detail.startswith(SCHEMA_DETAIL_PREFIX) and schema_blocks_probes(use):
            sentence = SCHEMA_UNAVAILABLE
        return f"{sentence} {describe_database_cause(use)}"
    return sentence


def _round_rows(report: RoundReport) -> list[_RoundRow]:
    """The round's rows: the whole roster when the summary has it, else the run's repos."""
    summary = report.summary
    if summary.roster:
        return [
            _RoundRow(row.entry.repo, row.entry.partner, row.line, row.status)
            for row in summary.roster_rows
        ]
    lines = {line.repo_id: line for line in summary.repos}
    return [
        _RoundRow(repo, report.partners.get(repo.repo_id), lines.get(repo.repo_id))
        for repo in report.repos
    ]


def _counts_csv(rows: list[_RoundRow], with_round_status: bool) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COUNTS_COLUMNS if with_round_status else LEGACY_COUNTS_COLUMNS)
    for row in rows:
        line = row.line
        counts = (
            [line.critical, line.major, line.minor, line.not_evaluated]
            if line is not None and row.has_counts
            else ["", "", "", ""]
        )
        cells = [
            row.repo.student.name,
            row.partner or "",
            row.repo.url,
            row.status,
            *counts,
            row.report_name,
        ]
        writer.writerow([*cells, row.round_status_value] if with_round_status else cells)
    return buffer.getvalue()


def _markdown(text: str) -> bytes:
    """The rendered Markdown, ending in exactly one newline, as UTF-8."""
    return (text.rstrip("\n") + "\n").encode("utf-8")


def _write(path: Path, data: bytes) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    except OSError as error:
        raise StorageError(f"Cannot write the report {path.name}: {error}") from error
