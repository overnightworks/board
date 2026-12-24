"""The release floor moves to the revision that brought the reports of waiting cards.

No table changes: with this revision the messenger writes the first report. A report names the people of its call, and
an image without revision 0010 does not know the table, so its erase would leave a report that names the erased person.
"""

from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade() -> None:
    op.execute("UPDATE release_floor SET revision = '0010'")
