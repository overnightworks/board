"""The centre's seats: one row per account seated at the centre, with the generation of its stay.

Expand only: one new table and no stored table changes. A seat ends with its account.
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.create_table(
        "centre_seats",
        sa.Column("account_id", sa.Text(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("generation", sa.Text(), nullable=False),
    )
