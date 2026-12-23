"""The centre's calling control composed by `board serve` over a migrated database: a press opens an invitation bound to
the centre that the agent's standing reads and that wakes its listen, every read first settles the book, the inviter's
row reads by what the book holds, and a send-away removes the seat of a seated agent in one transaction under its row
lock, raises its epoch and wakes its listen."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.calling import (
    BookEntry,
    CallOutcome,
    ControlOutcome,
    ControlRefusal,
    ControlRowState,
    EndedCall,
)
from agents.member import STANDING_URI, Invitation, RelayedCallRefusal, Standing, StandingState

from board.config.settings import read_database_settings
from board.store.centre import open_centre_book
from board.store.postgres import database_engine
from board.web.centre import CENTRE, TOLD_FOR
from tests.support.calling import (
    AGENT_NAME,
    MEMBER_OF_THE_OWNERS_GROUP,
    OWNER,
    VIEWER,
    PublishRefusingPlaceStore,
    ServedCentre,
    WakeRecordingPlaceStore,
    a_list_of,
    an_invitation_by,
    an_open_call,
    everyone_agrees,
    put_in_the_book,
    serve_the_centre,
    the_book_holds,
    the_owner_leaves,
    the_place_store,
    the_seats_hold,
)
from tests.support.mcp import AGENT_SUBJECT
from tests.support.people import seat_account, seed_account
from tests.support.sign_in import LOGIN_GROUP
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

OTHER = "other-person"
JUST_NOW = timedelta(seconds=1)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def an_ended_call_of(inviter: str, outcome: CallOutcome, at: datetime) -> EndedCall:
    return EndedCall(inviter=inviter, outcome=outcome, at=at)


def test_a_press_opens_an_invitation_that_the_agents_standing_reads_and_that_wakes_its_listen_once(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def press(centre: ServedCentre) -> None:
        put_in_the_book(BookEntry(epoch=2))

        answer = centre.press()
        held = the_book_holds().invitation
        standing = centre.standing()
        pulse = centre.listen.next_pulse()

        assert (answer.status_code, centre.rows()) == (HTTPStatus.OK, [(ControlRowState.INVITING, AGENT_NAME, None)])
        assert held is not None
        assert (held.inviter, held.owner, held.bound_to) == (VIEWER, OWNER, CENTRE.id)
        assert list(standing.standings) == [
            Standing(
                place=CENTRE,
                state=StandingState.INVITED,
                invitation=Invitation(id=held.id, epoch=2, expires_at=held.expires_at),
            )
        ]
        assert pulse == STANDING_URI
        assert store.standings_woken() == [AGENT_SUBJECT]

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        press,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_a_second_press_by_the_inviter_keeps_the_invitation_and_wakes_nobody_again(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def press_twice(centre: ServedCentre) -> None:
        centre.press()
        first = the_book_holds()

        second_answer = centre.press()

        assert (second_answer.status_code, the_book_holds()) == (HTTPStatus.OK, first)
        assert store.standings_woken() == [AGENT_SUBJECT]

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        press_twice,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_a_press_on_an_agent_that_another_person_invited_answers_agent_unavailable_and_keeps_the_invitation(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    seed_account(migrated_database, OTHER, sessions=1)

    def press(centre: ServedCentre) -> None:
        invitation = an_open_call(epoch=0, inviter=OTHER)
        put_in_the_book(invitation)

        answer = centre.press()

        assert (answer.status_code, answer.json()) == (
            HTTPStatus.CONFLICT,
            {"refusal": ControlRefusal.AGENT_UNAVAILABLE},
        )
        assert the_book_holds() == invitation

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        press,
        sharing_list=lambda: a_list_of(VIEWER, OWNER, OTHER),
    )


def an_open_invitation(_now: datetime) -> BookEntry:
    return an_open_call(epoch=0)


def a_lapsed_invitation(now: datetime) -> BookEntry:
    return BookEntry(epoch=0, invitation=an_invitation_by(VIEWER, now - JUST_NOW))


def a_call_that_ended(inviter: str, ago: timedelta) -> Callable[[datetime], BookEntry]:
    return lambda now: BookEntry(epoch=0, ended_call=an_ended_call_of(inviter, CallOutcome.BUSY, now - ago))


def an_invitation_of_another_person(_now: datetime) -> BookEntry:
    return an_open_call(epoch=0, inviter=OTHER)


def no_call(_now: datetime) -> BookEntry:
    return BookEntry(epoch=0)


@pytest.mark.parametrize(
    ("book", "rows"),
    [
        pytest.param(
            no_call, [(ControlRowState.AVAILABLE, AGENT_NAME, None)], id="available-while-the-book-holds-no-call"
        ),
        pytest.param(
            an_open_invitation,
            [(ControlRowState.INVITING, AGENT_NAME, None)],
            id="inviting-while-the-invitation-stands",
        ),
        pytest.param(
            a_lapsed_invitation,
            [(ControlRowState.ENDED, AGENT_NAME, ControlOutcome.NO_ANSWER)],
            id="ended-with-no-answer-once-the-invitation-lapsed",
        ),
        pytest.param(
            a_call_that_ended(VIEWER, JUST_NOW),
            [(ControlRowState.ENDED, AGENT_NAME, ControlOutcome.BUSY)],
            id="ended-with-its-outcome-within-the-told-span",
        ),
        pytest.param(
            a_call_that_ended(VIEWER, 2 * TOLD_FOR),
            [(ControlRowState.AVAILABLE, AGENT_NAME, None)],
            id="available-once-the-told-span-is-over",
        ),
        pytest.param(an_invitation_of_another_person, [], id="no-row-while-another-person-s-invitation-stands"),
        pytest.param(
            a_call_that_ended(OTHER, JUST_NOW),
            [(ControlRowState.AVAILABLE, AGENT_NAME, None)],
            id="available-after-another-person-s-call-ended",
        ),
    ],
)
def test_the_inviters_row_reads_what_the_book_holds(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    book: Callable[[datetime], BookEntry],
    rows: list[tuple[str, str, str | None]],
) -> None:
    seed_account(migrated_database, OTHER)

    def read(centre: ServedCentre) -> None:
        put_in_the_book(book(datetime.now(UTC)))

        assert centre.rows() == rows

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, read, **everyone_agrees(VIEWER, OWNER))


@pytest.mark.parametrize(
    ("leaves", "calls_again"),
    [
        pytest.param(None, True, id="under-no-list-the-agent-may-be-called-again"),
        pytest.param(the_owner_leaves, False, id="while-the-owner-is-away-it-may-not"),
    ],
)
def test_an_ended_row_says_whether_a_press_would_call_the_agent_again(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    leaves: Callable[[ScratchDatabase], None] | None,
    calls_again: bool,
) -> None:
    def read(centre: ServedCentre) -> None:
        put_in_the_book(a_call_that_ended(VIEWER, JUST_NOW)(datetime.now(UTC)))
        if leaves is not None:
            leaves(migrated_database)

        rows = centre.agents().json()["rows"]

        assert [(row["state"], row["callsAgain"]) for row in rows] == [(ControlRowState.ENDED, calls_again)]

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, read)


def test_a_read_writes_the_end_of_a_lapsed_invitation_as_no_answer_at_its_end_and_wakes_nobody(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def read(centre: ServedCentre) -> None:
        ends = datetime.now(UTC) - JUST_NOW
        put_in_the_book(BookEntry(epoch=3, invitation=an_invitation_by(VIEWER, ends)))

        centre.agents()

        assert the_book_holds() == BookEntry(epoch=3, ended_call=an_ended_call_of(VIEWER, CallOutcome.NO_ANSWER, ends))
        assert store.standings_woken() == []

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        read,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_a_read_forgets_an_ended_call_past_its_told_span_and_wakes_nobody(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def read(centre: ServedCentre) -> None:
        ended = an_ended_call_of(VIEWER, CallOutcome.BUSY, datetime.now(UTC) - 2 * TOLD_FOR)
        put_in_the_book(BookEntry(epoch=4, ended_call=ended))

        centre.agents()

        assert the_book_holds() == BookEntry(epoch=4)
        assert store.standings_woken() == []

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        read,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_a_read_ends_an_invitation_whose_owner_left_with_owner_away_and_wakes_the_agents_listen(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def read(centre: ServedCentre) -> None:
        put_in_the_book(an_open_call(epoch=0))
        the_owner_leaves(migrated_database)

        rows = centre.rows()

        ended = the_book_holds().ended_call
        assert rows == [(ControlRowState.ENDED, AGENT_NAME, ControlOutcome.OWNER_ABSENT)]
        assert ended is not None
        assert (ended.inviter, ended.outcome) == (VIEWER, CallOutcome.OWNER_AWAY)
        assert (centre.listen.next_pulse(), store.standings_woken()) == (STANDING_URI, [AGENT_SUBJECT])

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        read,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_the_agents_own_standing_read_settles_an_invitation_whose_owner_left_and_wakes_its_listen(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def read(centre: ServedCentre) -> None:
        put_in_the_book(an_open_call(epoch=0))
        the_owner_leaves(migrated_database)

        standing = centre.standing()

        ended = the_book_holds().ended_call
        assert list(standing.standings) == []
        assert ended is not None
        assert ended.outcome is CallOutcome.OWNER_AWAY
        assert (centre.listen.next_pulse(), store.standings_woken()) == (STANDING_URI, [AGENT_SUBJECT])

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        read,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_the_agents_own_standing_read_of_a_lapsed_invitation_reads_none_and_wakes_nobody(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def read(centre: ServedCentre) -> None:
        put_in_the_book(a_lapsed_invitation(datetime.now(UTC)))

        standing = centre.standing()

        ended = the_book_holds().ended_call
        assert list(standing.standings) == []
        assert ended is not None
        assert ended.outcome is CallOutcome.NO_ANSWER
        assert store.standings_woken() == []

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        read,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_the_agents_own_standing_read_of_an_agent_with_no_row_in_the_book_reads_none_and_inserts_no_row(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(centre: ServedCentre) -> None:
        standing = centre.standing()

        assert list(standing.standings) == []
        assert migrated_database.rows("SELECT agent_account_id FROM centre_book") == []

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, read, **everyone_agrees(VIEWER, OWNER))


def test_a_wake_the_place_store_refuses_still_answers_the_call_and_keeps_the_invitation(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def press(centre: ServedCentre) -> None:
        answer = centre.press()

        assert (answer.status_code, centre.rows()) == (HTTPStatus.OK, [(ControlRowState.INVITING, AGENT_NAME, None)])
        assert the_book_holds().invitation is not None

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        press,
        place_store=the_place_store(PublishRefusingPlaceStore()),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_a_press_that_waited_on_the_lock_while_the_agent_was_seated_answers_agent_unavailable_and_opens_nothing(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def press(centre: ServedCentre) -> None:
        put_in_the_book(BookEntry(epoch=0))
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            database_engine(read_database_settings()) as engine,
            open_centre_book(engine) as holder,
        ):
            holder.entries([AGENT_SUBJECT])
            answer = pool.submit(centre.press)
            wait_for(lambda: migrated_database.waiting_for_a_lock() == 1)
            holder.seat(AGENT_SUBJECT, generation="stay-1", owner=OWNER, name=AGENT_NAME, keep_days=None)
        pressed = answer.result(WAIT_SECONDS)

        assert (pressed.status_code, pressed.json()) == (
            HTTPStatus.CONFLICT,
            {"refusal": ControlRefusal.AGENT_UNAVAILABLE},
        )
        assert the_book_holds() == BookEntry(epoch=0)

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, press, **everyone_agrees(VIEWER, OWNER))


@pytest.mark.parametrize(
    ("groups", "owner"),
    [
        pytest.param(MEMBER_OF_THE_OWNERS_GROUP, OWNER, id="by-a-member-of-the-owners-group"),
        pytest.param((LOGIN_GROUP,), VIEWER, id="by-the-owner-in-no-owners-group"),
    ],
)
def test_a_send_away_removes_the_seat_raises_the_epoch_and_wakes_the_agents_listen_once(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    groups: tuple[str, ...],
    owner: str,
) -> None:
    store = WakeRecordingPlaceStore()

    def send_away(centre: ServedCentre) -> None:
        put_in_the_book(BookEntry(epoch=3))
        seat_account(AGENT_SUBJECT, owner=owner, name=AGENT_NAME, admitted=(VIEWER, OWNER))
        seated_rows = centre.rows()
        window_before = centre.window()

        answer = centre.send_away()
        pulse = centre.listen.next_pulse()

        assert (seated_rows, window_before is not None) == ([(ControlRowState.HERE, AGENT_NAME, None)], True)
        assert (answer.status_code, centre.rows()) == (
            HTTPStatus.OK,
            [(ControlRowState.AVAILABLE, AGENT_NAME, None)],
        )
        assert (the_seats_hold(), the_book_holds()) == ({}, BookEntry(epoch=4))
        assert (list(centre.standing().standings), centre.window()) == ([], None)
        assert centre.ask() == RelayedCallRefusal.NOT_HELD
        assert pulse == STANDING_URI
        assert store.standings_woken() == [AGENT_SUBJECT]

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        send_away,
        groups=groups,
        owner=owner,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_a_send_away_that_waited_on_the_lock_while_another_removed_the_seat_answers_agent_unavailable(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def send_away(centre: ServedCentre) -> None:
        put_in_the_book(BookEntry(epoch=3))
        seat_account(AGENT_SUBJECT, owner=OWNER, name=AGENT_NAME)
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            database_engine(read_database_settings()) as engine,
            open_centre_book(engine) as holder,
        ):
            holder.entries([AGENT_SUBJECT])
            answer = pool.submit(centre.send_away)
            wait_for(lambda: migrated_database.waiting_for_a_lock() == 1)
            holder.unseat(AGENT_SUBJECT)
            holder.save(AGENT_SUBJECT, BookEntry(epoch=4))
        sent = answer.result(WAIT_SECONDS)

        assert (sent.status_code, sent.json()) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.AGENT_UNAVAILABLE})
        assert (the_seats_hold(), the_book_holds()) == ({}, BookEntry(epoch=4))

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, send_away, **everyone_agrees(VIEWER, OWNER))
