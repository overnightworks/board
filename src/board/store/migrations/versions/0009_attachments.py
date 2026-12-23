"""The files Board keeps of an account: one row per file whose bytes the bucket holds.

Expand only: one new table and no stored table changes, so the release floor stays. No bytes exist yet, so an erasure by
an older image, which does not know the bucket, leaves nothing behind.
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    op.create_table(
        "attachments",
        sa.Column("account_id", sa.Text(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("account_id", "digest"),
        sa.CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="attachments_digest_is_a_sha256"),
        sa.CheckConstraint("bytes > 0", name="attachments_bytes_is_positive"),
    )
