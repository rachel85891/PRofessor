"""Judge service: the LLM judge's verdicts on the candidates that passed validation
(ADR 0025, design §10).

One call per repo. The judge sees each candidate under a label (`c1`, `c2`, ...; the real
finding ids never go to the model), with its requirement and the code around its evidence,
and decides: accept, accept with a lower severity, accept with a reworded message, or reject.
It can never raise a severity. A student's code goes into the prompt as data between
`<student_file>` delimiters; nothing is logged but counts, durations and tokens.
"""

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from hw_checker.domain import (
    Assignment,
    AssignmentResult,
    Course,
    Finding,
    JudgedFinding,
    JudgeOutcome,
    JudgeReply,
    JudgeVerdictItem,
    Requirement,
    ReviewRole,
    Severity,
    Verdict,
)
from hw_checker.domain.errors import FixError
from hw_checker.ports import LLMClient, SourceFiles, TextTemplates
from hw_checker.services.fixing import applying_assignments
from hw_checker.services.student_files import (
    line_count,
    llm_usage,
    neutralised_data,
    normalised_text,
    numbered_lines,
    source_paths,
)

logger = logging.getLogger(__name__)

JUDGE_ROLE = ReviewRole.JUDGE.value
JUDGE_TEMPLATE = "judge.md.j2"
TECHNIQUES = "{techniques}"
"""In the course's `taught_so_far`: the assignment's taught techniques, comma-separated."""
ACCEPT = "accept"
REJECT = "reject"
MAX_REASON_CHARS = 300
"""A reason the judge wrote is cut to this length."""
MAX_MESSAGE_CHARS = 400
"""A reworded message longer than this is ignored (the finding keeps its own text)."""
MAX_LABEL_CHARS = 20
"""A label the model wrote is cut to this length in a dropped line."""
NO_REJECT_REASON = "The judge gave no reason."
NO_ACCEPT_REASON = "Accepted."


@dataclass(frozen=True)
class JudgeConfig:
    """The judge's limits (`llm` and `judge_rails` in config.yaml)."""

    max_prompt_chars: int
    context_lines: int
    """Lines of code shown above and below each candidate's evidence when the whole file is
    not shown."""
    max_file_chars: int
    """A file with at most this many characters is shown whole."""
    max_context_chars: int
    """The budget for the whole files in one prompt."""
    max_listed_files: int
    """The repo's source file names listed in the prompt."""
    source_suffixes: tuple[str, ...]
    ignored_globs: tuple[str, ...]
    skip_dirs: tuple[str, ...]
    reply_attempts: int = 1
    """Runs of the judge step when its reply cannot be parsed (the graph's RetryPolicy)."""
    cache_salt: str = ""
    """Changes whenever a setting that shapes a reply changes (bootstrap computes it)."""


