"""Board's Postgres accounts and sessions against webauth's checks for store adapters."""

from typing import TYPE_CHECKING

import pytest
from webauth.postgres import PostgresSessionStore
from webauth_testing.store_contract import STORE_CHECKS, StoreAdapter

from board.config.settings import read_database_settings
from board.store.accounts import LoggingAuditSink, PostgresSubjectUserStore
from board.store.postgres import PostgresSignIn, database_engine
from board.store.schema import sessions
from tests.support.sign_in_stores import SignInTransactionOver

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy import Engine
    from webauth_testing.store_contract import StoreCheck

    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration


@pytest.fixture
def engine(migrated_database: ScratchDatabase) -> Iterator[Engine]:
    with database_engine(read_database_settings()) as engine:
        yield engine


@pytest.mark.parametrize("check", STORE_CHECKS, ids=lambda check: check.name)
def test_the_postgres_stores_keep_the_duty_of_every_port(
    check: StoreCheck, engine: Engine, migrated_database: ScratchDatabase
) -> None:
    # The checks seed through a connection that commits each call; the sign-in transaction under test is production's.
    with engine.execution_options(isolation_level="AUTOCOMMIT").connect() as committing:
        accounts = PostgresSubjectUserStore(committing)
        check.run(
            StoreAdapter(
                accounts=accounts,
                sessions=PostgresSessionStore(committing, accounts, sessions),
                transaction=PostgresSignIn(engine, LoggingAuditSink()).sign_in_transaction,
                transaction_in_another_process=SignInTransactionOver(
                    migrated_database.url, migrated_database.password_file
                ),
            )
        )
