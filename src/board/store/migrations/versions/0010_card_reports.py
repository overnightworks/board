"""The last report of each account that asks cards: when it came, what it could not cover and the people of its call.

Expand only: one new table and no stored table changes, and its key deletes the row with its account, so the release
floor stays. No row exists before this revision, so an erasure by an older image leaves nothing behind.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    op.create_table(
        "card_reports",
        sa.Column(
            "account_id", sa.Text(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True, nullable=False
        ),
        sa.Column("reported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("incomplete", postgresql.JSONB(), nullable=False),
        sa.Column("listeners", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("concerned", postgresql.ARRAY(sa.Text()), nullable=False),
    )
