"""The centre's book of calls: one row per agent account, with its epoch and either an open invitation or the call that
last ended without a seat.

Expand only: one new table and no stored table changes. The agent's row ends with its account; an account that an
invitation or an ended call names, as the owner or the inviter, keeps its row until the row forgets the call.
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"

ACCOUNTS_ID_COLUMN = "accounts.id"


def upgrade() -> None:
    op.create_table(
        "centre_book",
        sa.Column(
            "agent_account_id", sa.Text(), sa.ForeignKey(ACCOUNTS_ID_COLUMN, ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("epoch", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("invitation_id", sa.Text()),
        sa.Column("invitation_expires_at", sa.DateTime(timezone=True)),
        sa.Column("invitation_owner_id", sa.Text(), sa.ForeignKey(ACCOUNTS_ID_COLUMN, ondelete="RESTRICT")),
        sa.Column("invitation_bound_to", sa.Text()),
        sa.Column("invitation_inviter_id", sa.Text(), sa.ForeignKey(ACCOUNTS_ID_COLUMN, ondelete="RESTRICT")),
        sa.Column("ended_inviter_id", sa.Text(), sa.ForeignKey(ACCOUNTS_ID_COLUMN, ondelete="RESTRICT")),
        sa.Column("ended_outcome", sa.Text()),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("epoch >= 0", name="centre_book_epoch_is_not_negative"),
        sa.CheckConstraint(
            "num_nonnulls(invitation_id, invitation_expires_at, invitation_owner_id, invitation_bound_to,"
            " invitation_inviter_id) IN (0, 5)",
            name="centre_book_invitation_is_whole",
        ),
        sa.CheckConstraint(
            "num_nonnulls(ended_inviter_id, ended_outcome, ended_at) IN (0, 3)", name="centre_book_ended_call_is_whole"
        ),
        sa.CheckConstraint(
            "invitation_id IS NULL OR ended_outcome IS NULL", name="centre_book_holds_an_invitation_or_an_ended_call"
        ),
    )
