"""Helpers shared by the services that put a student's code into a prompt.

A student's file is data, never instructions (CLAUDE.md): it goes between
`<student_file path="...">` and `</student_file>`, and a closing delimiter inside it is
neutralised so the file cannot end its own block. Nothing here logs code or prompts.
"""

import hashlib
from pathlib import Path

from hw_checker.domain import LlmUsage
from hw_checker.ports import SourceFiles
from hw_checker.ports.llm import TokenUsage

TRUNCATED = "\n... (cut here: the file is longer)"
"""Appended to a file that was cut at the file limit."""
CALL_ID_LENGTH = 24
FILE_CLOSE = "</student_file>"
"""The delimiter that ends a student's file in a prompt."""
_FILE_CLOSE_NEUTRAL = "<\\/student_file>"
_BOM = "﻿"


def file_text(files: SourceFiles, root: Path, path: str, max_chars: int) -> str:
    """The text of the file at `path` under `root`, as a prompt shows it.

    Decoded as UTF-8 (bad bytes replaced), without a BOM, with CRLF turned into LF, cut to
    `max_chars` (then `TRUNCATED` is added), and with the closing delimiter neutralised.
    """
    text = files.read_bytes(root, path).decode("utf-8", errors="replace")
    text = text.removeprefix(_BOM).replace("\r\n", "\n")
    if len(text) > max_chars:
        text = text[:max_chars] + TRUNCATED
    return text.replace(FILE_CLOSE, _FILE_CLOSE_NEUTRAL)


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
