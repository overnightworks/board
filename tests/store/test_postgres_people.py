"""Board's person holdings against the sign-in lock that every sign-in, logout and token admission takes."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import TYPE_CHECKING, override

import pytest
from webauth.ports import AccountKind, HeldExport, PersonCounts

from board.store.accounts import LoggingAuditSink
from board.store.people import CentreHoldings, PostgresPersonHoldings
from board.store.postgres import SIGN_IN_LOCK_KEY, PostgresSignIn
from tests.support.object_store import InMemoryObjectStore
from tests.support.people import AGENT, PERSON, held, seed_account, seed_card
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from collections.abc import Generator

    from sqlalchemy import Engine

    from board.store.centre import PostgresCentreBook
    from board.store.people import TakeOff
    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration


class HoldsNothingOnTheCentre(CentreHoldings):
    """The centre's holdings of a person that hold nothing, so that the erasure is judged on the sign-in lock alone."""

    @override
    def export(self, book: PostgresCentreBook, subject: str) -> HeldExport:
        return HeldExport(data={}, files=(), withheld=())

    @override
    def census(self, book: PostgresCentreBook, subject: str) -> PersonCounts:
        return PersonCounts(kinds=(), affects_others=())

    @contextmanager
    @override
    def erasing(self, subject: str) -> Generator[TakeOff]:
        yield lambda _book, _kind: PersonCounts(kinds=(), affects_others=())


def test_an_erasure_waits_for_a_sign_in_entry_that_holds_the_lock_and_then_removes_the_account_its_sessions_and_cards(
    engine: Engine, migrated_database: ScratchDatabase
) -> None:
    seed_account(migrated_database, PERSON, sessions=2)
    seed_account(migrated_database, AGENT, kind=AccountKind.AGENT)
    seed_card(migrated_database, AGENT, item=1, concerned=[PERSON])
    before = held(migrated_database)
    holdings = PostgresPersonHoldings(
        PostgresSignIn(engine, LoggingAuditSink()), InMemoryObjectStore(), HoldsNothingOnTheCentre()
    )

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
    assert isinstance(counts, PersonCounts)
    assert [(kind.kind, kind.count) for kind in counts.kinds] == [
        ("account", 1),
        ("card", 1),
        ("card_report", 0),
        ("attachment", 0),
    ]
    assert held(migrated_database)[2] == []
    assert [account_id for account_id, *_ in held(migrated_database)[0]] == [AGENT]
