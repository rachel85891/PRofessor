import pytest

from hw_checker.domain import Finding
from hw_checker.judge.validators.evidence import EvidenceExists
from hw_checker.judge.validators.quote import QuoteMatches
from tests.unit.judge.builders import (
    CONTROLLER,
    context,
    controller_bytes,
    evidence,
    finding,
    unchecked_evidence,
)

LAST_LINE = {"line_start": 8, "line_end": 8, "quote": "}"}
FILES_THAT_PASS = {
    "lf": controller_bytes("\n"),
    "crlf": controller_bytes("\r\n"),
    "bom": controller_bytes(bom=True),
    "bom and crlf": controller_bytes("\r\n", bom=True),
    "no final newline": controller_bytes(final_newline=False),
    "no final newline, crlf": controller_bytes("\r\n", final_newline=False),
}


@pytest.mark.parametrize("name", FILES_THAT_PASS)
def test_evidence_in_any_line_ending_passes(name: str) -> None:
    files = {CONTROLLER: FILES_THAT_PASS[name]}
    candidate = finding(evidence=evidence(**LAST_LINE))

    assert EvidenceExists().validate(candidate, context(files)) is None
    assert QuoteMatches().validate(candidate, context(files)) is None


def test_undecodable_bytes_do_not_crash() -> None:
    files = {CONTROLLER: controller_bytes()[:20] + b"\xff\xfe" + controller_bytes()[20:]}
    candidate = finding(evidence=evidence(**LAST_LINE))

    assert EvidenceExists().validate(candidate, context(files)) is None


BAD_EVIDENCE = {
    "missing file": (evidence(file_path="Shop/Nothing.cs"), "does not exist or cannot be read"),
    "line_end beyond the file": (
        evidence(line_start=8, line_end=9),
        "beyond the end of the file (8 lines)",
    ),
    "line_start beyond the file": (evidence(line_start=20, line_end=21), "beyond the end"),
    "parent segment": (
        unchecked_evidence("../outside.cs"),
        "not a path inside the repo",
    ),
    "inner parent segment": (
        unchecked_evidence("Shop/../../outside.cs"),
        "not a path inside the repo",
    ),
    "absolute path": (unchecked_evidence("/etc/passwd"), "not a path inside the repo"),
    "drive letter": (unchecked_evidence("C:/x/a.cs"), "not a path inside the repo"),
    "backslashes": (unchecked_evidence("Shop\\a.cs"), "not a path inside the repo"),
}


@pytest.mark.parametrize("name", BAD_EVIDENCE)
def test_evidence_that_is_not_there_is_rejected(name: str) -> None:
    bad, expected = BAD_EVIDENCE[name]

    rejection = EvidenceExists().validate(finding(evidence=bad), context())

    assert rejection is not None
    assert rejection.validator == "evidence_exists"
    assert expected in rejection.reason


def test_a_finding_without_evidence_is_rejected() -> None:
    candidate = Finding.model_construct(**{**finding().model_dump(), "evidence": None})

    for validator in (EvidenceExists(), QuoteMatches()):
        rejection = validator.validate(candidate, context())
        assert rejection is not None
        assert rejection.reason == "the finding has no evidence"


def test_the_last_line_counts_without_a_final_newline() -> None:
    files = {CONTROLLER: controller_bytes(final_newline=False)}

    assert (
        EvidenceExists().validate(finding(evidence=evidence(**LAST_LINE)), context(files)) is None
    )


def test_an_empty_file_has_no_lines() -> None:
    rejection = EvidenceExists().validate(finding(), context({CONTROLLER: b""}))

    assert rejection is not None
    assert "(0 lines)" in rejection.reason


QUOTES = {
    "exact": ("return Ok(item);", 6, 6, True),
    "extra spaces in the quote": ("return   Ok(item);", 6, 6, True),
    "tabs and padding": ("\t return Ok(item);  ", 6, 6, True),
    "spans two lines inside the range": (
        "var item = _service.Find(id); return Ok(item);",
        5,
        6,
        True,
    ),
    "spans lines across a brace": ("{ var item", 4, 5, True),
    "range wider than the quote": ("return Ok(item);", 3, 8, True),
    "different case": ("RETURN OK(ITEM);", 6, 6, False),
    "on another line": ("return Ok(item);", 5, 5, False),
    "on the next line only": ("return Ok(item);", 3, 4, False),
    "partly outside the range": ("var item = _service.Find(id); return Ok(item);", 5, 5, False),
    "not in the file": ("return NotFound();", 1, 8, False),
}


@pytest.mark.parametrize("name", QUOTES)
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_quote_is_matched_inside_its_lines(name: str, newline: str) -> None:
    quote, start, end, passes = QUOTES[name]
    files = {CONTROLLER: controller_bytes(newline)}
    candidate = finding(evidence=evidence(quote=quote, line_start=start, line_end=end))

    rejection = QuoteMatches().validate(candidate, context(files))

    assert (rejection is None) is passes
    if rejection is not None:
        assert rejection.validator == "quote_matches"
        assert f"{CONTROLLER} line" in rejection.reason


def test_quote_reason_names_the_file_and_lines_without_the_code() -> None:
    candidate = finding(evidence=evidence(quote="return NotFound();", line_start=5, line_end=6))

    rejection = QuoteMatches().validate(candidate, context())

    assert rejection is not None
    assert rejection.reason == f"the quote is not in {CONTROLLER} lines 5-6"


def test_quote_validator_rejects_unreadable_evidence_by_itself() -> None:
    rejection = QuoteMatches().validate(finding(evidence=evidence(file_path="Gone.cs")), context())

    assert rejection is not None
    assert rejection.validator == "quote_matches"
