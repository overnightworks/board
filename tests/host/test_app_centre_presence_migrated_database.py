"""While a realm agent sits at the centre, a present person's valid no, its owner's valid no whether or not the owner is
signed in, or a list that is not valid ends its stay as a send-away does, at every centre read and act: the seat goes,
the epoch rises once and the agent's standing is woken once. The no of another person with no live session ends nothing,
and an agent's read that has nothing to change takes no lock. A person is present only once admitted to the stay, at the
accept or at her first read on a list that knows her yes, and an admission wakes the seated agents' windows. The centre
runs over a migrated database, and the list is a holder the test flips."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.calling import BookEntry, ControlRefusal
from agents.member import (
    ACCEPT_INVITATION_TOOL,
    DECLINE_INVITATION_TOOL,
    STANDING_URI,
    PartyKind,
    RelayedCallRefusal,
)
from webauth.ports import AccountKind

from board.config.settings import read_database_settings
from board.store.centre import open_centre_book
from board.store.postgres import database_engine
from board.web.calling import CENTRE_AGENTS_PATH
from tests.support.calling import (
    OWNER,
    VIEWER,
    ListHolder,
    ServedCentre,
    WakeRecordingPlaceStore,
    a_list_of,
    a_person_leaves,
    accept_arguments,
    an_open_call,
    decline_arguments,
    put_in_the_book,
    serve_the_centre,
    signed_in,
    the_book_holds,
    the_owner_leaves,
    the_place_store,
    the_seats_hold,
)
from tests.support.mcp import AGENT_SUBJECT, resource_token, resources_listed_to, standing_read_by, tool_called_by
from tests.support.people import seat_account, seed_account
from tests.support.waiting import WAIT_SECONDS

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from pathlib import Path

    from agents.sharing import SharingList
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

SECOND = "second-person"
ANOTHER_AGENT = "another-agent"
EPOCH = 3
CARDS = "SELECT item FROM cards"
ADMITTED = "SELECT person_account_id FROM centre_admissions ORDER BY person_account_id"
NOT_KNOWN_YES = {"refusal": "not-known-yes"}

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def a_list_past_its_end(*yes: str) -> SharingList:
    return a_list_of(*yes).model_copy(update={"valid_until": datetime.now(UTC) - timedelta(seconds=1)})


def another_agents_token(issuer: FakeIssuer, mcp_url: str) -> str:
    return resource_token(issuer, mcp_url, ANOTHER_AGENT, {"agent_owner": OWNER})


def seated(admitted: Collection[str] = ()) -> None:
    """The agent's seat, to which the `admitted` people are admitted, and its book at `EPOCH`."""
    put_in_the_book(BookEntry(epoch=EPOCH))
    seat_account(AGENT_SUBJECT, owner=OWNER, admitted=admitted)


def seated_while(holder: ListHolder, sharing_list: SharingList | None) -> None:
    """The agent's seat and its book at `EPOCH`, then the list `sharing_list`."""
    seated()
    holder.current = sharing_list


def its_stay_goes_on(store: WakeRecordingPlaceStore) -> None:
    """The seat and the epoch as they were, and nothing woken."""
    assert list(the_seats_hold()) == [AGENT_SUBJECT]
    assert the_book_holds() == BookEntry(epoch=EPOCH)
    assert store.standings_woken() == []


def its_stay_has_ended(centre: ServedCentre, store: WakeRecordingPlaceStore, database: ScratchDatabase) -> None:
    """No seat, the epoch risen by one, one wake of the agent's standing, and no window for the agent."""
    assert the_seats_hold() == {}
    assert the_book_holds() == BookEntry(epoch=EPOCH + 1)
    assert store.standings_woken() == [AGENT_SUBJECT]
    assert centre.window() is None
    assert database.rows(CARDS) == []


type Act = Callable[[ServedCentre, FakeIssuer, str], None]


def her_own_read(centre: ServedCentre, issuer: FakeIssuer, _mcp_url: str) -> None:
    with signed_in(centre.port, issuer, SECOND) as client:
        assert client.get(CENTRE_AGENTS_PATH).status_code == HTTPStatus.OK


