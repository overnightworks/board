"""The steps a report of waiting cards carries: two columns of the report's row, both set or both empty.

Expand only: two nullable columns and a check over them, so the release floor stays. An image from before this revision
serves on the schema: it writes a report without the two columns, which keeps the check, and reads neither. A row it
rewrites keeps the earlier steps under their own time, which then differs from the report's, so no image hands them out.
Its erase deletes a row that names the person whole, and its export lists a report without steps.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012"
down_revision = "0011"


def upgrade() -> None:
    op.add_column("card_reports", sa.Column("steps", postgresql.JSONB()))
    op.add_column("card_reports", sa.Column("steps_reported_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        "card_reports_steps_are_whole", "card_reports", "num_nonnulls(steps, steps_reported_at) IN (0, 2)"
    )
