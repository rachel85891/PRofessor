"""Command line: `python -m hw_checker round --assignment hw01 --roster <xlsx>`, the
approval gate's `review <run_id>` and `approve <run_id> --repo <id>`, `llm-check`, and
adding an assignment: `assignment new|draft|approve|revise|stop <id>`.

This is the only module that writes to stdout and stderr; everything else logs.
"""

import argparse
import getpass
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO, get_args

from langchain_core.runnables import RunnableConfig
from langgraph.types import Command
from pydantic import BaseModel

from hw_checker.bootstrap import (
    build_authoring_graph_from_settings,
    build_authoring_service,
    build_report_edit_services,
    build_round_graph_from_settings,
    build_status_tools,
    open_author_llm,
    open_checkpointer,
    open_llm_client,
    open_round_llm,
    remove_round_leftovers,
    require_tracing_off,
    status_workbook_path,
)
from hw_checker.config.logging_setup import configure_logging
from hw_checker.config.settings import LlmProvider, LlmSettings, Settings, load_settings
from hw_checker.domain import (
    EditAction,
    GateDecision,
    PublishOutcome,
    PublishRecord,
    RepoSummary,
    ReviewPrompt,
    RosterWarning,
    RunStatus,
    RunSummary,
    Severity,
    new_run_id,
)
from hw_checker.domain.authoring import (
    AuthoringAction,
    AuthoringDecision,
    AuthoringOutcome,
    AuthoringPrompt,
)
from hw_checker.domain.errors import HwCheckerError, LLMError
from hw_checker.domain.review import EffectiveFinding, ReportEdit
from hw_checker.graph import AUTHORING_RUN, AuthoringInput, RoundGraph, RoundInput
from hw_checker.ports import LLMClient
from hw_checker.reporting.wording import describe_checked_commit, describe_roster_counts
from hw_checker.services.assignments import AssignmentCatalogService
from hw_checker.services.llm_totals import LlmTotalsService, RoleTotals
from hw_checker.services.report_edits import ReportEditView
from hw_checker.services.reports import ReportService

EXIT_OK = 0
EXIT_FAILED = 1
PROVIDER_COLUMN_WIDTH = max(len(name) for name in get_args(LlmProvider))
"""The width of the provider column of `llm-check` when roles are routed."""
LLM_CHECK_PROMPT = (
    "This is a connectivity check; it contains no real data. "
    'Reply with the JSON object {"answer": "pong"}.'
)
"""The synthetic prompt `llm-check` sends to each role's model; never student data."""
LLM_CHECK_ANSWER = "pong"
NOT_REFRESHED_NOTE = (
    "The status workbook and round.md are not refreshed: run status --roster PATH for the status."
)
"""Said after every `report` change: the edits reach only the edited report file."""
STATUS_NOT_WRITTEN = "The status workbook was not written (see the log)."
MARK_LOWERED = "lowered by the judge"
MARK_REWORDED = "reworded by the judge"
MARK_EDITED = "edited by you"
INTERRUPT_KEY = "__interrupt__"
"""Where LangGraph puts the open interrupts in the output of an interrupted run."""


class LlmCheckReply(BaseModel):
    """The structured reply `llm-check` asks for."""

    answer: str