def another_persons_read(centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str) -> None:
    assert centre.agents().status_code == HTTPStatus.OK


def another_persons_call(centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str) -> None:
    answer = centre.press()
    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.NOT_EVERYONE_AGREED})


def another_persons_send_away(centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str) -> None:
    answer = centre.send_away()
    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.AGENT_UNAVAILABLE})


def the_agents_resource_list(centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str) -> None:
    assert resources_listed_to(centre.port, centre.token) == [STANDING_URI]


def the_agents_window_read(centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str) -> None:
    assert centre.window() is None


def the_agents_standing_read(centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str) -> None:
    assert list(centre.standing().standings) == []


def the_agents_ask_is_refused_not_held_and_keeps_no_card(
    centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str
) -> None:
    assert centre.ask() == RelayedCallRefusal.NOT_HELD


def another_agents_accept(centre: ServedCentre, issuer: FakeIssuer, mcp_url: str) -> None:
    token = another_agents_token(issuer, mcp_url)
    tool_called_by(centre.port, mcp_url, token, ACCEPT_INVITATION_TOOL, accept_arguments(epoch=0), None)


def another_agents_decline(centre: ServedCentre, issuer: FakeIssuer, mcp_url: str) -> None:
    token = another_agents_token(issuer, mcp_url)
    tool_called_by(centre.port, mcp_url, token, DECLINE_INVITATION_TOOL, decline_arguments(epoch=0), None)


@pytest.mark.parametrize(
    "act",
    [
        pytest.param(her_own_read, id="her-own-read"),
        pytest.param(another_persons_read, id="another-persons-read"),
        pytest.param(another_persons_call, id="another-persons-call"),
        pytest.param(another_persons_send_away, id="another-persons-send-away"),
        pytest.param(the_agents_resource_list, id="the-agents-resource-list"),
        pytest.param(the_agents_window_read, id="the-agents-window-read"),
        pytest.param(the_agents_standing_read, id="the-agents-standing-read"),
        pytest.param(
            the_agents_ask_is_refused_not_held_and_keeps_no_card,
            id="the-agents-ask-is-refused-not-held-and-keeps-no-card",
        ),
        pytest.param(another_agents_accept, id="another-agents-accept"),
        pytest.param(another_agents_decline, id="another-agents-decline"),
    ],
)
def test_a_present_persons_valid_no_ends_the_stay_as_a_send_away_does_at_every_centre_read_and_act(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str, act: Act
) -> None:
    store = WakeRecordingPlaceStore()
    holder = ListHolder(a_list_of(VIEWER, OWNER, SECOND))

    def run(centre: ServedCentre) -> None:
        with signed_in(centre.port, issuer, SECOND) as client:
            seated()
            assert client.get(CENTRE_AGENTS_PATH).status_code == HTTPStatus.OK
            its_stay_goes_on(store)
            holder.current = a_list_of(VIEWER, OWNER)

            act(centre, issuer, mcp_url)

            its_stay_has_ended(centre, store, migrated_database)

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        run,
        place_store=the_place_store(store),
        sharing_list=lambda: holder.current,
    )


@pytest.mark.parametrize(
    "ended_list",
    [
        pytest.param(None, id="no-list"),
        pytest.param(a_list_past_its_end(VIEWER, OWNER), id="a-list-past-its-end"),
    ],
)
def test_a_list_that_is_not_valid_ends_the_stay_at_the_next_centre_read(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    ended_list: SharingList | None,
) -> None:
    store = WakeRecordingPlaceStore()
    holder = ListHolder(a_list_of(VIEWER, OWNER))

    def read(centre: ServedCentre) -> None:
        seated_while(holder, ended_list)

        answer = centre.agents()

        assert answer.status_code == HTTPStatus.OK
        its_stay_has_ended(centre, store, migrated_database)

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        read,
        place_store=the_place_store(store),
        sharing_list=lambda: holder.current,
    )