class JudgeService:
    """Asks the `judge` role about a repo's validated candidates, once per repo."""

    def __init__(
        self,
        llm: LLMClient,
        files: SourceFiles,
        templates: TextTemplates,
        config: JudgeConfig,
        course: Course,
    ) -> None:
        self._llm = llm
        self._files = files
        self._templates = templates
        self._config = config
        self._course = course

    @property
    def reply_attempts(self) -> int:
        """How many times the judge step runs when its reply cannot be parsed."""
        return self._config.reply_attempts

    def cache_key(
        self,
        assignments: Sequence[Assignment],
        results: Sequence[AssignmentResult],
        working_copy: Path,
        candidates: Sequence[Finding],
    ) -> str:
        """The key of the judge's reply for these candidates: the SHA-256 of the role's cache
        salt and the prompt it would send. The prompt holds the candidates, their
        requirements and the code around them, so a changed reviewer reply changes the key.

        Raises:
            FixError: the prompt is longer than the role's prompt limit.
        """
        prompt = self.prompt(assignments, results, working_copy, candidates)
        return hashlib.sha256(f"{self._config.cache_salt}|{prompt}".encode()).hexdigest()

    def judge(
        self,
        run_id: str,
        assignments: Sequence[Assignment],
        results: Sequence[AssignmentResult],
        working_copy: Path,
        candidates: Sequence[Finding],
    ) -> JudgeOutcome:
        """One judge call for the repo; each decided candidate becomes a `JudgedFinding`.

        Without candidates nothing is asked and the outcome is empty.

        Raises:
            LLMOutputError: the reply could not be read as a `JudgeReply`.
            LLMError: the call failed.
            FixError: the prompt cannot be built within the role's prompt limit.
        """
        if not candidates:
            return JudgeOutcome()
        prompt = self.prompt(assignments, results, working_copy, candidates)
        reply, tokens = self._llm.complete_with_usage(JUDGE_ROLE, prompt, JudgeReply)
        outcome = _outcome(reply, candidates)
        logger.info(
            "Judge: %d candidates, %d items, %d verdicts, %d dropped",
            len(candidates),
            len(reply.verdicts),
            len(outcome.verdicts),
            len(outcome.dropped),
        )
        return outcome.model_copy(update={"usage": llm_usage(run_id, JUDGE_ROLE, prompt, tokens)})

    def prompt(
        self,
        assignments: Sequence[Assignment],
        results: Sequence[AssignmentResult],
        working_copy: Path,
        candidates: Sequence[Finding],
    ) -> str:
        """The judge's prompt: each candidate labelled `c1`, `c2`, ... with its requirement
        and quote, then each file the candidates are in once (whole when it fits, else the
        numbered windows around the evidence), then the repo's source file names.

        Raises:
            FixError: the prompt is longer than the role's prompt limit even with windows only.
        """
        applying = applying_assignments(assignments, results)
        labelled = _labelled(candidates)
        cards = {
            label: self._card(label, candidate, applying) for label, candidate in labelled.items()
        }
        sources = self._sources(labelled, working_copy)
        listing = self._listing(working_copy)
        whole = self._whole_files(sources)
        while True:
            prompt = self._templates.render(
                JUDGE_TEMPLATE, _slots(self._course.profile, cards, sources, whole, listing)
            )
            if len(prompt) <= self._config.max_prompt_chars:
                return prompt
            if not whole:
                raise FixError(
                    f"The judge's prompt is longer than {self._config.max_prompt_chars} characters."
                )
            whole = whole[:-1]

    def _card(
        self, label: str, finding: Finding, assignments: Sequence[Assignment]
    ) -> dict[str, object]:
        """One candidate as the prompt shows it, without its code."""
        assignment = next((a for a in assignments if a.id == finding.assignment_id), None)
        requirement = _requirement(assignment, finding)
        evidence = finding.evidence
        return {
            "label": label,
            "requirement": _requirement_slots(finding, requirement),
            "assignment_lenient_notes": list(assignment.lenient_notes) if assignment else [],
            "taught": self._taught(assignment),
            "finding": {
                "severity": finding.severity.value,
                "message": finding.message_en,
                "confidence": finding.confidence,
                "file": evidence.file_path if evidence else "",
                "lines": _lines(evidence.line_start, evidence.line_end) if evidence else "",
                "quote": neutralised_data(evidence.quote) if evidence else "",
            },
        }

    def _sources(self, labelled: dict[str, Finding], root: Path) -> list["_Source"]:
        """The readable files the candidates' evidence is in, in order of first appearance,
        each read once, with the window around each candidate's evidence."""
        sources: dict[str, _Source] = {}
        for label, candidate in labelled.items():
            evidence = candidate.evidence
            if evidence is None:
                continue
            if evidence.file_path not in sources:
                text = self._text(root, evidence.file_path)
                if text is None:
                    continue
                sources[evidence.file_path] = _Source(evidence.file_path, text, {})
            source = sources[evidence.file_path]
            source.windows[label] = _window(
                evidence.line_start, evidence.line_end, source.lines, self._config.context_lines
            )
        return list(sources.values())

    def _whole_files(self, sources: Sequence["_Source"]) -> list[str]:
        """The paths shown whole, in order: each file within the file limit, while the
        whole files together stay within the context budget."""
        config = self._config
        whole: list[str] = []
        used = 0
        for source in sources:
            size = len(source.text)
            fits = source.lines and size <= config.max_file_chars
            if fits and used + size <= config.max_context_chars:
                whole.append(source.path)
                used += size
        return whole

    def _listing(self, root: Path) -> dict[str, object]:
        """The repo's source file names as the prompt shows them: the first
        `max_listed_files`, the count of the rest, and whether the repo could be listed."""
        config = self._config
        try:
            paths = source_paths(
                self._files, root, config.source_suffixes, config.ignored_globs, config.skip_dirs
            )
        except FixError:
            return {"available": False, "paths": [], "more": 0}
        listed = paths[: config.max_listed_files]
        return {
            "available": True,
            "paths": [neutralised_data(_one_line(path)) for path in listed],
            "more": len(paths) - len(listed),
        }

    def _text(self, root: Path, path: str) -> str | None:
        """The whole normalised text of the file; None when it cannot be read."""
        try:
            return normalised_text(self._files, root, path)
        except FixError:
            return None

    def _taught(self, assignment: Assignment | None) -> str:
        """What has been taught so far, as the course words it; empty when the course or
        the assignment has nothing to say."""
        phrase = self._course.profile.taught_so_far
        if assignment is None or not assignment.taught_techniques:
            return ""
        return phrase.replace(TECHNIQUES, ", ".join(assignment.taught_techniques)).strip()


@dataclass
class _Source:
    """A file some candidates' evidence is in: its text and, by candidate label, the window
    of lines around that candidate's evidence (None when the evidence is outside the file)."""

    path: str
    text: str
    windows: dict[str, tuple[int, int] | None]

    @property
    def lines(self) -> int:
        return line_count(self.text)


def _window(start: int, end: int, lines: int, context: int) -> tuple[int, int] | None:
    first = max(start - context, 1)
    last = min(end + context, lines)
    return (first, last) if first <= last else None


