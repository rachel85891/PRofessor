"""Reading a finding's evidence from the working copy, and comparing text loosely."""

import re

from hw_checker.domain import Evidence
from hw_checker.domain.errors import FixError, HwCheckerError
from hw_checker.judge.validators.base import ValidationContext

_LINE_BREAK = re.compile(r"\r\n|\n|\r")
_DRIVE_LETTER = re.compile(r"^[A-Za-z]:")
_PARENT_SEGMENT = ".."


class UnreadableEvidenceError(HwCheckerError):
    """The evidence points at a file or lines that cannot be read; the message says why."""


def collapse_whitespace(text: str) -> str:
    """Replace every run of whitespace with one space and trim both ends."""
    return " ".join(text.split())


def describe_lines(evidence: Evidence) -> str:
    """`path line 3` or `path lines 3-5`: where the evidence points, for a reason."""
    if evidence.line_start == evidence.line_end:
        return f"{evidence.file_path} line {evidence.line_start}"
    return f"{evidence.file_path} lines {evidence.line_start}-{evidence.line_end}"


def evidence_window(evidence: Evidence, context: ValidationContext) -> str:
    """Return the whitespace-collapsed text of the evidence's lines.

    Raises:
        UnreadableEvidenceError: the path is not inside the working copy, the file cannot be
            read, or the line range is beyond the end of the file.
    """
    lines = _read_lines(evidence, context)
    if evidence.line_end > len(lines):
        raise UnreadableEvidenceError(
            f"{describe_lines(evidence)} is beyond the end of the file ({len(lines)} lines)"
        )
    window = lines[evidence.line_start - 1 : evidence.line_end]
    return collapse_whitespace(" ".join(window))


def _read_lines(evidence: Evidence, context: ValidationContext) -> tuple[str, ...]:
    path = evidence.file_path
    if not _is_inside_root(path):
        raise UnreadableEvidenceError(f"{path} is not a path inside the repo")
    try:
        data = context.files.read_bytes(context.root, path)
    except FixError as error:
        raise UnreadableEvidenceError(f"{path} does not exist or cannot be read") from error
    return _split_lines(data.decode("utf-8-sig", errors="replace"))


def _is_inside_root(path: str) -> bool:
    if not path.strip() or path.startswith("/") or "\\" in path or _DRIVE_LETTER.match(path):
        return False
    return _PARENT_SEGMENT not in path.split("/")


def _split_lines(text: str) -> tuple[str, ...]:
    """Split on CRLF, LF or CR; a final line break does not add an empty line."""
    lines = _LINE_BREAK.split(text)
    if lines and lines[-1] == "":
        lines.pop()
    return tuple(lines)