def test_the_no_of_a_signed_out_person_who_is_admitted_and_not_the_owner_ends_no_stay(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def read(centre: ServedCentre) -> None:
        seed_account(migrated_database, SECOND, sessions=1)
        seated(admitted=(VIEWER, OWNER, SECOND))
        a_person_leaves(migrated_database, SECOND)

        answer = centre.agents()

        assert answer.status_code == HTTPStatus.OK
        its_stay_goes_on(store)

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        read,
        place_store=the_place_store(store),
        sharing_list=lambda: a_list_of(VIEWER, OWNER),
    )


def test_a_signed_out_owners_no_ends_the_stay(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()
    holder = ListHolder(a_list_of(VIEWER, OWNER))

    def run(centre: ServedCentre) -> None:
        seated(admitted=(VIEWER, OWNER))
        the_owner_leaves(migrated_database)
        the_standing_is_held(centre, issuer, mcp_url)
        its_stay_goes_on(store)
        holder.current = a_list_of(VIEWER)

        the_agents_standing_read(centre, issuer, mcp_url)

        its_stay_has_ended(centre, store, migrated_database)

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        run,
        place_store=the_place_store(store),
        sharing_list=lambda: holder.current,
    )


def the_window_is_served(centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str) -> None:
    assert centre.window() is not None


def the_standing_is_held(centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str) -> None:
    assert len(centre.standing().standings) == 1


@pytest.mark.parametrize(
    "read",
    [
        pytest.param(the_window_is_served, id="the-window-read"),
        pytest.param(the_standing_is_held, id="the-standing-read"),
    ],
)
def test_an_agents_read_whose_settle_and_end_of_stay_check_change_nothing_takes_no_lock(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    read: Act,
) -> None:
    holder = ListHolder(a_list_of(VIEWER, OWNER))

    def read_while_another_transaction_holds_the_row(centre: ServedCentre) -> None:
        seated_while(holder, a_list_of(VIEWER, OWNER))
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            database_engine(read_database_settings()) as engine,
            open_centre_book(engine) as locking,
        ):
            locking.entries([AGENT_SUBJECT])
            pool.submit(read, centre, issuer, mcp_url).result(WAIT_SECONDS)

        assert list(the_seats_hold()) == [AGENT_SUBJECT]

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        read_while_another_transaction_holds_the_row,
        sharing_list=lambda: holder.current,
    )


def an_accept_by_the_agent(centre: ServedCentre) -> None:
    """The agent's accept of the viewer's call, which the book holds open for an hour."""
    epoch = the_book_holds().epoch
    put_in_the_book(an_open_call(epoch=epoch))

    assert not centre.answer(ACCEPT_INVITATION_TOOL, accept_arguments(epoch=epoch)).is_error


def the_window_lists_these_people(centre: ServedCentre) -> list[str]:
    window = centre.window()
    assert window is not None
    return [party.principal.sub for party in window.present or () if party.kind is PartyKind.PERSON]


def she_reads_the_centre(centre: ServedCentre, issuer: FakeIssuer) -> int:
    """The status of her read of the centre's agents, as a person who signs in anew."""
    with signed_in(centre.port, issuer, SECOND) as client:
        return client.get(CENTRE_AGENTS_PATH).status_code


def she_signs_in(centre: ServedCentre, issuer: FakeIssuer) -> None:
    with signed_in(centre.port, issuer, SECOND):
        pass


type Arrival = Callable[[ServedCentre, FakeIssuer, ScratchDatabase], None]


def present_at_the_accept(centre: ServedCentre, issuer: FakeIssuer, _database: ScratchDatabase) -> None:
    she_signs_in(centre, issuer)
    an_accept_by_the_agent(centre)


def arrived_later_before_any_read_of_hers(centre: ServedCentre, issuer: FakeIssuer, _database: ScratchDatabase) -> None:
    an_accept_by_the_agent(centre)
    she_signs_in(centre, issuer)


def arrived_later_after_her_first_read_on_a_list_that_knows_her_yes(
    centre: ServedCentre, issuer: FakeIssuer, _database: ScratchDatabase
) -> None:
    an_accept_by_the_agent(centre)
    assert she_reads_the_centre(centre, issuer) == HTTPStatus.OK


