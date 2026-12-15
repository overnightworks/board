import logging
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Final, LiteralString

import psycopg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy.exc import DBAPIError, IntegrityError
from webauth.ports import AccountKind

from board.config.secret_files import StartRefusedError
from board.config.settings import read_database_settings
from board.store.postgres import MIGRATION_LOCK_KEY, database_engine, migrate, require_head
from board.store.schema import metadata
from tests.support.people import seat_account, seed_account, seed_card
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

INSERT_ROBOT_ACCOUNT: Final = (
    "INSERT INTO accounts (id, username, role, kind) VALUES ('subject', 'name', 'member', 'robot')"
)
STAMP_AS_THE_FIRST_RELEASE: Final = (
    "DROP TABLE centre_admissions; DROP TABLE centre_book; DROP TABLE cards; DROP TABLE centre_seats; "
    "UPDATE alembic_version SET version_num = '0001'"
)
STAMP_AS_THE_SEATS_RELEASE: Final = (
    "DROP TABLE centre_admissions; DROP TABLE centre_book; DROP TABLE cards; "
    "ALTER TABLE centre_seats DROP COLUMN owner_account_id, DROP COLUMN name, DROP COLUMN keep_days; "
    "UPDATE alembic_version SET version_num = '0002'"
)
STAMP_AS_THE_CARDS_RELEASE: Final = (
    "DROP TABLE centre_admissions; DROP TABLE centre_book; "
    "ALTER TABLE centre_seats DROP COLUMN owner_account_id, DROP COLUMN name, DROP COLUMN keep_days; "
    "UPDATE alembic_version SET version_num = '0003'"
)
STAMP_AS_THE_BOOK_REVISION: Final = (
    "DROP TABLE centre_admissions; "
    "ALTER TABLE centre_seats DROP COLUMN owner_account_id, DROP COLUMN name, DROP COLUMN keep_days; "
    "UPDATE alembic_version SET version_num = '0004'"
)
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
    assert {"centre_seats", "cards", "centre_book", "centre_admissions"} <= set(migrated_database.tables())
    assert migrated_database.rows(ACCOUNTS_AND_SESSIONS) == [(1, 1)]


def test_the_migration_refuses_a_seat_without_an_owner_and_leaves_the_seats_release_at_its_revision(
    migrated_database: ScratchDatabase,
) -> None:
    with migrated_database.connect() as connection:
        connection.execute(STAMP_AS_THE_SEATS_RELEASE)
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    with migrated_database.connect() as connection:
        connection.execute("INSERT INTO centre_seats (account_id, generation) VALUES ('agent', 'stay-1')")

    with pytest.raises(IntegrityError):
        migrate_to_head()

    assert migrated_database.versions() == ["0002"]
    assert migrated_database.rows("SELECT account_id, generation FROM centre_seats") == [("agent", "stay-1")]


def test_the_migration_lifts_the_cards_release_s_database_to_head_with_its_cards_kept(
    migrated_database: ScratchDatabase,
) -> None:
    with migrated_database.connect() as connection:
        connection.execute(STAMP_AS_THE_CARDS_RELEASE)
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    seed_card(migrated_database, "agent", item=1)
    assert migrated_database.versions() == ["0003"]

    migrate_to_head()

    with database_engine(read_database_settings()) as engine:
        require_head(engine)
    assert "centre_book" in migrated_database.tables()
    assert migrated_database.rows("SELECT item, account_id FROM cards") == [(1, "agent")]


def test_the_migration_lifts_the_book_release_s_database_to_head_with_its_book_kept(
    migrated_database: ScratchDatabase,
) -> None:
    with migrated_database.connect() as connection:
        connection.execute(STAMP_AS_THE_BOOK_REVISION)
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    with migrated_database.connect() as connection:
        connection.execute("INSERT INTO centre_book (agent_account_id, epoch) VALUES ('agent', 3)")
    assert migrated_database.versions() == ["0004"]

    migrate_to_head()

    with database_engine(read_database_settings()) as engine:
        require_head(engine)
    assert migrated_database.rows("SELECT agent_account_id, epoch FROM centre_book") == [("agent", 3)]


def test_an_account_that_asked_a_card_is_not_erased_while_the_card_is_kept(migrated_database: ScratchDatabase) -> None:
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    seed_card(migrated_database, "agent", item=1)
    with migrated_database.connect() as connection, pytest.raises(psycopg.errors.RestrictViolation):
        connection.execute("DELETE FROM accounts WHERE id = 'agent'")


def test_a_seat_ends_with_its_agent_account(migrated_database: ScratchDatabase) -> None:
    seed_account(migrated_database, "owner")
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    seat_account("agent", owner="owner")
    with migrated_database.connect() as connection:
        connection.execute("DELETE FROM accounts WHERE id = 'agent'")

    assert migrated_database.rows("SELECT count(*) FROM centre_seats") == [(0,)]


def test_a_book_row_ends_with_its_agent_account(migrated_database: ScratchDatabase) -> None:
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    with migrated_database.connect() as connection:
        connection.execute("INSERT INTO centre_book (agent_account_id) VALUES ('agent')")
        connection.execute("DELETE FROM accounts WHERE id = 'agent'")

    assert migrated_database.rows("SELECT count(*) FROM centre_book") == [(0,)]


