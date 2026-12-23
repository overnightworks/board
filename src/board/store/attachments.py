"""The files an account's rows name: the digest of each, its type, size and time. The bytes lie in the bucket."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select

from board.store.schema import attachments

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy import Connection


@dataclass(frozen=True)
class Attachment:
    """A file's row as the export lists it."""

    digest: str
    media_type: str
    bytes: int
    uploaded_at: datetime


def attachments_of(connection: Connection, account_id: str) -> tuple[Attachment, ...]:
    """The rows of the account, oldest first."""
    statement = (
        select(attachments.c.digest, attachments.c.media_type, attachments.c.bytes, attachments.c.uploaded_at)
        .where(attachments.c.account_id == account_id)
        .order_by(attachments.c.uploaded_at, attachments.c.digest)
    )
    return tuple(
        Attachment(row.digest, row.media_type, row.bytes, row.uploaded_at) for row in connection.execute(statement)
    )
