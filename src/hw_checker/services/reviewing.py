"""Review service: the LLM reviewer's candidate findings for a repo (ADR 0025, design §10).

One call per repo reads the repo's relevant code and proposes candidate findings for the
`code` requirements still `awaiting_reviewer`, plus the ids it looked at. Valid candidates
become `Finding`s (source `llm`); the others are counted as dropped. Nothing here decides
what a report shows: the validators and the judge filter the candidates later. A student's
files go into the prompt as data between `<student_file>` delimiters; nothing is logged
but counts, durations and tokens.
"""

import fnmatch
import hashlib
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from pydantic import ValidationError

from hw_checker.domain import (
    Assignment,
    AssignmentResult,
    Course,
    Evidence,
    Finding,
    FindingSource,
    NotEvaluatedReason,
    Requirement,
    RequirementKind,
    ReviewerCandidate,
    ReviewerOutcome,
    ReviewerReply,
    ReviewRole,
    Severity,
)
from hw_checker.domain.assignment import glob_pattern
from hw_checker.domain.errors import FixError
from hw_checker.ports import LLMClient, SourceFiles, TextTemplates
from hw_checker.services.fixing import applying_assignments, fix_target
from hw_checker.services.review_policy import role_policy
from hw_checker.services.student_files import file_text, llm_usage, numbered_lines

logger = logging.getLogger(__name__)

REVIEWER_ROLE = ReviewRole.REVIEWER.value
REVIEW_TEMPLATE = "reviewer.md.j2"
RULES_TEMPLATE = "review_rules.md.j2"
ID_LENGTH = 16
MAX_NAME_CHARS = 100
"""A requirement id or file name the model wrote is cut to this length in a dropped line."""


@dataclass(frozen=True)
class ReviewerConfig:
    """The reviewer's limits and file selection (`judge_rails` and `llm` in config.yaml)."""

    max_review_chars: int
    max_file_chars: int
    max_prompt_chars: int
    source_suffixes: tuple[str, ...]
    ignored_globs: tuple[str, ...]
    skip_dirs: tuple[str, ...]
    max_findings_per_repo: int
    reply_attempts: int = 1
    """Runs of the reviewer step when its reply cannot be parsed (the graph's RetryPolicy)."""
    cache_salt: str = ""
    """Changes whenever a setting that shapes a reply changes (bootstrap computes it)."""


@dataclass(frozen=True)
class PendingRequirement:
    """A `code` requirement the reviewer is asked about, and its assignment."""

    assignment: Assignment
    requirement: Requirement


