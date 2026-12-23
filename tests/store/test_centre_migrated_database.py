"""Who the centre counts as present and what its book holds, over a migrated database: an account holds a live session
exactly when webauth's session gate admits the session it opened, whatever the row's times say; the book reads back
what it saved and the seats it wrote, locks the rows it reads until its transaction ends, and keeps nothing of a
transaction that fails."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.calling import BookEntry, CallOutcome, EndedCall, OpenInvitation
from agents.member import LARGEST_KEEP_DAYS
from fastapi.testclient import TestClient
from webauth.config import installed_web_auth_config
from webauth.ports import AccountKind
from webauth.postgres import SessionStoreError, stored_key
from webauth.testing import signed_in_session

from board.config.settings import read_database_settings
from board.store.accounts import LoggingAuditSink
from board.store.centre import Seat, accounts_with_a_live_session, open_centre_book
from board.store.postgres import PostgresSignIn, database_engine
from board.web.account import ACCOUNT_PATH
from board.web.centre import CENTRE
from tests.support.people import seed_account
from tests.support.serve import serve_and_run
from tests.support.sign_in import PUBLIC_ORIGIN
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from fastapi import FastAPI
    from sqlalchemy import Engine
    from webauth.config import SessionLifetime
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

SUBJECT = "subject-anna"
MINUTES = timedelta(minutes=10)
AGENT = "agent-mozart"
ANOTHER_AGENT = "agent-haydn"
OWNER = "owner-olga"
INVITER = "inviter-anna"
SOON = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
IMPATIENT = timedelta(milliseconds=100)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


class Window(Enum):
    """The span of the gate's lifetime a session's time is measured from."""

    NONE = auto()
    IDLE = auto()
    ABSOLUTE = auto()


@dataclass(frozen=True)
class Moment:
    """A time relative to now: `shift` from `ahead` times a window of the gate's lifetime."""

    window: Window
    shift: timedelta
    ahead: int = 1

    def offset_from_now(self, lifetime: SessionLifetime) -> timedelta:
        spans = {
            Window.NONE: timedelta(),
            Window.IDLE: timedelta(seconds=lifetime.idle_seconds),
            Window.ABSOLUTE: timedelta(seconds=lifetime.absolute_max_age_seconds),
        }
        return self.ahead * spans[self.window] + self.shift


@pytest.mark.parametrize(
    ("created", "expires", "live"),
    [
        pytest.param(Moment(Window.NONE, -MINUTES), Moment(Window.IDLE, -2 * MINUTES), True, id="live"),
        pytest.param(
            Moment(Window.ABSOLUTE, timedelta(0), -1), Moment(Window.NONE, -MINUTES), False, id="past-its-expiry"
        ),
        pytest.param(
            Moment(Window.NONE, MINUTES), Moment(Window.IDLE, timedelta(0)), False, id="created-ahead-of-the-clock"
        ),
        pytest.param(
            Moment(Window.NONE, -MINUTES), Moment(Window.IDLE, MINUTES), False, id="expiry-beyond-the-idle-window"
        ),
        pytest.param(
            Moment(Window.ABSOLUTE, -MINUTES, -1), Moment(Window.NONE, MINUTES), False, id="older-than-the-absolute-cap"
        ),
    ],
)
def test_an_account_holds_a_live_session_exactly_when_the_session_gate_admits_the_session(
    migrated_database: ScratchDatabase,
    engine: Engine,
    build_directory: Path,
    issuer: FakeIssuer,
    created: Moment,
    expires: Moment,
    live: bool,
) -> None:
    seed_account(migrated_database, SUBJECT)

    def read_and_ask(app: FastAPI) -> None:
        config = installed_web_auth_config(app)
        now = datetime.fromtimestamp(config.wall_clock(), UTC)
        lifetime = config.session_lifetime
        opened = signed_in_session(PostgresSignIn(engine, LoggingAuditSink()).sign_in_transaction, config, SUBJECT)
        with migrated_database.connect() as connection:
            connection.execute(
                "UPDATE sessions SET created_at = %s, expires_at = %s WHERE id_hash = %s",
                [
                    now + created.offset_from_now(lifetime),
                    now + expires.offset_from_now(lifetime),
                    stored_key(opened.session_id),
                ],
            )
        counted = SUBJECT in accounts_with_a_live_session(engine, now, lifetime)
        with TestClient(app, base_url=PUBLIC_ORIGIN, follow_redirects=False, cookies=dict(opened.cookies)) as client:
            admitted = client.get(ACCOUNT_PATH).status_code == HTTPStatus.OK

        assert (counted, admitted) == (live, live)

    serve_and_run(build_directory, issuer, read_and_ask)


