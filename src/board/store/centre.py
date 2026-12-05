"""The centre's seats: which accounts sit at the centre, read for the window the MCP front serves. Nothing in the
production code writes a seat yet."""

from typing import TYPE_CHECKING

from sqlalchemy import select
from webauth.postgres import database_errors_as_store_errors

from board.store.schema import centre_seats

if TYPE_CHECKING:
    from sqlalchemy import Engine


def centre_seat_generation(engine: Engine, account_id: str) -> str | None:
    """The generation of the account's stay at the centre, or none when the account has no seat, read in a connection
    of its own. A database that fails raises `StoreUnavailableError` or `SessionStoreError`."""
    with database_errors_as_store_errors(), engine.connect() as connection:
        return connection.execute(
            select(centre_seats.c.generation).where(centre_seats.c.account_id == account_id)
        ).scalar_one_or_none()
