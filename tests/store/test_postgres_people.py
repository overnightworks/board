"""Board's person holdings against the sign-in lock that every sign-in, logout and token admission of every pod takes."""

from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import pytest

from board.store.accounts import LoggingAuditSink
from board.store.people import PostgresPersonHoldings
from board.store.postgres import SIGN_IN_LOCK_KEY, PostgresSignIn
from tests.support.people import held, seed_account
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

PERSON = "subject-anna"


def test_an_erasure_waits_for_a_sign_in_entry_that_holds_the_lock_and_then_removes_the_account_and_its_sessions(
    engine: Engine, migrated_database: ScratchDatabase
) -> None:
    seed_account(migrated_database, PERSON, sessions=2)
    before = held(migrated_database)
    holdings = PostgresPersonHoldings(PostgresSignIn(engine, LoggingAuditSink()))

    with migrated_database.connect() as holder, ThreadPoolExecutor(max_workers=1) as pool:
        holder.execute("SELECT pg_advisory_lock(%s)", [SIGN_IN_LOCK_KEY])
        try:
            erasure = pool.submit(holdings.erase, PERSON)
            wait_for(lambda: migrated_database.waiting_for_advisory_lock() == 1)
            held_while_waiting = held(migrated_database)
        finally:
            holder.execute("SELECT pg_advisory_unlock(%s)", [SIGN_IN_LOCK_KEY])
        counts = erasure.result(WAIT_SECONDS)

    assert held_while_waiting == before
    assert [(kind.kind, kind.count) for kind in counts.kinds] == [("account", 1)]
    assert held(migrated_database) == ([], [])
