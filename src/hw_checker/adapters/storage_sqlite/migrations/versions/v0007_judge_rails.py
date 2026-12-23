"""Judge rails: an optional Hebrew message, the judge's edited message (ADR 0025).

`findings.message_he` and `judged_findings.message_he` become nullable (reports are English
and the llm reviewer writes English only); existing rows keep their values. Judged findings
gain `edited_message`; existing rows get NULL, read as no reworded message. The new
`report_edits` table holds the developer's edits of a report, append-only.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

FINDING_TABLES = ("findings", "judged_findings")
ID = sa.String(200)


def upgrade() -> None:
    for table in FINDING_TABLES:
        with op.batch_alter_table(table) as batch:
            batch.alter_column("message_he", existing_type=sa.Text(), nullable=True)
    with op.batch_alter_table("judged_findings") as batch:
        batch.add_column(sa.Column("edited_message", sa.Text(), nullable=True))
    op.create_table(
        "report_edits",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("edit_id", ID, nullable=False),
        sa.Column("repo_run_id", ID, nullable=False),
        sa.Column("finding_id", ID, nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("before_severity", sa.String(16), nullable=True),
        sa.Column("after_severity", sa.String(16), nullable=True),
        sa.Column("before_message", sa.Text(), nullable=True),
        sa.Column("after_message", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_report_edits"),
        sa.UniqueConstraint("edit_id", name="uq_report_edits_edit_id"),
        sa.ForeignKeyConstraint(
            ["repo_run_id"],
            ["repo_runs.repo_run_id"],
            name="fk_report_edits_repo_run_id_repo_runs",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_report_edits_repo_run_id", "report_edits", ["repo_run_id"])


def downgrade() -> None:
    op.drop_table("report_edits")
    with op.batch_alter_table("judged_findings") as batch:
        batch.drop_column("edited_message")
    for table in FINDING_TABLES:
        # A finding without a Hebrew message gets its English one, so the column can be required.
        op.execute(sa.text(f"UPDATE {table} SET message_he = message_en WHERE message_he IS NULL"))
        with op.batch_alter_table(table) as batch:
            batch.alter_column("message_he", existing_type=sa.Text(), nullable=False)