class ReviewService:
    """Asks the `reviewer` role about a repo's pending `code` requirements, once per repo."""

    def __init__(
        self,
        llm: LLMClient,
        files: SourceFiles,
        templates: TextTemplates,
        config: ReviewerConfig,
        course: Course,
    ) -> None:
        self._llm = llm
        self._files = files
        self._templates = templates
        self._config = config
        self._course = course

    @property
    def reply_attempts(self) -> int:
        """How many times the reviewer step runs when its reply cannot be parsed."""
        return self._config.reply_attempts

    def cache_key(
        self,
        assignments: Sequence[Assignment],
        results: Sequence[AssignmentResult],
        working_copy: Path,
    ) -> str:
        """The key of the reviewer's reply for this repo: the SHA-256 of the role's cache salt
        and the prompt it would send. The prompt holds everything that decides the reply
        (the files, the pending requirements, the course rules, the template), so the key
        cannot forget an input.

        Raises:
            FixError: the prompt cannot be built within the role's prompt limit.
        """
        prompt = self.prompt(assignments, results, working_copy)
        return hashlib.sha256(f"{self._config.cache_salt}|{prompt}".encode()).hexdigest()

    def pending(
        self, assignments: Sequence[Assignment], results: Sequence[AssignmentResult]
    ) -> tuple[PendingRequirement, ...]:
        """The `code` requirements to review: those of the assignments that apply to the repo
        whose result says `awaiting_reviewer`, in the order of the assignments."""
        by_assignment = {result.assignment_id: result for result in results}
        pending: list[PendingRequirement] = []
        for assignment in applying_assignments(assignments, results):
            result = by_assignment.get(assignment.id)
            if result is None:
                continue
            waiting = {
                entry.requirement_id
                for entry in result.not_evaluated
                if entry.reason is NotEvaluatedReason.AWAITING_REVIEWER
            }
            pending.extend(
                PendingRequirement(assignment, requirement)
                for requirement in assignment.requirements
                if requirement.kind is RequirementKind.CODE and requirement.id in waiting
            )
        return tuple(pending)

    def review(
        self,
        run_id: str,
        assignments: Sequence[Assignment],
        results: Sequence[AssignmentResult],
        working_copy: Path,
    ) -> ReviewerOutcome:
        """One reviewer call for the repo; candidates become findings, the rest is dropped.

        Without pending requirements nothing is asked and the outcome is empty.

        Raises:
            LLMOutputError: the reply could not be read as a `ReviewerReply`.
            LLMError: the call failed.
            FixError: the prompt cannot be built within the role's prompt limit.
        """
        pending = self.pending(assignments, results)
        if not pending:
            return ReviewerOutcome()
        prompt = self.prompt(assignments, results, working_copy, pending)
        reply, tokens = self._llm.complete_with_usage(REVIEWER_ROLE, prompt, ReviewerReply)
        outcome = self._outcome(reply, pending)
        logger.info(
            "Review: %d requirements asked, %d checked, %d candidates, %d findings, %d dropped",
            len(pending),
            len(outcome.checked),
            len(reply.candidates),
            len(outcome.findings),
            len(outcome.dropped),
        )
        return outcome.model_copy(
            update={"usage": llm_usage(run_id, REVIEWER_ROLE, prompt, tokens)}
        )

    def prompt(
        self,
        assignments: Sequence[Assignment],
        results: Sequence[AssignmentResult],
        working_copy: Path,
        pending: Sequence[PendingRequirement] | None = None,
    ) -> str:
        """The reviewer's prompt, within the role's prompt limit: files are shown up to
        `max_review_chars`; when the whole prompt is still too long, files are left out from
        the end. Files left out are listed as not shown.

        Raises:
            FixError: even without any file the prompt is too long, or no selected assignment
                applies to the repo.
        """
        asked = self.pending(assignments, results) if pending is None else tuple(pending)
        shown, omitted = self._files_shown(working_copy, asked)
        target = fix_target(assignments, results)
        questions = _questions(asked)
        while True:
            policy = role_policy(
                self._course,
                target,
                assignments,
                ReviewRole.REVIEWER,
                [file["path"] for file in shown],
                found=(),
            )
            prompt = self._templates.render(
                REVIEW_TEMPLATE,
                {
                    "course": self._course.profile,
                    "assignments": questions,
                    "files": shown,
                    "omitted": omitted,
                    "rules": list(policy.rules),
                    "clarifications": list(policy.clarifications),
                    "max_findings": self._config.max_findings_per_repo,
                },
            )
            if len(prompt) <= self._config.max_prompt_chars:
                return prompt
            if not shown:
                raise FixError(
                    f"The reviewer's prompt is longer than {self._config.max_prompt_chars} "
                    "characters even without the student's files."
                )
            omitted = [shown.pop()["path"], *omitted]

    def _files_shown(
        self, root: Path, asked: Sequence[PendingRequirement]
    ) -> tuple[list[dict[str, str]], list[str]]:
        """The files to show (path and numbered text) and the paths that did not fit."""
        config = self._config
        paths = [
            path
            for path in self._files.list_files(root, frozenset(config.skip_dirs))
            if PurePosixPath(path).suffix in config.source_suffixes
            and not _name_matches(path, config.ignored_globs)
        ]
        patterns = [
            glob_pattern(glob)
            for item in asked
            if item.requirement.concerns is not None
            for glob in item.requirement.concerns.files
        ]
        concerned = sorted(p for p in paths if any(pattern.fullmatch(p) for pattern in patterns))
        ordered = concerned + sorted(set(paths) - set(concerned))
        shown: list[dict[str, str]] = []
        used = 0
        for index, path in enumerate(ordered):
            text = numbered_lines(file_text(self._files, root, path, config.max_file_chars))
            if used + len(text) > config.max_review_chars:
                return shown, ordered[index:]
            shown.append({"path": path, "text": text})
            used += len(text)
        return shown, []

    def _outcome(
        self, reply: ReviewerReply, pending: Sequence[PendingRequirement]
    ) -> ReviewerOutcome:
        by_id = {item.requirement.id: item for item in pending}
        findings: list[Finding] = []
        dropped: list[str] = []
        for candidate in reply.candidates:
            converted = _finding(candidate, by_id)
            if isinstance(converted, Finding):
                findings.append(converted)
            else:
                dropped.append(converted)
        findings, over = _within_limit(findings, self._config.max_findings_per_repo)
        dropped.extend(
            f"Dropped a candidate for `{finding.requirement_id}` in "
            f"`{_short(finding.evidence.file_path if finding.evidence else '')}`: "
            f"over the limit of {self._config.max_findings_per_repo} per repo."
            for finding in over
        )
        checked = tuple(dict.fromkeys(item for item in reply.checked if item in by_id))
        return ReviewerOutcome(findings=tuple(findings), checked=checked, dropped=tuple(dropped))