@pytest.mark.parametrize(
    "insert_row",
    [
        pytest.param(
            "INSERT INTO centre_book (agent_account_id, invitation_id, invitation_expires_at, invitation_owner_id,"
            " invitation_bound_to, invitation_inviter_id)"
            " VALUES ('agent', 'invitation', now(), 'person', 'centre', 'agent')",
            id="the-owner-of-an-invitation",
        ),
        pytest.param(
            "INSERT INTO centre_book (agent_account_id, invitation_id, invitation_expires_at, invitation_owner_id,"
            " invitation_bound_to, invitation_inviter_id)"
            " VALUES ('agent', 'invitation', now(), 'agent', 'centre', 'person')",
            id="the-inviter-of-an-invitation",
        ),
        pytest.param(
            "INSERT INTO centre_book (agent_account_id, ended_inviter_id, ended_outcome, ended_at)"
            " VALUES ('agent', 'person', 'busy', now())",
            id="the-inviter-of-an-ended-call",
        ),
        pytest.param(
            "INSERT INTO centre_seats (account_id, generation, owner_account_id, name)"
            " VALUES ('agent', 'stay-1', 'person', 'Mozart')",
            id="the-owner-of-a-seat",
        ),
    ],
)
def test_an_account_that_a_book_row_or_a_seat_names_is_not_erased_while_it_keeps_it(
    migrated_database: ScratchDatabase, insert_row: LiteralString
) -> None:
    seed_account(migrated_database, "person")
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    with migrated_database.connect() as connection:
        connection.execute(insert_row)
        with pytest.raises(psycopg.errors.RestrictViolation):
            connection.execute("DELETE FROM accounts WHERE id = 'person'")


@pytest.mark.parametrize(
    "insert_row",
    [
        pytest.param("INSERT INTO centre_book (agent_account_id, epoch) VALUES ('agent', -1)", id="a-negative-epoch"),
        pytest.param(
            "INSERT INTO centre_book (agent_account_id, invitation_id) VALUES ('agent', 'invitation')",
            id="an-invitation-with-only-its-id",
        ),
        pytest.param(
            "INSERT INTO centre_book (agent_account_id, ended_outcome) VALUES ('agent', 'busy')",
            id="an-ended-call-with-only-its-outcome",
        ),
        pytest.param(
            "INSERT INTO centre_book (agent_account_id, invitation_id, invitation_expires_at, invitation_owner_id,"
            " invitation_bound_to, invitation_inviter_id, ended_inviter_id, ended_outcome, ended_at)"
            " VALUES ('agent', 'invitation', now(), 'agent', 'centre', 'agent', 'agent', 'busy', now())",
            id="an-invitation-together-with-an-ended-call",
        ),
    ],
)
def test_the_book_refuses_a_row_that_is_no_epoch_alone_invitation_or_ended_call(
    migrated_database: ScratchDatabase, insert_row: LiteralString
) -> None:
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    with migrated_database.connect() as connection, pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(insert_row)


@pytest.mark.parametrize(
    ("insert_rows", "violation"),
    [
        pytest.param(
            "INSERT INTO centre_admissions (agent_account_id, person_account_id)"
            " VALUES ('agent', 'person'), ('agent', 'person')",
            psycopg.errors.UniqueViolation,
            id="the-same-person-twice",
        ),
        pytest.param(
            "INSERT INTO centre_admissions (agent_account_id, person_account_id) VALUES ('other-agent', 'person')",
            psycopg.errors.ForeignKeyViolation,
            id="an-agent-without-a-seat",
        ),
    ],
)
def test_the_admissions_table_refuses_a_second_admission_to_one_stay_and_one_to_no_seat(
    migrated_database: ScratchDatabase, insert_rows: LiteralString, violation: type[psycopg.Error]
) -> None:
    seed_account(migrated_database, "owner")
    seed_account(migrated_database, "person")
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    seed_account(migrated_database, "other-agent", kind=AccountKind.AGENT)
    seat_account("agent", owner="owner")
    with migrated_database.connect() as connection, pytest.raises(violation):
        connection.execute(insert_rows)


@pytest.mark.parametrize(
    "ending",
    [
        pytest.param("DELETE FROM centre_seats WHERE account_id = 'agent'", id="the-seat-is-removed"),
        pytest.param("DELETE FROM accounts WHERE id = 'agent'", id="the-agent-account-is-erased"),
        pytest.param("DELETE FROM accounts WHERE id = 'person'", id="the-person-account-is-erased"),
    ],
)
def test_an_admission_ends_with_its_stay_its_agent_account_or_its_persons_account(
    migrated_database: ScratchDatabase, ending: LiteralString
) -> None:
    seed_account(migrated_database, "owner")
    seed_account(migrated_database, "person")
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    seat_account("agent", owner="owner", admitted=["person"])
    with migrated_database.connect() as connection:
        connection.execute(ending)

    assert migrated_database.rows("SELECT count(*) FROM centre_admissions") == [(0,)]


@pytest.mark.parametrize("keep_days", [0, -1], ids=["zero-days", "minus-one-day"])
def test_the_seats_table_refuses_a_keep_period_below_one_day(
    migrated_database: ScratchDatabase, keep_days: int
) -> None:
    seed_account(migrated_database, "owner")
    seed_account(migrated_database, "agent", kind=AccountKind.AGENT)
    with migrated_database.connect() as connection, pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(
            "INSERT INTO centre_seats (account_id, generation, owner_account_id, name, keep_days)"
            " VALUES ('agent', 'stay-1', 'owner', 'Mozart', %s)",
            [keep_days],
        )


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
