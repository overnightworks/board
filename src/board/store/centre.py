"""The centre's seats and who is present: which accounts sit at the centre, read for the window the MCP front serves,
and which accounts hold a live session. Nothing in the production code writes a seat yet."""

from typing import TYPE_CHECKING

from sqlalchemy import select
from webauth.postgres import database_errors_as_store_errors, live_session_clause

from board.store.schema import centre_seats, sessions

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy import Engine
    from webauth.config import SessionLifetime


def centre_seat_generation(engine: Engine, account_id: str) -> str | None:
    """The generation of the account's stay at the centre, or none when the account has no seat, read in a connection
    of its own. A database that fails raises `StoreUnavailableError` or `SessionStoreError`."""
    with database_errors_as_store_errors(), engine.connect() as connection:
        return connection.execute(
            select(centre_seats.c.generation).where(centre_seats.c.account_id == account_id)
        ).scalar_one_or_none()


def accounts_with_a_live_session(engine: Engine, now: datetime, lifetime: SessionLifetime) -> frozenset[str]:
    """The ids of the accounts that hold a session the session gate admits at `now` under `lifetime`, read in a
    connection of its own. A database that fails raises `StoreUnavailableError` or `SessionStoreError`."""
    with database_errors_as_store_errors(), engine.connect() as connection:
        return frozenset(
            connection.execute(
                select(sessions.c.account_id).distinct().where(live_session_clause(sessions, now, lifetime))
            ).scalars()
        )
