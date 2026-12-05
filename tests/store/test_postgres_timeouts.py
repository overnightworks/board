import socket
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

import psycopg
import pytest
from sqlalchemy import text
from webauth.postgres import SessionStoreError

from board.config.settings import read_database_settings
from board.store.accounts import LoggingAuditSink
from board.store.postgres import SIGN_IN_LOCK_KEY, PostgresSignIn, database_engine, delete_expired_sessions

if TYPE_CHECKING:
    from sqlalchemy import Connection

    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
SHORT_BOUND = timedelta(milliseconds=50)
SESSION_TIMEOUTS_QUERY: Final = """
    SELECT name, setting::integer
    FROM pg_settings
    WHERE name IN ('statement_timeout', 'lock_timeout')
"""


def session_timeouts_ms(connection: Connection) -> dict[str, int]:
    rows = connection.execute(text(SESSION_TIMEOUTS_QUERY)).all()
    return {str(name): int(value) for name, value in rows}


def tcp_keepalive_options(connection: Connection) -> tuple[int, int, int, int]:
    raw = connection.connection.dbapi_connection
    assert isinstance(raw, psycopg.Connection)
    with socket.fromfd(raw.fileno(), socket.AF_INET, socket.SOCK_STREAM) as peer:
        return (
            peer.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE),
            peer.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE),
            peer.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL),
            peer.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT),
        )


def assert_tcp_keepalives_bounded(connection: Connection) -> None:
    enabled, idle, interval, count = tcp_keepalive_options(connection)
    assert enabled != 0
    assert 0 < idle < 60
    assert 0 < interval < 60
    assert 0 < count <= 10


def test_a_default_engine_bounds_statements_locks_and_enables_tcp_keepalives(empty_database: ScratchDatabase) -> None:
    with database_engine(read_database_settings()) as engine, engine.connect() as connection:
        timeouts = session_timeouts_ms(connection)
        assert_tcp_keepalives_bounded(connection)

    assert 0 < timeouts["lock_timeout"] <= timeouts["statement_timeout"]


def test_an_unbounded_engine_for_migrations_leaves_timeouts_off_while_keeping_tcp_keepalives(
    empty_database: ScratchDatabase,
) -> None:
    with (
        database_engine(read_database_settings(), statement_timeout=None, lock_timeout=None) as engine,
        engine.connect() as connection,
    ):
        timeouts = session_timeouts_ms(connection)
        assert_tcp_keepalives_bounded(connection)

    assert timeouts == {"statement_timeout": 0, "lock_timeout": 0}


def test_a_sign_in_waiting_on_a_held_advisory_lock_fails_at_lock_timeout(
    migrated_database: ScratchDatabase,
) -> None:
    with (
        migrated_database.connect() as holder,
        database_engine(read_database_settings(), statement_timeout=None, lock_timeout=SHORT_BOUND) as engine,
    ):
        holder.execute("SELECT pg_advisory_lock(%s)", [SIGN_IN_LOCK_KEY])
        try:
            sign_in = PostgresSignIn(engine, LoggingAuditSink())
            with pytest.raises(SessionStoreError), sign_in.sign_in_transaction():
                pytest.fail("the sign-in transaction entered while another session held the advisory lock")
        finally:
            holder.execute("SELECT pg_advisory_unlock(%s)", [SIGN_IN_LOCK_KEY])


def test_a_session_sweep_blocked_past_statement_timeout_fails_as_a_store_error(
    migrated_database: ScratchDatabase,
) -> None:
    with (
        psycopg.connect(migrated_database.url, password=migrated_database.password, autocommit=False) as holder,
        database_engine(read_database_settings(), statement_timeout=SHORT_BOUND, lock_timeout=None) as engine,
    ):
        holder.execute("LOCK TABLE sessions IN ACCESS EXCLUSIVE MODE")
        with pytest.raises(SessionStoreError):
            delete_expired_sessions(engine, NOW)
        holder.rollback()
