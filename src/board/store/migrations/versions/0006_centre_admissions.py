"""The people admitted to each stay at the centre: one row for each person and each seat.

Expand only: one new table and no stored table changes. A seat row is never updated, so it is exactly one stay: its
admissions go with it, and with the account of the agent that holds it or of the person admitted.
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.create_table(
        "centre_admissions",
        sa.Column(
            "agent_account_id",
            sa.Text(),
            sa.ForeignKey("centre_seats.account_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("person_account_id", sa.Text(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
    )
