from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import insert, select

from board.config.settings import read_database_settings
from board.store.postgres import database_engine, delete_expired_sessions
from board.store.schema import accounts, sessions

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy import Engine

    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


@pytest.fixture
def engine(migrated_database: ScratchDatabase) -> Iterator[Engine]:
    with database_engine(read_database_settings()) as engine:
        yield engine


def stored_session(engine: Engine, name: str, ends_at: datetime) -> None:
    with engine.begin() as connection:
        connection.execute(insert(accounts).values(id=f"subject-{name}", username=name, role="user", kind="person"))
        connection.execute(
            insert(sessions).values(
                id_hash=f"hash-{name}",
                account_id=f"subject-{name}",
                created_at=NOW - timedelta(days=1),
                expires_at=ends_at,
            )
        )


def remaining_sessions(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        return set(connection.execute(select(sessions.c.id_hash)).scalars())


def test_a_sweep_deletes_the_sessions_past_their_end_and_keeps_the_live_ones(engine: Engine) -> None:
    stored_session(engine, "ended", NOW - timedelta(seconds=1))
    stored_session(engine, "live", NOW + timedelta(hours=1))

    deleted = delete_expired_sessions(engine, NOW)

    assert (deleted, remaining_sessions(engine)) == (1, {"hash-live"})


def test_a_repeated_sweep_deletes_nothing(engine: Engine) -> None:
    stored_session(engine, "ended", NOW - timedelta(hours=1))
    delete_expired_sessions(engine, NOW)

    assert delete_expired_sessions(engine, NOW) == 0