def arrived_later_and_not_known_yes_after_her_read(
    centre: ServedCentre, issuer: FakeIssuer, _database: ScratchDatabase
) -> None:
    an_accept_by_the_agent(centre)
    with signed_in(centre.port, issuer, SECOND) as client:
        answer = client.get(CENTRE_AGENTS_PATH)

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, NOT_KNOWN_YES)


def admitted_in_an_earlier_stay_before_her_read_in_this_one(
    centre: ServedCentre, issuer: FakeIssuer, database: ScratchDatabase
) -> None:
    an_accept_by_the_agent(centre)
    assert she_reads_the_centre(centre, issuer) == HTTPStatus.OK
    assert centre.send_away().status_code == HTTPStatus.OK
    a_person_leaves(database, SECOND)
    an_accept_by_the_agent(centre)
    she_signs_in(centre, issuer)


def back_in_a_new_session_of_the_same_stay(centre: ServedCentre, issuer: FakeIssuer, database: ScratchDatabase) -> None:
    an_accept_by_the_agent(centre)
    assert she_reads_the_centre(centre, issuer) == HTTPStatus.OK
    a_person_leaves(database, SECOND)
    assert the_window_lists_these_people(centre) == [OWNER, VIEWER]
    she_signs_in(centre, issuer)


EVERYONE = (VIEWER, OWNER, SECOND)
BOTH_PRESENT = [OWNER, VIEWER]
ALL_THREE_PRESENT = [OWNER, SECOND, VIEWER]


@pytest.mark.parametrize(
    ("arrival", "yes", "people"),
    [
        pytest.param(present_at_the_accept, EVERYONE, ALL_THREE_PRESENT, id="present-at-the-accept"),
        pytest.param(
            arrived_later_before_any_read_of_hers, EVERYONE, BOTH_PRESENT, id="arrived-later-before-any-read-of-hers"
        ),
        pytest.param(
            arrived_later_after_her_first_read_on_a_list_that_knows_her_yes,
            EVERYONE,
            ALL_THREE_PRESENT,
            id="arrived-later-after-her-first-read-on-a-list-that-knows-her-yes",
        ),
        pytest.param(
            arrived_later_and_not_known_yes_after_her_read,
            (VIEWER, OWNER),
            BOTH_PRESENT,
            id="arrived-later-and-not-known-yes-after-her-read",
        ),
        pytest.param(
            admitted_in_an_earlier_stay_before_her_read_in_this_one,
            EVERYONE,
            BOTH_PRESENT,
            id="admitted-in-an-earlier-stay-before-her-read-in-this-one",
        ),
        pytest.param(
            back_in_a_new_session_of_the_same_stay,
            EVERYONE,
            ALL_THREE_PRESENT,
            id="back-in-a-new-session-of-the-same-stay",
        ),
    ],
)
def test_the_windows_present_lists_a_person_once_she_is_admitted_to_the_stay(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    arrival: Arrival,
    yes: tuple[str, ...],
    people: list[str],
) -> None:
    def run(centre: ServedCentre) -> None:
        arrival(centre, issuer, migrated_database)

        assert the_window_lists_these_people(centre) == people
        assert migrated_database.rows(ADMITTED) == [(person,) for person in people]

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, run, sharing_list=lambda: a_list_of(*yes))


def two_agents_sit(database: ScratchDatabase) -> None:
    """The served agent and another one hold seats, both admitting the viewer and the owner."""
    seed_account(database, ANOTHER_AGENT, kind=AccountKind.AGENT)
    for agent in (AGENT_SUBJECT, ANOTHER_AGENT):
        seat_account(agent, owner=OWNER, admitted=(VIEWER, OWNER))


type Waking = Callable[[ServedCentre, FakeIssuer, str, WakeRecordingPlaceStore, ScratchDatabase], None]


def her_first_read_wakes_each_window(
    centre: ServedCentre, issuer: FakeIssuer, _mcp_url: str, store: WakeRecordingPlaceStore, database: ScratchDatabase
) -> None:
    two_agents_sit(database)

    assert she_reads_the_centre(centre, issuer) == HTTPStatus.OK
    assert sorted(store.windows_woken()) == sorted([AGENT_SUBJECT, ANOTHER_AGENT])