def _questions(asked: Sequence[PendingRequirement]) -> list[dict[str, object]]:
    """The requirements the prompt asks about, grouped by assignment, in order."""
    entries: dict[str, list[dict[str, object]]] = {}
    for item in asked:
        requirement = item.requirement
        concerns = requirement.concerns
        entries.setdefault(item.assignment.id, []).append(
            {
                "id": requirement.id,
                "severity": requirement.severity.value,
                "title": requirement.title,
                "description": requirement.description,
                "guidance": requirement.reviewer_guidance,
                "alternatives": list(requirement.allowed_alternatives),
                "lenient_notes": list(requirement.lenient_notes),
                "files": list(concerns.files) if concerns else [],
                "roles": list(concerns.roles) if concerns else [],
            }
        )
    assignments = {item.assignment.id: item.assignment for item in asked}
    return [
        {
            "title": assignments[assignment_id].title,
            "lenient_notes": list(assignments[assignment_id].lenient_notes),
            "requirements": requirements,
        }
        for assignment_id, requirements in entries.items()
    ]


def _name_matches(path: str, globs: Sequence[str]) -> bool:
    name = PurePosixPath(path).name
    return any(fnmatch.fnmatch(name, glob) for glob in globs)


def _short(name: str) -> str:
    return name if len(name) <= MAX_NAME_CHARS else name[:MAX_NAME_CHARS] + "..."


def _finding(candidate: ReviewerCandidate, by_id: dict[str, PendingRequirement]) -> Finding | str:
    """The candidate as a finding, or the dropped line saying why it cannot be one."""
    where = f"`{_short(candidate.requirement_id)}` in `{_short(candidate.file)}`"
    item = by_id.get(candidate.requirement_id)
    if item is None:
        return f"Dropped a candidate for {where}: not a requirement that was asked about."
    try:
        severity = Severity(candidate.severity.strip().lower())
    except ValueError:
        return f"Dropped a candidate for {where}: unknown severity."
    if candidate.line_start < 1 or candidate.line_end < candidate.line_start:
        return f"Dropped a candidate for {where}: bad line range."
    if not candidate.quote.strip():
        return f"Dropped a candidate for {where}: empty quote."
    try:
        evidence = Evidence(
            file_path=candidate.file,
            line_start=candidate.line_start,
            line_end=candidate.line_end,
            quote=candidate.quote,
        )
        return Finding(
            id=_finding_id(candidate),
            requirement_id=item.requirement.id,
            assignment_id=item.assignment.id,
            severity=min(severity, item.requirement.severity),
            message_en=candidate.message,
            evidence=evidence,
            source=FindingSource.LLM,
            confidence=_clamped(candidate.confidence),
        )
    except ValidationError:
        return f"Dropped a candidate for {where}: invalid file path or message."


def _finding_id(candidate: ReviewerCandidate) -> str:
    key = "|".join(
        (
            "llm",
            candidate.requirement_id,
            candidate.file,
            str(candidate.line_start),
            str(candidate.line_end),
            candidate.quote,
        )
    )
    return f"{candidate.requirement_id}-{hashlib.sha256(key.encode()).hexdigest()[:ID_LENGTH]}"


def _clamped(confidence: float) -> float:
    return 0.0 if math.isnan(confidence) else min(max(confidence, 0.0), 1.0)


def _within_limit(findings: list[Finding], limit: int) -> tuple[list[Finding], list[Finding]]:
    """The findings to keep (the highest severity, then confidence, in reply order) and
    those over `limit`."""
    if len(findings) <= limit:
        return findings, []
    ranked = sorted(
        range(len(findings)),
        key=lambda i: (findings[i].severity.rank, findings[i].confidence),
        reverse=True,
    )
    kept = set(ranked[:limit])
    return (
        [f for i, f in enumerate(findings) if i in kept],
        [f for i, f in enumerate(findings) if i not in kept],
    )