def build_parser() -> argparse.ArgumentParser:
    """The argument parser: `round`, `review`, `approve` and `llm-check`."""
    parser = argparse.ArgumentParser(prog="python -m hw_checker", description="HW Checker")
    commands = parser.add_subparsers(dest="command", required=True)
    round_parser = commands.add_parser("round", help="check every repo in a roster")
    round_parser.add_argument("--assignment", required=True, help="assignment id, e.g. hw01")
    round_parser.add_argument("--roster", required=True, help="path of the roster .xlsx file")
    round_parser.add_argument(
        "--repo",
        action="append",
        default=[],
        dest="repo_ids",
        metavar="REPO_ID",
        help="check only this repo (owner__name); repeat for more",
    )
    round_parser.add_argument(
        "--limit", type=_positive_int, help="check only the first N repos of the roster"
    )
    review_parser = commands.add_parser(
        "review", help="show the repos waiting at a round's approval gate"
    )
    review_parser.add_argument("run_id", help="the round's run id")
    approve_parser = commands.add_parser(
        "approve", help="answer a round's approval gate; approved repos are published"
    )
    approve_parser.add_argument("run_id", help="the round's run id")
    approve_parser.add_argument(
        "--repo",
        action="append",
        default=[],
        dest="approve",
        metavar="REPO_ID",
        help="approve this repo and publish its pull request; repeat for more",
    )
    approve_parser.add_argument(
        "--decline",
        action="append",
        default=[],
        metavar="REPO_ID",
        help="decline this repo (never published); repeat for more",
    )
    approve_parser.add_argument(
        "--note",
        action="append",
        default=[],
        type=_note,
        metavar='REPO_ID="TEXT"',
        help="a note on an approved or declined repo; repeat for more",
    )
    commands.add_parser(
        "llm-check",
        help="send one synthetic prompt to each LLM role's model (checks key, models, network)",
    )
    _add_assignment_commands(commands)
    _add_report_commands(commands)
    status_parser = commands.add_parser(
        "status",
        help="rebuild the status workbook from the stored runs and report edits "
        "(fetches, builds and runs nothing)",
    )
    status_parser.add_argument("--roster", required=True, help="path of the roster .xlsx file")
    return parser


def _add_report_commands(commands: "argparse._SubParsersAction[Any]") -> None:
    report = commands.add_parser(
        "report",
        help="edit what a stored repo report shows; writes <repo_id>.edited.md and leaves "
        "round.md and the status workbook as they are",
        description="Edit what a stored repo report shows. Every change writes "
        "<repo_id>.edited.md next to the report the round wrote, which stays as it was. "
        "round.md, counts.csv and the status workbook are not refreshed: run "
        "'status --roster PATH' for the status.",
    )
    actions = report.add_subparsers(dest="report_action", required=True)
    for name, text in (
        ("list", "show the findings the report shows and the ones left out"),
        ("history", "show every edit, in the order saved"),
    ):
        _add_report_target(actions.add_parser(name, help=text))
    changes: tuple[tuple[str, EditAction, str], ...] = (
        ("remove", EditAction.REMOVE, "take a shown finding out of the report"),
        ("restore", EditAction.RESTORE, "put back a finding the judge rejected or you removed"),
        ("severity", EditAction.SET_SEVERITY, "set the severity of a shown finding"),
        ("reword", EditAction.REWORD, "set the English message of a shown finding"),
        ("undo", EditAction.UNDO, "cancel your last edit of a finding"),
    )
    for name, action, text in changes:
        parser = _add_report_target(actions.add_parser(name, help=text))
        parser.set_defaults(edit_action=action)
        parser.add_argument("finding_id", help="the finding's id (see: report list)")
        if action is EditAction.SET_SEVERITY:
            parser.add_argument("severity", type=Severity, choices=list(Severity))
        if action is EditAction.REWORD:
            parser.add_argument("message", help="the new message")
        if action is not EditAction.UNDO:
            parser.add_argument("--note", help="why you made the edit")
        parser.add_argument("--actor", help="who edits (default: the operating system user)")


