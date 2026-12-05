import logging
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Final

import psycopg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy.exc import DBAPIError
from webauth.ports import AccountKind

from board.config.secret_files import StartRefusedError
from board.config.settings import read_database_settings
from board.store.postgres import MIGRATION_LOCK_KEY, database_engine, migrate, require_head
from board.store.schema import metadata
from tests.support.people import seat_account, seed_account
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

INSERT_ROBOT_ACCOUNT: Final = (
    "INSERT INTO accounts (id, username, role, kind) VALUES ('subject', 'name', 'member', 'robot')"
)
STAMP_AS_THE_FIRST_RELEASE: Final = (
    "DROP TABLE cards; DROP TABLE centre_seats; UPDATE alembic_version SET version_num = '0001'"
)
STAMP_AS_THE_SEATS_RELEASE: Final = "DROP TABLE cards; UPDATE alembic_version SET version_num = '0002'"
ACCOUNTS_AND_SESSIONS: Final = "SELECT (SELECT count(*) FROM accounts), (SELECT count(*) FROM sessions)"
INSERT_INTO_A_MISSING_TABLE = "INSERT INTO missing_table (id) VALUES (%s)"
SECRET_PARAMETER = "sentinel-parameter"
FOREIGN_REVISION = "foreign-revision"


def migrate_to_head() -> None:
    with database_engine(read_database_settings(), statement_timeout=None, lock_timeout=None) as engine:
        migrate(engine)


def test_two_migrations_at_once_run_one_after_the_other(empty_database: ScratchDatabase) -> None:
    with empty_database.connect() as holder, ThreadPoolExecutor(max_workers=2) as pool:
        holder.execute("SELECT pg_advisory_lock(%s)", [MIGRATION_LOCK_KEY])
        try:
            runs = [pool.submit(migrate_to_head) for _ in range(2)]
            wait_for(lambda: empty_database.waiting_for_advisory_lock() == 2)
            tables_while_waiting = empty_database.tables()
        finally:
            holder.execute("SELECT pg_advisory_unlock(%s)", [MIGRATION_LOCK_KEY])
        results = [run.result(WAIT_SECONDS) for run in runs]

    assert tables_while_waiting == []
    assert results == [None, None]
    assert len(empty_database.versions()) == 1
    assert set(empty_database.tables()) == {*metadata.tables, "alembic_version"}


def test_the_migration_leaves_the_schema_the_metadata_describes(migrated_database: ScratchDatabase) -> None:
    with database_engine(read_database_settings()) as engine, engine.connect() as connection:
        difference = compare_metadata(MigrationContext.configure(connection), metadata)

    assert difference == []


def test_the_migration_lifts_the_first_release_s_database_to_head_with_its_accounts_and_sessions_kept(
    migrated_database: ScratchDatabase,
) -> None:
    with migrated_database.connect() as connection:
        connection.execute(STAMP_AS_THE_FIRST_RELEASE)
    seed_account(migrated_database, "subject", sessions=1)
    assert migrated_database.versions() == ["0001"]

    migrate_to_head()

    with database_engine(read_database_settings()) as engine:
        require_head(engine)
    assert {"centre_seats", "cards"} <= set(migrated_database.tables())
    assert migrated_database.rows(ACCOUNTS_AND_SESSIONS) == [(1, 1)]


def test_the_migration_lifts_the_seats_release_s_database_to_head_with_its_seats_kept(
    migrated_database: ScratchDatabase,
) -> None:
    with migrated_database.connect() as connection:
        connection.execute(STAMP_AS_THE_SEATS_RELEASE)
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    seat_account(migrated_database, "agent", "stay-1")
    assert migrated_database.versions() == ["0002"]

    migrate_to_head()

    with database_engine(read_database_settings()) as engine:
        require_head(engine)
    assert "cards" in migrated_database.tables()
    assert migrated_database.rows("SELECT account_id, generation FROM centre_seats") == [("agent", "stay-1")]


def test_an_account_that_asked_a_card_is_not_erased_while_the_card_is_kept(migrated_database: ScratchDatabase) -> None:
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    with migrated_database.connect() as connection:
        connection.execute(
            "INSERT INTO cards (repository, item, card_hash, asked_by, asked_on, card, account_id, listeners,"
            " concerned) VALUES ('owner/a', 1, 'sha256:x', 'head', '2026-12-01', '{}', 'agent', '{}', '{}')"
        )
        with pytest.raises(psycopg.errors.RestrictViolation):
            connection.execute("DELETE FROM accounts WHERE id = 'agent'")


def test_a_seat_ends_with_its_account(migrated_database: ScratchDatabase) -> None:
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    seat_account(migrated_database, "agent", "stay-1")
    with migrated_database.connect() as connection:
        connection.execute("DELETE FROM accounts WHERE id = 'agent'")

    assert migrated_database.rows("SELECT count(*) FROM centre_seats") == [(0,)]


def test_the_accounts_table_refuses_a_kind_that_is_neither_person_nor_agent(
    migrated_database: ScratchDatabase,
) -> None:
    with migrated_database.connect() as connection, pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(INSERT_ROBOT_ACCOUNT)


def test_a_database_at_an_unknown_revision_is_refused_naming_the_newer_image(
    migrated_database: ScratchDatabase,
) -> None:
    with migrated_database.connect() as connection:
        connection.execute("UPDATE alembic_version SET version_num = %s", [FOREIGN_REVISION])

    with database_engine(read_database_settings()) as engine, pytest.raises(StartRefusedError) as refusal:
        require_head(engine)

    assert str(refusal.value) == "the database is at a schema this image does not know; a newer image migrated it"


def test_a_failed_statement_shows_no_parameter(
    migrated_database: ScratchDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    with (
        database_engine(read_database_settings()) as engine,
        pytest.raises(DBAPIError) as failure,
        engine.begin() as connection,
    ):
        connection.exec_driver_sql(INSERT_INTO_A_MISSING_TABLE, (SECRET_PARAMETER,))

    assert SECRET_PARAMETER not in caplog.text + str(failure.value)
