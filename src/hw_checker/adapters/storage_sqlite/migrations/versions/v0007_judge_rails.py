"""Judge rails: an optional Hebrew message, the judge's edited message (ADR 0025).

`findings.message_he` and `judged_findings.message_he` become nullable (reports are English
and the llm reviewer writes English only); existing rows keep their values. Judged findings
gain `edited_message`; existing rows get NULL, read as no reworded message.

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


def upgrade() -> None:
    for table in FINDING_TABLES:
        with op.batch_alter_table(table) as batch:
            batch.alter_column("message_he", existing_type=sa.Text(), nullable=True)
    with op.batch_alter_table("judged_findings") as batch:
        batch.add_column(sa.Column("edited_message", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("judged_findings") as batch:
        batch.drop_column("edited_message")
    for table in FINDING_TABLES:
        # A finding without a Hebrew message gets its English one, so the column can be required.
        op.execute(sa.text(f"UPDATE {table} SET message_he = message_en WHERE message_he IS NULL"))
        with op.batch_alter_table(table) as batch:
            batch.alter_column("message_he", existing_type=sa.Text(), nullable=False)
