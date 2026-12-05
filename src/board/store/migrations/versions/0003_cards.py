"""The cards asked at the centre: one row per card, with the asking account and the ids of the people it concerns.

Expand only: one new table and no stored table changes. The asking account keeps its row while a card names it.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.create_table(
        "cards",
        sa.Column("repository", sa.Text(), primary_key=True),
        sa.Column("item", sa.BigInteger(), primary_key=True),
        sa.Column("card_hash", sa.Text(), primary_key=True),
        sa.Column("asked_by", sa.Text(), nullable=False),
        sa.Column("asked_on", sa.Date(), nullable=False),
        sa.Column("card", postgresql.JSONB(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("account_id", sa.Text(), sa.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("listeners", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("concerned", postgresql.ARRAY(sa.Text()), nullable=False),
    )