def _add_report_target(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument("run_id", help="the round's run id")
    parser.add_argument("repo_id", help="the repo's id (owner__name)")
    return parser


def _add_assignment_commands(commands: "argparse._SubParsersAction[Any]") -> None:
    assignment = commands.add_parser(
        "assignment", help="add a new assignment: intake, draft, validation and approval"
    )
    actions = assignment.add_subparsers(dest="action", required=True)
    new_parser = actions.add_parser(
        "new", help="create assignments/<id>/ with an intake.yaml template and an empty task.md"
    )
    new_parser.add_argument("assignment_id", help="the new assignment's id, e.g. hw02")
    new_parser.add_argument(
        "--order", type=_positive_int, help="its order (default: after the last assignment)"
    )
    draft_parser = actions.add_parser(
        "draft", help="draft and validate the requirements and rules; stops for approval"
    )
    draft_parser.add_argument("assignment_id", help="the assignment's id")
    draft_parser.add_argument(
        "--with-execution",
        action="store_true",
        help="the preview also builds and runs the workspace clones (needs Docker)",
    )
    for action, text in (
        ("approve", "approve the draft: write it with status approved"),
        ("stop", "stop: remove the drafted files; nothing is written"),
    ):
        actions.add_parser(action, help=text).add_argument(
            "assignment_id", help="the assignment's id"
        )
    revise_parser = actions.add_parser("revise", help="draft again with your notes")
    revise_parser.add_argument("assignment_id", help="the assignment's id")
    revise_parser.add_argument(
        "--note",
        action="append",
        required=True,
        dest="notes",
        metavar="TEXT",
        help="what must change; repeat for more",
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command in `argv` and return the process exit code."""
    args = build_parser().parse_args(argv)
    try:
        require_tracing_off()
        settings = load_settings()
        configure_logging(settings)
        if args.command == "llm-check":
            return llm_check(settings, sys.stdout)
        if args.command == "review":
            return review_round(settings, args.run_id, sys.stdout)
        if args.command == "approve":
            return approve_round(settings, args, sys.stdout)
        if args.command == "assignment":
            return run_assignment_command(settings, args, sys.stdout)
        if args.command == "report":
            return run_report_command(settings, args, sys.stdout)
        if args.command == "status":
            return refresh_status(settings, args, sys.stdout)
        return run_round(settings, args, sys.stdout)
    except HwCheckerError as error:
        print(f"Error: {error}", file=sys.stderr)
        return EXIT_FAILED


def run_round(settings: Settings, args: argparse.Namespace, out: TextIO) -> int:
    """Run one round through the graph with a SQLite checkpointer and print its summary.

    The checkpoint thread id is the run id.

    Raises:
        HwCheckerError: the round could not start or finish.
    """
    run_id = new_run_id(datetime.now(UTC))
    round_input = RoundInput(assignment_id=args.assignment, roster_path=args.roster, run_id=run_id)
    if args.repo_ids:
        round_input["repo_ids"] = args.repo_ids
    if args.limit is not None:
        round_input["limit"] = args.limit
    with open_checkpointer(settings) as checkpointer, open_round_llm(settings) as round_llm:
        graph = build_round_graph_from_settings(settings, checkpointer, round_llm)
        try:
            output: dict[str, Any] = graph.invoke(
                round_input, {"configurable": {"thread_id": run_id}}
            )
        finally:
            remove_round_leftovers(settings)
    summary: RunSummary = output["summary"]
    print_summary(summary, output["roster_warnings"], output.get("round_errors", []), out)
    print_llm_totals(LlmTotalsService().by_role(run_id, output.get("llm_usage", [])), out)
    print_gate(run_id, output.get(INTERRUPT_KEY, ()), out)
    return EXIT_OK if summary.status is RunStatus.COMPLETED else EXIT_FAILED


def review_round(settings: Settings, run_id: str, out: TextIO) -> int:
    """Print what is waiting at the approval gate of the round `run_id`.

    Raises:
        HwCheckerError: the graph cannot be built.
    """
    with open_checkpointer(settings) as checkpointer, open_round_llm(settings) as round_llm:
        graph = build_round_graph_from_settings(settings, checkpointer, round_llm)
        interrupts = graph.get_state(_thread(run_id)).interrupts
    if not interrupts:
        print(f"Round {run_id} is not waiting for approval.", file=out)
        return EXIT_FAILED
    print_prompt(ReviewPrompt.model_validate(interrupts[0].value), out)
    return EXIT_OK


def approve_round(settings: Settings, args: argparse.Namespace, out: TextIO) -> int:
    """Resume the round `args.run_id` at its approval gate with the reviewer's answer, and
    print what was published and what is still pending.

    Raises:
        HwCheckerError: the graph cannot be built, or storage failed while publishing.
    """
    if not args.approve and not args.decline:
        print("Nothing to do: give --repo to approve or --decline to decline.", file=out)
        return EXIT_FAILED
    decision = GateDecision(
        approve=tuple(args.approve), decline=tuple(args.decline), notes=dict(args.note)
    )
    config = _thread(args.run_id)
    with open_checkpointer(settings) as checkpointer, open_round_llm(settings) as round_llm:
        graph = build_round_graph_from_settings(settings, checkpointer, round_llm)
        if not graph.get_state(config).interrupts:
            print(f"Round {args.run_id} is not waiting for approval.", file=out)
            return EXIT_FAILED
        published_before = _publish_count(graph, config)
        output: dict[str, Any] = graph.invoke(
            Command(resume=decision.model_dump(mode="json")), config
        )
    records: list[PublishRecord] = output.get("publish_results", [])[published_before:]
    print_publish_results(records, out)
    for error in output.get("round_errors", []):
        print(f"Round error: {error}", file=out)
    interrupts = output.get(INTERRUPT_KEY, ())
    if not interrupts:
        print("No repos are waiting for approval; the round is done.", file=out)
    print_gate(args.run_id, interrupts, out)
    failed = any(record.outcome is PublishOutcome.FAILED for record in records)
    return EXIT_FAILED if failed else EXIT_OK


def run_assignment_command(settings: Settings, args: argparse.Namespace, out: TextIO) -> int:
    """Run one `assignment` command (design §8.3).

    Raises:
        HwCheckerError: the command could not be carried out.
    """
    if args.action == "new":
        with open_author_llm(settings) as author_llm:
            service = build_authoring_service(settings, author_llm)
            folder = service.new_assignment(args.assignment_id, args.order)
        print(f"Created {folder}: fill in intake.yaml and task.md, then run:", file=out)
        print(f"  python -m hw_checker assignment draft {args.assignment_id}", file=out)
        return EXIT_OK
    config = _thread(AUTHORING_RUN.format(id=args.assignment_id))
    with open_checkpointer(settings) as checkpointer, open_author_llm(settings) as author_llm:
        graph = build_authoring_graph_from_settings(settings, author_llm, checkpointer)
        state = graph.get_state(config)
        waiting = bool(state.interrupts)
        if args.action == "draft":
            if waiting:
                print(
                    f"{args.assignment_id} is waiting for your answer: approve, revise or "
                    "stop it first.",
                    file=out,
                )
                return EXIT_FAILED
            run_input = AuthoringInput(
                assignment_id=args.assignment_id, with_execution=args.with_execution
            )
            output: dict[str, Any] = graph.invoke(run_input, config)
        elif not waiting and state.next:
            # Not waiting but with a next step: that step failed. Only `write_approved`
            # can run again, and it re-reads the files, so edits since then count.
            failed = state.next[0]
            if args.action != AuthoringAction.APPROVE or failed != "write_approved":
                print(
                    f"The last step of {args.assignment_id} ({failed}) failed; run "
                    f'"assignment draft {args.assignment_id}" to start again.',
                    file=out,
                )
                return EXIT_FAILED
            print(f"Running the step that failed again: {failed}", file=out)
            output = graph.invoke(None, config)
        else:
            if not waiting:
                print(f"{args.assignment_id} is not waiting for approval.", file=out)
                return EXIT_FAILED
            decision = AuthoringDecision(
                action=AuthoringAction(args.action), notes=tuple(getattr(args, "notes", ()))
            )
            output = graph.invoke(Command(resume=decision.model_dump(mode="json")), config)
    return print_authoring(output, out)


def print_authoring(output: dict[str, Any], out: TextIO) -> int:
    """Print how an authoring run stopped: waiting for approval, approved, stopped, or
    failed after the last attempt, with the report's path; first, `approve`'s warning
    that `intake.yaml` changed after the draft."""
    if output.get("intake_warning"):
        print(f"Warning: {output['intake_warning']}", file=out)
    interrupts = output.get(INTERRUPT_KEY, ())
    if interrupts:
        prompt = AuthoringPrompt.model_validate(interrupts[0].value)
        if prompt.message:
            print(f"Not applied: {prompt.message}", file=out)
        print(f"The draft of {prompt.assignment_id} is valid. Read the report:", file=out)
        print(f"  {prompt.report_path}", file=out)
        print(
            f"Then: python -m hw_checker assignment approve|stop {prompt.assignment_id}, or "
            f'revise {prompt.assignment_id} --note "..."',
            file=out,
        )
        return EXIT_OK
    outcome = output.get("outcome")
    report = output.get("report_path", "not written")
    if outcome is AuthoringOutcome.APPROVED:
        print(f"Approved {output['assignment_id']}:", file=out)
        for path in output.get("written", []):
            print(f"  {path}", file=out)
        print("Commit them; restart Studio's server before the next round.", file=out)
        return EXIT_OK
    if outcome is AuthoringOutcome.STOPPED:
        print(f"Stopped {output['assignment_id']}; no drafted files are kept.", file=out)
        return EXIT_OK
    print(f"The draft of {output['assignment_id']} still fails validation. Report:", file=out)
    print(f"  {report}", file=out)
    return EXIT_FAILED


def refresh_status(settings: Settings, args: argparse.Namespace, out: TextIO) -> int:
    """Rebuild the status workbook from the stored runs and report edits.

    Nothing is fetched, built or run, and no LLM is called. Returns 1 when the workbook
    could not be written (for example, it is open in Excel).

    Raises:
        HwCheckerError: the roster or the assignments cannot be read, or storage failed.
    """
    tools = build_status_tools(settings)
    roster = tools.roster.load(Path(args.roster))
    entries = tools.roster.entries(roster, roster.repos)
    written = tools.status.update(entries, tools.assignments.list_assignments())
    print_roster_warnings(roster.warnings, out)
    if not written:
        print(STATUS_NOT_WRITTEN, file=out)
        return EXIT_FAILED
    print(f"Status workbook: {status_workbook_path(settings)}", file=out)
    return EXIT_OK


def run_report_command(settings: Settings, args: argparse.Namespace, out: TextIO) -> int:
    """Run one `report` command: list or history, or an edit of one finding.

    An edit is checked, saved, and then the edited report is written; a refused edit
    changes nothing. The round's `round.md` and the status workbook are not refreshed.

    Raises:
        HwCheckerError: the run or repo is unknown, the edit does not fit, or storage failed.
    """
    tools = build_report_edit_services(settings)
    if args.report_action == "list":
        print_effective(tools.edits.view(args.run_id, args.repo_id), out)
        return EXIT_OK
    if args.report_action == "history":
        print_history(tools.edits.history(args.run_id, args.repo_id), out)
        return EXIT_OK
    view = tools.edits.apply(
        args.run_id,
        args.repo_id,
        args.finding_id,
        args.edit_action,
        severity=getattr(args, "severity", None),
        message=getattr(args, "message", None),
        note=getattr(args, "note", None),
        actor=args.actor or getpass.getuser(),
    )
    print_effective(view, out)
    code = _write_edited_report(tools.reports, tools.assignments, view, out)
    print(NOT_REFRESHED_NOTE, file=out)
    return code


def _write_edited_report(
    reports: ReportService, assignments: AssignmentCatalogService, view: ReportEditView, out: TextIO
) -> int:
    try:
        path = reports.write_edited_repo_report(
            view.run_id,
            view.assignment_id,
            view.repo_run,
            assignments.list_assignments(),
            view.edits,
        )
    except HwCheckerError as error:
        print(f"The edit was saved, but the edited report was not written: {error}", file=out)
        return EXIT_FAILED
    print(f"Edited report: {path}", file=out)
    return EXIT_OK


def print_effective(view: ReportEditView, out: TextIO) -> None:
    """Print what the report shows, then the findings it leaves out: rejected by the judge,
    not judged, and removed by you."""
    effective = view.effective
    print(f"Report of {view.repo_run.repo.repo_id} in {view.run_id}", file=out)
    print(f"Shown ({len(effective.shown)}):", file=out)
    for item in effective.shown:
        print(f"  {_shown_line(item)}", file=out)
    if effective.rejected:
        print(f"Rejected by the judge ({len(effective.rejected)}):", file=out)
        for rejected in effective.rejected:
            finding = rejected.finding
            print(f"  {finding.id}  {finding.requirement_id}  {rejected.reason}", file=out)
    if effective.not_judged:
        print(f"Not judged ({len(effective.not_judged)}):", file=out)
        for finding in effective.not_judged:
            print(
                f"  {finding.id}  {finding.requirement_id}  {_first_line(finding.message_en)}",
                file=out,
            )
    if effective.removed_by_user:
        print(f"Removed by you ({len(effective.removed_by_user)}):", file=out)
        for item in effective.removed_by_user:
            print(f"  {_shown_line(item)}", file=out)


def print_history(edits: Sequence[ReportEdit], out: TextIO) -> None:
    """Print each edit: time, actor, action, finding, what changed, and the note."""
    if not edits:
        print("No edits.", file=out)
    for edit in edits:
        parts = [
            edit.created_at.strftime("%Y-%m-%d %H:%M"),
            edit.actor,
            edit.action.value,
            edit.finding_id,
            _change_of(edit),
        ]
        line = "  ".join(part for part in parts if part)
        print(f"{line}  (note: {edit.note})" if edit.note else line, file=out)


def _change_of(edit: ReportEdit) -> str:
    if edit.action is EditAction.SET_SEVERITY:
        return f"{edit.before_severity} -> {edit.after_severity}"
    if edit.action is EditAction.REWORD:
        before, after = edit.before_message or "", edit.after_message or ""
        return f'"{_first_line(before)}" -> "{_first_line(after)}"'
    return ""


def _shown_line(item: EffectiveFinding) -> str:
    finding = item.finding
    marks = [
        mark
        for mark, applies in (
            (MARK_LOWERED, item.lowered_from is not None),
            (MARK_REWORDED, item.original_message is not None),
            (MARK_EDITED, item.edited_by_user),
        )
        if applies
    ]
    line = f"{finding.id}  {finding.requirement_id}  {item.severity}  {_first_line(item.message)}"
    return f"{line}  [{'; '.join(marks)}]" if marks else line


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else ""


def llm_check(
    settings: Settings,
    out: TextIO,
    open_client: Callable[[Settings], AbstractContextManager[LLMClient]] = open_llm_client,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Send the synthetic prompt to each role's model and print the provider, then one line
    per role. With roles routed to different providers (ADR 0026) each line also names the
    role's provider, and every provider in use is exercised by its roles' calls.

    Returns 0 only when every role answered as asked.

    Raises:
        ConfigurationError: some role uses OpenRouter and its API key is not set (the
            message says how to set it).
    """
    llm = settings.llm
    models = llm.role_models()
    width = max(len(model) for model in models.values())
    routed = len(llm.providers_in_use()) > 1
    all_ok = True
    with open_client(settings) as client:
        print(f"LLM provider: {describe_provider(llm)}", file=out)
        for role, model in models.items():
            started = clock()
            try:
                reply = client.complete(role, LLM_CHECK_PROMPT, LlmCheckReply)
            except LLMError as error:
                status, ok = f"error: {error}", False
            else:
                ok = reply.answer.strip().lower() == LLM_CHECK_ANSWER
                status = "ok" if ok else "error: the model did not answer as asked"
            all_ok = all_ok and ok
            where = f"{llm.role_provider(role):<{PROVIDER_COLUMN_WIDTH}}  " if routed else ""
            elapsed = clock() - started
            print(f"  {role:<8}  {where}{model:<{width}}  {elapsed:5.1f} s  {status}", file=out)
    return EXIT_OK if all_ok else EXIT_FAILED


def describe_provider(llm: LlmSettings) -> str:
    """The provider's name and where it runs, for `llm-check`; with roles routed to
    several providers, each of them."""
    providers = llm.providers_in_use()
    if len(providers) == 1:
        return _describe_one_provider(llm, providers[0])
    return "routed per role: " + "; ".join(_describe_one_provider(llm, p) for p in providers)


def _describe_one_provider(llm: LlmSettings, provider: LlmProvider) -> str:
    if provider == "copilot":
        return "copilot (the GitHub Copilot seat, through the Copilot SDK)"
    return f"openrouter ({llm.base_url})"


def print_summary(
    summary: RunSummary,
    roster_warnings: Sequence[RosterWarning],
    round_errors: Sequence[str],
    out: TextIO,
) -> None:
    """Print one line per repo, the roster warnings, the round's problems, its run id and
    the path of its report."""
    print(f"Round for {summary.assignment_id}: {summary.status.value}", file=out)
    width = max((len(line.repo_id) for line in summary.repos), default=0)
    for line in summary.repos:
        print(f"  {line.repo_id:<{width}}  {_describe(line)}", file=out)
        for error in line.errors:
            print(f"  {'':<{width}}    error: {error}", file=out)
    if not summary.repos:
        print("  No repos were checked.", file=out)
    if summary.roster:
        print(f"Roster: {describe_roster_counts(summary.roster_counts)}", file=out)
    print_roster_warnings(roster_warnings, out)
    for error in round_errors:
        print(f"Round error: {error}", file=out)
    print(f"Run id: {summary.run_id}", file=out)
    if summary.round_report is not None:
        print(f"Round report: {summary.round_report}", file=out)


def print_llm_totals(totals: Sequence[RoleTotals], out: TextIO) -> None:
    """Print one line with the round's LLM calls and tokens per role; nothing without calls."""
    if not totals:
        return
    parts = (
        f"{total.role} {total.calls} {'call' if total.calls == 1 else 'calls'}, "
        f"{total.input_tokens} input and {total.output_tokens} output tokens"
        for total in totals
    )
    print(f"LLM use: {'; '.join(parts)}", file=out)


def print_roster_warnings(roster_warnings: Sequence[RosterWarning], out: TextIO) -> None:
    """Print the roster's warnings, if there are any."""
    if roster_warnings:
        print(f"Roster warnings ({len(roster_warnings)}):", file=out)
        for warning in roster_warnings:
            print(f"  - {warning.message}", file=out)


def print_gate(run_id: str, interrupts: Sequence[Any], out: TextIO) -> None:
    """If the round waits at its approval gate, say so and how to see what is pending."""
    if not interrupts:
        return
    prompt = ReviewPrompt.model_validate(interrupts[0].value)
    if prompt.message:
        print(f"Approval error: {prompt.message}", file=out)
    print(
        f"Waiting for approval: {len(prompt.pending)} repos. "
        f"See them with: python -m hw_checker review {run_id}",
        file=out,
    )


def print_prompt(prompt: ReviewPrompt, out: TextIO) -> None:
    """Print each repo waiting at the gate, with its counts, branch, title and files."""
    if prompt.message:
        print(f"Approval error: {prompt.message}", file=out)
    if prompt.unknown_conditions:
        print("Review first: whether an assignment applies could not be decided in", file=out)
        for item in prompt.unknown_conditions:
            print(f"  {item.repo_id}: {item.assignment_id} ({item.detail})", file=out)
    print(f"Round {prompt.run_id}: {len(prompt.pending)} repos waiting for approval", file=out)
    for review in prompt.pending:
        print(f"  {review.repo_id}  ({review.student})", file=out)
        print(
            f"    critical {review.critical}  major {review.major}  minor {review.minor}  "
            f"not evaluated {review.not_evaluated}",
            file=out,
        )
        if review.checked_commit is not None:
            print(f"    checked commit: {describe_checked_commit(review.checked_commit)}", file=out)
        print(f"    branch: {review.branch_name}", file=out)
        print(f"    pull request: {review.pr_title}", file=out)
        print(f"    report: {review.report_path or 'not written'}", file=out)
        print(f"    diff: {review.diff_path or 'empty'}", file=out)
        if review.last_attempt is not None:
            attempt = review.last_attempt
            print(f"    last publish: {attempt.outcome.value}: {attempt.message}", file=out)
    print(
        f"Approve with: python -m hw_checker approve {prompt.run_id} --repo <id> "
        '[--decline <id>] [--note <id>="text"]',
        file=out,
    )


def print_publish_results(records: Sequence[PublishRecord], out: TextIO) -> None:
    """Print one line per publish attempt: the repo, the outcome and the PR or the reason."""
    width = max((len(record.repo_id) for record in records), default=0)
    for record in records:
        detail = record.pr_url if record.pr_url else record.message
        print(f"  {record.repo_id:<{width}}  {record.outcome.value:<9}  {detail}", file=out)


def _thread(run_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": run_id}}


def _publish_count(graph: RoundGraph, config: RunnableConfig) -> int:
    values = graph.get_state(config).values
    return len(values.get("publish_results", [])) if isinstance(values, dict) else 0


def _note(text: str) -> tuple[str, str]:
    repo_id, separator, note = text.partition("=")
    if not separator or not repo_id.strip():
        raise argparse.ArgumentTypeError(f'expected REPO_ID="TEXT": {text}')
    return repo_id.strip(), note


def _describe(line: RepoSummary) -> str:
    return (
        f"{line.status.value:<6}  critical {line.critical}  major {line.major}  "
        f"minor {line.minor}  not evaluated {line.not_evaluated}"
    )


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"not a whole number: {text}") from error
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1: {text}")
    return value