def an_invitation() -> OpenInvitation:
    return OpenInvitation(id="invitation", expires_at=SOON, owner=OWNER, bound_to=CENTRE.id, inviter=INVITER)


def an_ended_call(outcome: CallOutcome) -> EndedCall:
    return EndedCall(inviter=INVITER, outcome=outcome, at=SOON)


@pytest.fixture
def book_accounts(migrated_database: ScratchDatabase) -> None:
    """The agent account and the two person accounts an invitation or an ended call names."""
    seed_account(migrated_database, AGENT, kind=AccountKind.AGENT)
    seed_account(migrated_database, OWNER)
    seed_account(migrated_database, INVITER)


def rows_of_the_book(database: ScratchDatabase) -> list[str]:
    return [agent for (agent,) in database.rows("SELECT agent_account_id FROM centre_book")]


@pytest.mark.usefixtures("book_accounts")
@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(BookEntry(epoch=2), id="an-epoch-alone"),
        pytest.param(BookEntry(epoch=2, invitation=an_invitation()), id="an-open-invitation"),
        *(
            pytest.param(BookEntry(epoch=1, ended_call=an_ended_call(outcome)), id=f"an-ended-call-{outcome.value}")
            for outcome in CallOutcome
        ),
    ],
)
def test_a_saved_entry_reads_back_as_saved_locked_or_not(engine: Engine, entry: BookEntry) -> None:
    with open_centre_book(engine) as book:
        book.entries([AGENT])
        book.save(AGENT, entry)

    with open_centre_book(engine) as book:
        assert (book.entries([AGENT]), book.entry_unlocked(AGENT)) == ({AGENT: entry}, entry)


@pytest.mark.usefixtures("book_accounts")
def test_an_entry_saved_over_another_replaces_it_whole(engine: Engine) -> None:
    with open_centre_book(engine) as book:
        book.entries([AGENT])
        book.save(AGENT, BookEntry(epoch=3, invitation=an_invitation()))
        book.save(AGENT, BookEntry(epoch=3, ended_call=an_ended_call(CallOutcome.NO_ANSWER)))

    with open_centre_book(engine) as book:
        assert book.entry_unlocked(AGENT) == BookEntry(epoch=3, ended_call=an_ended_call(CallOutcome.NO_ANSWER))


@pytest.mark.usefixtures("book_accounts")
def test_the_first_read_of_an_agent_gives_it_epoch_zero_and_a_row_and_an_unlocked_read_gives_it_neither_a_row_nor_more(
    migrated_database: ScratchDatabase, engine: Engine
) -> None:
    with open_centre_book(engine) as book:
        unlocked = book.entry_unlocked(AGENT)
    rows_after_the_unlocked_read = rows_of_the_book(migrated_database)

    with open_centre_book(engine) as book:
        locked = book.entries([AGENT])

    assert (unlocked, rows_after_the_unlocked_read) == (BookEntry(epoch=0), [])
    assert (locked, rows_of_the_book(migrated_database)) == ({AGENT: BookEntry(epoch=0)}, [AGENT])


@pytest.mark.usefixtures("book_accounts")
def test_an_agent_without_an_account_is_not_among_the_entries_and_gets_no_row(
    migrated_database: ScratchDatabase, engine: Engine
) -> None:
    with open_centre_book(engine) as book:
        entries = book.entries([AGENT, "agent-without-an-account"])

    assert (entries, rows_of_the_book(migrated_database)) == ({AGENT: BookEntry(epoch=0)}, [AGENT])


def seat_save_and_fail(engine: Engine) -> None:
    with open_centre_book(engine) as book:
        book.entries([AGENT])
        book.seat(AGENT, generation="stay-1", owner=OWNER, name="Mozart", keep_days=None)
        book.save(AGENT, BookEntry(epoch=5))
        raise ZeroDivisionError


@pytest.mark.usefixtures("book_accounts")
def test_an_act_that_raises_keeps_neither_the_seat_nor_the_entry(
    migrated_database: ScratchDatabase, engine: Engine
) -> None:
    with pytest.raises(ZeroDivisionError):
        seat_save_and_fail(engine)

    assert (rows_of_the_book(migrated_database), migrated_database.rows("SELECT count(*) FROM centre_seats")) == (
        [],
        [(0,)],
    )


