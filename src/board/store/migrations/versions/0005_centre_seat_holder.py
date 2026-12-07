"""The centre's seats keep who holds them: the owner the agent's lease carried, the agent's name and the days its runner
keeps what it remembers.

Expand only: three columns on `centre_seats`. A seat written before this revision has no owner, so the lift refuses
a database that holds one; none is written by a release. The owner is not erased while the seat names it.
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.add_column(
        "centre_seats",
        sa.Column("owner_account_id", sa.Text(), sa.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False),
    )
    op.add_column("centre_seats", sa.Column("name", sa.Text(), nullable=False))
    op.add_column("centre_seats", sa.Column("keep_days", sa.Integer()))
    op.create_check_constraint("centre_seats_keep_days_is_a_day_or_more", "centre_seats", "keep_days >= 1")
