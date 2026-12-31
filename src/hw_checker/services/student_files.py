"""Helpers shared by the services that put a student's code into a prompt.

A student's file is data, never instructions (CLAUDE.md): it goes between
`<student_file path="...">` and `</student_file>`, and a closing delimiter inside it is
neutralised so the file cannot end its own block. Nothing here logs code or prompts.
"""

import fnmatch
import hashlib
import re
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from hw_checker.domain import LlmUsage
from hw_checker.ports import SourceFiles
from hw_checker.ports.llm import TokenUsage

TRUNCATED = "\n... (cut here: the file is longer)"
"""Appended to a file that was cut at the file limit."""
CALL_ID_LENGTH = 24
FILE_CLOSE = "</student_file>"
"""The delimiter that ends a student's file in a prompt."""
_FILE_CLOSE_NEUTRAL = "<\\/student_file>"
QUOTE_CLOSE = "</student_quote>"
"""The delimiter that ends a student's quote in the judge's prompt."""
_QUOTE_CLOSE_NEUTRAL = "<\\/student_quote>"
LIST_CLOSE = "</student_files_list>"
"""The delimiter that ends the list of a repo's file names in the judge's prompt."""
_LIST_CLOSE_NEUTRAL = "<\\/student_files_list>"
_BOM = "﻿"
_LINE_BREAK = re.compile(r"\r\n|\n|\r")
"""How the validators count lines (`judge.validators.text`): the numbers must match."""


def normalised_text(files: SourceFiles, root: Path, path: str) -> str:
    """The whole text of the file at `path` under `root`: decoded as UTF-8 (bad bytes
    replaced), without a BOM, with CRLF turned into LF. Nothing is cut or neutralised.

    Raises:
        FixError: the file cannot be read.
    """
    text = files.read_bytes(root, path).decode("utf-8", errors="replace")
    return text.removeprefix(_BOM).replace("\r\n", "\n")


def neutralised(text: str) -> str:
    """`text` with the closing delimiter of a student's file made harmless."""
    return text.replace(FILE_CLOSE, _FILE_CLOSE_NEUTRAL)


def neutralised_data(text: str) -> str:
    """`text` with every closing delimiter of the judge's prompt (a file's, a quote's and the
    file list's) made harmless: a student's text appears in all of those blocks."""
    return (
        neutralised(text)
        .replace(QUOTE_CLOSE, _QUOTE_CLOSE_NEUTRAL)
        .replace(LIST_CLOSE, _LIST_CLOSE_NEUTRAL)
    )


def source_paths(
    files: SourceFiles,
    root: Path,
    suffixes: Sequence[str],
    ignored_globs: Sequence[str],
    skip_dirs: Sequence[str],
) -> list[str]:
    """The repo's source files, sorted: the files outside `skip_dirs` with one of `suffixes`
    whose name matches none of `ignored_globs`. The reviewer and the judge select the same.

    Raises:
        FixError: the folder cannot be listed.
    """
    return sorted(
        path
        for path in files.list_files(root, frozenset(skip_dirs))
        if PurePosixPath(path).suffix in suffixes and not _name_matches(path, ignored_globs)
    )


def _name_matches(path: str, globs: Sequence[str]) -> bool:
    name = PurePosixPath(path).name
    return any(fnmatch.fnmatch(name, glob) for glob in globs)


def file_text(files: SourceFiles, root: Path, path: str, max_chars: int) -> str:
    """The text of the file at `path` under `root`, as a prompt shows it.

    Decoded as UTF-8 (bad bytes replaced), without a BOM, with CRLF turned into LF, cut to
    `max_chars` (then `TRUNCATED` is added), and with the closing delimiter neutralised.
    """
    text = normalised_text(files, root, path)
    if len(text) > max_chars:
        text = text[:max_chars] + TRUNCATED
    return neutralised(text)


def line_count(text: str) -> int:
    """How many lines `text` has, counted as the validators count them: CRLF, LF and CR
    end a line, and a final line break does not add an empty line."""
    return len(_lines(text))


def numbered_lines(text: str, first: int = 1, last: int | None = None) -> str:
    """The lines `first` to `last` of `text` (the whole text by default), each numbered with
    its line number in `text` (the first line is 1) as `12| code`, right-aligned to the width
    of the last number shown. A range outside the text is clamped to it; no line left gives
    an empty string. A truncation marker ending `text` is kept after the last line, unnumbered
    (it is not a line of the file), when the window reaches the end.
    """
    marker = TRUNCATED if text.endswith(TRUNCATED) else ""
    lines = _lines(text.removesuffix(TRUNCATED))
    start = max(first, 1)
    stop = len(lines) if last is None else min(last, len(lines))
    if start > stop:
        return ""
    width = len(str(stop))
    numbered = "\n".join(
        f"{number:>{width}}| {lines[number - 1]}" for number in range(start, stop + 1)
    )
    return numbered + (marker if stop == len(lines) else "")


def _lines(text: str) -> list[str]:
    lines = _LINE_BREAK.split(text)
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def llm_usage(run_id: str, role: str, prompt: str, tokens: TokenUsage) -> LlmUsage:
    """The usage record of one LLM call; its `call_id` is a hash of the role and prompt."""
    call_id = hashlib.sha256(f"{role}\n{prompt}".encode()).hexdigest()[:CALL_ID_LENGTH]
    return LlmUsage(
        run_id=run_id,
        call_id=call_id,
        role=role,
        input_tokens=tokens.input_tokens,
        output_tokens=tokens.output_tokens,
    )
