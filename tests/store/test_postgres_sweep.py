from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select

from board.store.postgres import delete_expired_sessions
from board.store.schema import sessions
from tests.support.people import seed_account

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from tests.support.scratch_database import ScratchDatabase


pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def stored_session(database: ScratchDatabase, name: str, ends_at: datetime) -> None:
    seed_account(database, name, sessions=1, created_at=NOW - timedelta(days=1), expires_at=ends_at)


def remaining_sessions(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        return set(connection.execute(select(sessions.c.id_hash)).scalars())


def test_a_sweep_deletes_the_sessions_past_their_end_and_keeps_the_live_ones(
    engine: Engine, migrated_database: ScratchDatabase
) -> None:
    stored_session(migrated_database, "ended", NOW - timedelta(seconds=1))
    stored_session(migrated_database, "live", NOW + timedelta(hours=1))

    deleted = delete_expired_sessions(engine, NOW)

    assert (deleted, remaining_sessions(engine)) == (1, {"live-0"})
