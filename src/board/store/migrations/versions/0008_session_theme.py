"""The choice of light or dark a session carries from the person's account.

Expand only: one new nullable column on `sessions`. An image with the earlier revisions names the columns it writes and
leaves this one empty, so the release floor stays.
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.add_column("sessions", sa.Column("account_theme", sa.Text()))
