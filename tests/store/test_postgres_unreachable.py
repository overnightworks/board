import asyncio
from operator import methodcaller

import pytest
from webauth.ports import StoreUnavailableError

from board.config.settings import read_database_settings
from board.store.accounts import LoggingAuditSink
from board.store.postgres import DatabaseReadiness, PostgresSignIn, database_engine

pytestmark = pytest.mark.integration


def test_a_database_nobody_listens_for_does_not_answer(unreachable_database_url: str) -> None:
    with database_engine(read_database_settings()) as engine:
        answers = asyncio.run(DatabaseReadiness(engine)())

    assert answers is False


@pytest.mark.parametrize(
    "open_transaction",
    [methodcaller("sign_in_transaction"), methodcaller("session_transaction")],
    ids=["sign-in transaction", "session transaction"],
)
def test_a_transaction_over_a_database_nobody_listens_for_is_unavailable_not_a_bare_driver_error(
    unreachable_database_url: str, open_transaction: methodcaller
) -> None:
    with database_engine(read_database_settings()) as engine:
        sign_in = PostgresSignIn(engine, LoggingAuditSink())

        with pytest.raises(StoreUnavailableError), open_transaction(sign_in):
            pytest.fail("the transaction opened over a database nobody listens for")
