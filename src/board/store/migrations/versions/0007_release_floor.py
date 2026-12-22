"""The release floor: the one row that says which images may run on the schema once a newer image has migrated it.

Expand only: one new table and no stored table changes. The row names this revision: an image that has it among its
migrations may run.
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    release_floor = op.create_table(
        "release_floor",
        sa.Column("only_row", sa.Boolean(), primary_key=True, server_default=sa.true()),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.CheckConstraint("only_row", name="release_floor_is_one_row"),
    )
    op.bulk_insert(release_floor, [{"revision": revision}])