def _merged(windows: Sequence[tuple[int, int] | None]) -> list[tuple[int, int]]:
    """The windows in line order; those that overlap or touch become one."""
    merged: list[tuple[int, int]] = []
    for first, last in sorted(w for w in windows if w is not None):
        if merged and first <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return merged


def _slots(
    profile: object,
    cards: dict[str, dict[str, object]],
    sources: Sequence[_Source],
    whole: Sequence[str],
    listing: dict[str, object],
) -> dict[str, object]:
    """The template's values: the candidates (with whether their code is shown), the files
    with their blocks, and the repo's file list."""
    files = [
        {"path": neutralised_data(source.path), "blocks": _blocks(source, source.path in whole)}
        for source in sources
    ]
    shown = {
        label: source.path in whole or source.windows[label] is not None
        for source in sources
        for label in source.windows
    }
    candidates = [card | {"shown": shown.get(label, False)} for label, card in cards.items()]
    return {
        "course": profile,
        "candidates": candidates,
        "files": [file for file in files if file["blocks"]],
        "listing": listing,
    }


def _blocks(source: _Source, whole: bool) -> list[dict[str, object]]:
    spans = [(1, source.lines)] if whole else _merged(list(source.windows.values()))
    return [
        {
            "first": first,
            "last": last,
            "text": neutralised_data(numbered_lines(source.text, first, last)),
        }
        for first, last in spans
    ]


def _one_line(name: str) -> str:
    return " ".join(name.splitlines())


def _labelled(candidates: Sequence[Finding]) -> dict[str, Finding]:
    return {f"c{number}": candidate for number, candidate in enumerate(candidates, start=1)}


def _requirement(assignment: Assignment | None, finding: Finding) -> Requirement | None:
    if assignment is None:
        return None
    return next((r for r in assignment.requirements if r.id == finding.requirement_id), None)


def _requirement_slots(finding: Finding, requirement: Requirement | None) -> dict[str, object]:
    if requirement is None:
        return {
            "id": finding.requirement_id,
            "severity": finding.severity.value,
            "title": finding.requirement_id,
            "description": "",
            "guidance": "",
            "alternatives": [],
            "lenient_notes": [],
        }
    return {
        "id": requirement.id,
        "severity": requirement.severity.value,
        "title": requirement.title,
        "description": requirement.description,
        "guidance": requirement.reviewer_guidance,
        "alternatives": list(requirement.allowed_alternatives),
        "lenient_notes": list(requirement.lenient_notes),
    }


def _lines(first: int, last: int) -> str:
    return f"line {first}" if first == last else f"lines {first}-{last}"


def _outcome(reply: JudgeReply, candidates: Sequence[Finding]) -> JudgeOutcome:
    by_label = _labelled(candidates)
    decided: dict[str, JudgedFinding] = {}
    dropped: list[str] = []
    for item in reply.verdicts:
        label = item.candidate.strip()
        shown = _short(label)
        if label not in by_label:
            dropped.append(f"Dropped a judge item for `{shown}`: not a candidate that was asked.")
        elif label in decided:
            dropped.append(
                f"Dropped a judge item for `{shown}`: the candidate was decided already."
            )
        else:
            judged = _judged(item, by_label[label])
            if judged is None:
                dropped.append(f"Dropped a judge item for `{shown}`: unknown decision.")
            else:
                decided[label] = judged
    verdicts = tuple(decided[label] for label in by_label if label in decided)
    return JudgeOutcome(verdicts=verdicts, dropped=tuple(dropped))


def _short(label: str) -> str:
    return label if len(label) <= MAX_LABEL_CHARS else label[:MAX_LABEL_CHARS] + "..."


def _judged(item: JudgeVerdictItem, finding: Finding) -> JudgedFinding | None:
    """The verdict an item gives the candidate; None when its decision is not usable."""
    decision = item.decision.strip().lower()
    reason = item.reason.strip()[:MAX_REASON_CHARS].strip()
    if decision == REJECT:
        return JudgedFinding(
            finding=finding,
            verdict=Verdict.REJECTED,
            reason=reason or NO_REJECT_REASON,
            adjusted_severity=finding.severity,
        )
    if decision != ACCEPT:
        return None
    return JudgedFinding(
        finding=finding,
        verdict=Verdict.ACCEPTED,
        reason=reason or NO_ACCEPT_REASON,
        adjusted_severity=_lowered(item.severity, finding),
        edited_message=_reworded(item.message, finding),
    )


def _lowered(severity: str | None, finding: Finding) -> Severity:
    """The item's severity when it parses and is lower than the finding's; otherwise the
    finding's own (a severity is never raised)."""
    try:
        parsed = Severity((severity or "").strip().lower())
    except ValueError:
        return finding.severity
    return parsed if parsed < finding.severity else finding.severity


def _reworded(message: str | None, finding: Finding) -> str | None:
    """The reworded message when it is non-blank, different and not too long; else None."""
    text = (message or "").strip()
    if not text or text == finding.message_en.strip() or len(text) > MAX_MESSAGE_CHARS:
        return None
    return text
