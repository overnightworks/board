"""While a realm agent sits at the centre, a present person's valid no or a list that is not valid ends its stay as a
send-away does, at every centre read and act: the seat goes, the epoch rises once and the agent's standing is woken
once. A person with no live session ends nothing, and an agent's read that has nothing to change takes no lock. The
centre runs over a migrated database, and the list is a holder the test flips."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2
import pytest
from agents.calling import BookEntry, ControlRefusal
from agents.member import ACCEPT_INVITATION_TOOL, DECLINE_INVITATION_TOOL, STANDING_URI, RelayedCallRefusal

from board.config.settings import read_database_settings
from board.store.centre import open_centre_book
from board.store.postgres import database_engine
from board.web.calling import CALLING_GROUP, CENTRE_AGENTS_PATH
from tests.support.calling import (
    OWNER,
    VIEWER,
    ServedCentre,
    WakeRecordingPlaceStore,
    a_list_of,
    accept_arguments,
    decline_arguments,
    put_in_the_book,
    serve_the_centre,
    the_book_holds,
    the_place_store,
    the_seats_hold,
)
from tests.support.loopback import ToLoopbackSync
from tests.support.mcp import AGENT_SUBJECT, resource_token, resources_listed_to, tool_called_by
from tests.support.people import seat_account
from tests.support.sign_in import LOGIN_GROUP, PUBLIC_ORIGIN, member_claims, sign_in
from tests.support.waiting import WAIT_SECONDS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agents.sharing import SharingList
    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

SECOND = "second-person"
ANOTHER_AGENT = "another-agent"
EPOCH = 3
CARDS = "SELECT item FROM cards"

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


@dataclass
class ListHolder:
    """The sharing list the app reads, which the test replaces while the app runs."""

    current: SharingList | None


def a_list_past_its_end(*yes: str) -> SharingList:
    return a_list_of(*yes).model_copy(update={"valid_until": datetime.now(UTC) - timedelta(seconds=1)})


def signed_in(centre: ServedCentre, issuer: FakeIssuer, subject: str) -> httpx2.Client:
    """A client of the centre's app with `subject` signed in as a member of the calling group."""
    client = httpx2.Client(base_url=PUBLIC_ORIGIN, transport=ToLoopbackSync(centre.port), follow_redirects=False)
    sign_in(client, issuer, subject, member_claims(groups=(LOGIN_GROUP, CALLING_GROUP)))
    return client


def another_agents_token(issuer: FakeIssuer, mcp_url: str) -> str:
    return resource_token(issuer, mcp_url, ANOTHER_AGENT, {"agent_owner": OWNER})


def seated_while(holder: ListHolder, sharing_list: SharingList | None) -> None:
    """The agent's seat and its book at `EPOCH`, then the list `sharing_list`."""
    put_in_the_book(BookEntry(epoch=EPOCH))
    seat_account(AGENT_SUBJECT, owner=OWNER)
    holder.current = sharing_list


def its_stay_has_ended(centre: ServedCentre, store: WakeRecordingPlaceStore, database: ScratchDatabase) -> None:
    """No seat, the epoch risen by one, one wake of the agent's standing, and no window for the agent."""
    assert the_seats_hold() == {}
    assert the_book_holds() == BookEntry(epoch=EPOCH + 1)
    assert store.standings_woken() == [AGENT_SUBJECT]
    assert centre.window() is None
    assert database.rows(CARDS) == []


type Act = Callable[[ServedCentre, FakeIssuer, str], None]


def her_own_read(centre: ServedCentre, issuer: FakeIssuer, _mcp_url: str) -> None:
    with signed_in(centre, issuer, SECOND) as client:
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
        pytest.param(the_agents_ask_is_refused_not_held_and_keeps_no_card, id="the-agents-ask-is-refused-not-held"),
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
        with signed_in(centre, issuer, SECOND):
            seated_while(holder, a_list_of(VIEWER, OWNER))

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


def test_a_signed_out_persons_no_ends_no_stay(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()
    holder = ListHolder(a_list_of(VIEWER, OWNER))

    def read(centre: ServedCentre) -> None:
        seated_while(holder, a_list_of(VIEWER, OWNER))

        answer = centre.agents()

        assert answer.status_code == HTTPStatus.OK
        assert list(the_seats_hold()) == [AGENT_SUBJECT]
        assert the_book_holds() == BookEntry(epoch=EPOCH)
        assert store.standings_woken() == []

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        read,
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