@pytest.mark.usefixtures("book_accounts")
@pytest.mark.parametrize(
    "keep_days",
    [
        pytest.param(None, id="no-keep-period"),
        pytest.param(1, id="one-day"),
        pytest.param(LARGEST_KEEP_DAYS, id="the-largest-keep-period"),
    ],
)
def test_a_seat_reads_back_as_written(
    migrated_database: ScratchDatabase, engine: Engine, keep_days: int | None
) -> None:
    with open_centre_book(engine) as book:
        book.entries([AGENT])
        book.seat(AGENT, generation="stay-1", owner=OWNER, name="Mozart", keep_days=keep_days)

    with open_centre_book(engine) as book:
        seats = book.seats()
    assert seats == {
        AGENT: Seat(generation="stay-1", owner=OWNER, name="Mozart", keep_days=keep_days, admitted=frozenset())
    }
    assert migrated_database.rows(
        "SELECT account_id, generation, owner_account_id, name, keep_days FROM centre_seats"
    ) == [(AGENT, "stay-1", OWNER, "Mozart", keep_days)]


@pytest.mark.usefixtures("book_accounts")
@pytest.mark.parametrize(
    "admitted",
    [
        pytest.param((), id="nobody-admitted"),
        pytest.param((OWNER, INVITER), id="two-people-admitted"),
    ],
)
def test_a_seat_reads_back_with_the_people_admitted_to_its_stay(engine: Engine, admitted: tuple[str, ...]) -> None:
    with open_centre_book(engine) as book:
        book.entries([AGENT])
        book.seat(AGENT, generation="stay-1", owner=OWNER, name="Mozart", keep_days=None)
        if admitted:
            book.admit(AGENT, admitted)

    with open_centre_book(engine) as book:
        assert book.seats() == {
            AGENT: Seat(generation="stay-1", owner=OWNER, name="Mozart", keep_days=None, admitted=frozenset(admitted))
        }


@pytest.mark.usefixtures("book_accounts")
def test_an_unseated_agent_holds_no_seat_and_the_seat_of_another_agent_stays(
    migrated_database: ScratchDatabase, engine: Engine
) -> None:
    seed_account(migrated_database, ANOTHER_AGENT, kind=AccountKind.AGENT)
    with open_centre_book(engine) as book:
        book.entries([AGENT, ANOTHER_AGENT])
        book.seat(AGENT, generation="stay-1", owner=OWNER, name="Mozart", keep_days=None)
        book.seat(ANOTHER_AGENT, generation="stay-2", owner=OWNER, name="Haydn", keep_days=None)

    with open_centre_book(engine) as book:
        book.entries([AGENT])
        book.unseat(AGENT)

    with open_centre_book(engine) as book:
        assert book.seats() == {
            ANOTHER_AGENT: Seat(generation="stay-2", owner=OWNER, name="Haydn", keep_days=None, admitted=frozenset())
        }


@pytest.mark.usefixtures("book_accounts")
def test_a_read_waits_on_the_transaction_that_holds_the_agents_row_and_answers_a_store_error_at_the_lock_timeout(
    engine: Engine,
) -> None:
    with open_centre_book(engine) as committing:
        committing.entries([AGENT])

    with open_centre_book(engine) as holder:
        holder.entries([AGENT])

        with (
            database_engine(read_database_settings(), lock_timeout=IMPATIENT) as impatient,
            pytest.raises(SessionStoreError),
            open_centre_book(impatient) as waiting,
        ):
            waiting.entries([AGENT])


def first_read_of_the_agent(engine: Engine) -> Mapping[str, BookEntry]:
    with open_centre_book(engine) as book:
        return book.entries([AGENT])


@pytest.mark.usefixtures("book_accounts")
def test_a_first_read_waits_for_the_transaction_that_inserted_the_agents_row_and_reads_the_row_it_wrote(
    migrated_database: ScratchDatabase,
) -> None:
    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        database_engine(read_database_settings(), lock_timeout=None) as patient,
    ):
        with migrated_database.connect() as inserting, inserting.transaction():
            inserting.execute("INSERT INTO centre_book (agent_account_id, epoch) VALUES (%s, %s)", [AGENT, 7])
            read = pool.submit(first_read_of_the_agent, patient)
            wait_for(lambda: migrated_database.waiting_for_a_lock() == 1)

        assert read.result(WAIT_SECONDS) == {AGENT: BookEntry(epoch=7)}
