"""SQL implementation of ReportEditRepository: the developer's edits of reports (ADR 0025)."""

from sqlalchemy import select

from hw_checker.adapters.storage_sqlite.database import Database
from hw_checker.adapters.storage_sqlite.schema import ReportEditRow, RepoRunRow
from hw_checker.domain import EditAction, ReportEdit, Severity
from hw_checker.domain.errors import NotFoundError, StorageError


def _row(edit: ReportEdit) -> ReportEditRow:
    return ReportEditRow(
        edit_id=edit.edit_id,
        repo_run_id=edit.repo_run_id,
        finding_id=edit.finding_id,
        action=edit.action.value,
        before_severity=None if edit.before_severity is None else edit.before_severity.value,
        after_severity=None if edit.after_severity is None else edit.after_severity.value,
        before_message=edit.before_message,
        after_message=edit.after_message,
        note=edit.note,
        actor=edit.actor,
        created_at=edit.created_at,
    )


def _severity(value: str | None) -> Severity | None:
    return None if value is None else Severity(value)


def _edit(row: ReportEditRow) -> ReportEdit:
    return ReportEdit(
        edit_id=row.edit_id,
        repo_run_id=row.repo_run_id,
        finding_id=row.finding_id,
        action=EditAction(row.action),
        before_severity=_severity(row.before_severity),
        after_severity=_severity(row.after_severity),
        before_message=row.before_message,
        after_message=row.after_message,
        note=row.note,
        actor=row.actor,
        created_at=row.created_at,
    )


class SqlReportEditRepository:
    """`ReportEditRepository` over SQL. Edits are only ever added, in the order saved."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def save(self, edit: ReportEdit) -> None:
        with self._database.session(f"save report edit {edit.edit_id}") as session:
            exists = session.scalar(
                select(RepoRunRow.id).where(RepoRunRow.repo_run_id == edit.repo_run_id)
            )
            if exists is None:
                raise NotFoundError(f"no repo run with id {edit.repo_run_id!r}")
            session.add(_row(edit))

    def list_for_repo_run(self, repo_run_id: str) -> tuple[ReportEdit, ...]:
        with self._database.session(f"load the report edits of {repo_run_id}") as session:
            rows = session.scalars(
                select(ReportEditRow)
                .where(ReportEditRow.repo_run_id == repo_run_id)
                .order_by(ReportEditRow.id)
            ).all()
            try:
                return tuple(_edit(row) for row in rows)
            except ValueError as error:
                raise StorageError(f"stored report edits of {repo_run_id} are invalid") from error