def her_second_read_wakes_none(
    centre: ServedCentre, issuer: FakeIssuer, _mcp_url: str, store: WakeRecordingPlaceStore, database: ScratchDatabase
) -> None:
    two_agents_sit(database)
    assert she_reads_the_centre(centre, issuer) == HTTPStatus.OK
    store.published.clear()

    assert she_reads_the_centre(centre, issuer) == HTTPStatus.OK
    assert store.windows_woken() == []


def a_refused_read_wakes_none(
    centre: ServedCentre, issuer: FakeIssuer, _mcp_url: str, store: WakeRecordingPlaceStore, database: ScratchDatabase
) -> None:
    two_agents_sit(database)

    assert she_reads_the_centre(centre, issuer) == HTTPStatus.CONFLICT
    assert store.windows_woken() == []


def another_agents_accept_wakes_the_seated_agents_window(
    centre: ServedCentre, issuer: FakeIssuer, mcp_url: str, store: WakeRecordingPlaceStore, database: ScratchDatabase
) -> None:
    seed_account(database, ANOTHER_AGENT, kind=AccountKind.AGENT)
    seat_account(AGENT_SUBJECT, owner=OWNER, admitted=(VIEWER, OWNER))
    put_in_the_book(an_open_call(epoch=0), ANOTHER_AGENT)

    tool_called_by(
        centre.port,
        mcp_url,
        another_agents_token(issuer, mcp_url),
        ACCEPT_INVITATION_TOOL,
        accept_arguments(epoch=0),
        None,
    )

    assert sorted(the_seats_hold()) == sorted([AGENT_SUBJECT, ANOTHER_AGENT])
    assert store.windows_woken() == [AGENT_SUBJECT]


def a_send_away_wakes_the_other_seated_agents_window(
    centre: ServedCentre, _issuer: FakeIssuer, _mcp_url: str, store: WakeRecordingPlaceStore, database: ScratchDatabase
) -> None:
    two_agents_sit(database)

    assert centre.send_away().status_code == HTTPStatus.OK
    assert store.windows_woken() == [ANOTHER_AGENT]


@pytest.mark.parametrize(
    ("waking", "yes"),
    [
        pytest.param(her_first_read_wakes_each_window, EVERYONE, id="her-first-read-wakes-each-window"),
        pytest.param(her_second_read_wakes_none, EVERYONE, id="her-second-read-wakes-none"),
        pytest.param(a_refused_read_wakes_none, (VIEWER, OWNER), id="a-refused-read-wakes-none"),
        pytest.param(
            another_agents_accept_wakes_the_seated_agents_window,
            (VIEWER, OWNER),
            id="another-agents-accept-wakes-the-seated-agents-window",
        ),
        pytest.param(
            a_send_away_wakes_the_other_seated_agents_window,
            (VIEWER, OWNER),
            id="a-send-away-wakes-the-other-seated-agents-window",
        ),
    ],
)
def test_an_admission_wakes_every_seated_agents_window_once(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    waking: Waking,
    yes: tuple[str, ...],
) -> None:
    store = WakeRecordingPlaceStore()

    def run(centre: ServedCentre) -> None:
        waking(centre, issuer, mcp_url, store, migrated_database)

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        run,
        place_store=the_place_store(store),
        sharing_list=lambda: a_list_of(*yes),
    )


def test_an_agents_standing_read_ends_its_invitation_whose_owner_a_seated_stay_does_not_admit_and_wakes_it_once(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def run(centre: ServedCentre) -> None:
        seed_account(migrated_database, ANOTHER_AGENT, kind=AccountKind.AGENT)
        seat_account(AGENT_SUBJECT, owner=OWNER, admitted=(VIEWER,))
        put_in_the_book(an_open_call(epoch=0), ANOTHER_AGENT)

        held = standing_read_by(centre.port, mcp_url, another_agents_token(issuer, mcp_url)).standings

        assert held == ()
        assert store.standings_woken() == [ANOTHER_AGENT]

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        run,
        place_store=the_place_store(store),
        sharing_list=lambda: a_list_of(*EVERYONE),
    )
