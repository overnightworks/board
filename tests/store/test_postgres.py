import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Final

import psycopg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy.exc import DBAPIError

from board.config.secret_files import StartRefusedError
from board.config.settings import read_database_settings
from board.store.postgres import MIGRATION_LOCK_KEY, database_answers, database_engine, migrate, require_head
from board.store.schema import metadata

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

LIST_VERSIONS: Final = "SELECT version_num FROM alembic_version"
INSERT_ROBOT_ACCOUNT: Final = (
    "INSERT INTO accounts (id, username, role, kind) VALUES ('subject', 'name', 'member', 'robot')"
)
INSERT_INTO_A_MISSING_TABLE = "INSERT INTO missing_table (id) VALUES (%s)"
SECRET_PARAMETER = "sentinel-parameter"
FOREIGN_REVISION = "foreign-revision"
WAIT_SECONDS = 20
POLL_SECONDS = 0.05


def wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not condition():
        assert time.monotonic() < deadline, "the condition did not come about"
        time.sleep(POLL_SECONDS)


def migrate_to_head() -> None:
    with database_engine(read_database_settings()) as engine:  # pyright: ignore[reportCallIssue]
        migrate(engine)


def test_an_empty_database_is_brought_to_head(empty_database: ScratchDatabase) -> None:
    migrate_to_head()

    assert empty_database.tables() == ["accounts", "alembic_version", "sessions"]
    assert len(empty_database.rows(LIST_VERSIONS)) == 1


def test_a_database_at_head_stays_as_it_is(migrated_database: ScratchDatabase) -> None:
    before = (migrated_database.rows(LIST_VERSIONS), migrated_database.tables())

    migrate_to_head()

    assert (migrated_database.rows(LIST_VERSIONS), migrated_database.tables()) == before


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
    assert len(empty_database.rows(LIST_VERSIONS)) == 1
    assert len(empty_database.tables()) == 3


def test_the_migration_leaves_the_schema_the_metadata_describes(migrated_database: ScratchDatabase) -> None:
    with database_engine(read_database_settings()) as engine, engine.connect() as connection:  # pyright: ignore[reportCallIssue]
        difference = compare_metadata(MigrationContext.configure(connection), metadata)

    assert difference == []


def test_the_accounts_table_refuses_a_kind_that_is_neither_person_nor_agent(
    migrated_database: ScratchDatabase,
) -> None:
    with migrated_database.connect() as connection, pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(INSERT_ROBOT_ACCOUNT)


def test_a_database_at_head_passes_the_head_check_and_answers(migrated_database: ScratchDatabase) -> None:
    with database_engine(read_database_settings()) as engine:  # pyright: ignore[reportCallIssue]
        require_head(engine)
        answers = database_answers(engine)

    assert answers is True


def test_an_unmigrated_database_is_refused_naming_the_command(empty_database: ScratchDatabase) -> None:
    with database_engine(read_database_settings()) as engine, pytest.raises(StartRefusedError) as refusal:  # pyright: ignore[reportCallIssue]
        require_head(engine)

    assert str(refusal.value) == "the database is not at this image's schema; run board migrate"


def test_a_database_at_another_revision_is_refused_naming_the_command(migrated_database: ScratchDatabase) -> None:
    with migrated_database.connect() as connection:
        connection.execute("UPDATE alembic_version SET version_num = %s", [FOREIGN_REVISION])

    with database_engine(read_database_settings()) as engine, pytest.raises(StartRefusedError) as refusal:  # pyright: ignore[reportCallIssue]
        require_head(engine)

    assert str(refusal.value) == "the database is not at this image's schema; run board migrate"


def test_a_failed_statement_shows_no_parameter_and_the_engine_logs_none(
    migrated_database: ScratchDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    with database_engine(read_database_settings()) as engine:  # pyright: ignore[reportCallIssue]
        with pytest.raises(DBAPIError) as failure, engine.begin() as connection:
            connection.exec_driver_sql(INSERT_INTO_A_MISSING_TABLE, (SECRET_PARAMETER,))
        migrate(engine)

    assert SECRET_PARAMETER not in caplog.text + str(failure.value)
    assert [record for record in caplog.records if record.name.startswith("sqlalchemy.engine")] == []
