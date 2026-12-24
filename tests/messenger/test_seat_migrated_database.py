"""The messenger's loop against the front of `board serve`: it takes the seat a call offers, goes on in the seat Board
kept and listens again after a lost stay; a scripted member session ends a stream as Board does after its bound or when
it stops."""

import asyncio
import time
from contextlib import asynccontextmanager, contextmanager
from http import HTTPStatus
from typing import TYPE_CHECKING, override

import anyio
import pytest
from agents.calling import BookEntry
from agents.mcp_client import GrantedToken, KeptToken, open_member_session
from agents.mcp_server import PlaceStoreError
from agents.mcp_server.memory_place_store import InMemoryPlaceStore
from agents.member import AcceptInvitationRefusal, MemberStanding, Standing, StandingState
from agents.member_outcomes import StatusFailure
from anyio.from_thread import start_blocking_portal
from logline.testing import captured
from pydantic import SecretStr

from board.config.settings import read_messenger_settings
from board.messenger.account import agent_token, seconds_since_boot
from board.messenger.outage import MessengerEndedError
from board.messenger.seat import keep_the_seat
from board.web.centre import CENTRE
from tests.support.calling import (
    OWNER,
    VIEWER,
    ServedCentre,
    a_list_of,
    an_open_call,
    everyone_agrees,
    put_in_the_book,
    serve_the_centre,
    the_book_holds,
    the_place_store,
    the_seats_hold,
)
from tests.support.loopback import ToLoopback
from tests.support.mcp import AGENT_SUBJECT
from tests.support.messenger import (
    MESSENGER_LOGGER,
    HeldWait,
    TokenEndpoint,
    arrived,
    messenger_environment,
    never_waits,
    token_endpoint,
    told,
)
from tests.support.sign_in import AGENT_GROUP, PUBLIC_ORIGIN, new_secret
from tests.support.waiting import WAIT_SECONDS

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Generator
    from concurrent.futures import Future
    from contextlib import AbstractAsyncContextManager
    from pathlib import Path

    from agents.mcp_client import MemberSession
    from agents.mcp_server.place_store import LeaseRenewal
    from agents.member import AcceptInvitationArguments, MemberFacts
    from agents.sharing import SharingList
    from agents.turn import Principal
    from webauth.testing import FakeIssuer

    from board.messenger.seat import Wait
    from tests.support.scratch_database import ScratchDatabase

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


@pytest.fixture
def endpoint(
    issuer: FakeIssuer, mcp_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[TokenEndpoint]:
    """The realm's token endpoint, and the environment the messenger reads, which names it."""
    with token_endpoint(issuer, mcp_url, new_secret()) as served:
        for name, value in messenger_environment(PUBLIC_ORIGIN, served, tmp_path).items():
            monkeypatch.setenv(name, value)
        yield served


@contextmanager
def keeping_its_seat(port: int, mcp_url: str, *, wait: Wait = never_waits) -> Generator[Future[None]]:
    """The messenger's loop on a thread of its own, against the app on loopback `port`, until the block ends."""

    def over_loopback(url: str, bearer: Callable[[], SecretStr]) -> AbstractAsyncContextManager[MemberSession]:
        return open_member_session(url, bearer, transport=ToLoopback(port))

    async def run() -> None:
        async with agent_token(read_messenger_settings(), clock=seconds_since_boot) as token:
            await keep_the_seat(mcp_url, token, wait=wait, open_session=over_loopback)

    with start_blocking_portal() as portal:
        messenger = portal.start_task_soon(run)
        try:
            yield messenger
        finally:
            messenger.cancel()


def test_a_call_while_it_listens_seats_it_and_after_a_send_away_it_listens_on_and_a_call_seats_it_again(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    endpoint: TokenEndpoint,
) -> None:
    def call_and_send_away(centre: ServedCentre) -> None:
        with captured("board-messenger") as lines, keeping_its_seat(centre.port, mcp_url):
            arrived(lines, "messenger.started")
            assert centre.press().is_success
            arrived(lines, "messenger.seated")
            seat = the_seats_hold()[AGENT_SUBJECT]
            assert centre.send_away().is_success
            arrived(lines, "messenger.stay_lost")
            assert centre.press().is_success
            arrived(lines, "messenger.seated", count=2)

        assert (seat.owner, seat.keep_days) == (OWNER, None)
        assert told(lines, MESSENGER_LOGGER) == [
            ("messenger.started", False),
            ("messenger.seated", None),
            ("messenger.stay_lost", None),
            ("messenger.seated", None),
        ]

    serve_the_centre(
        migrated_database, build_directory, issuer, mcp_url, call_and_send_away, **everyone_agrees(VIEWER, OWNER)
    )


def test_an_accept_board_refuses_is_logged_and_the_invitation_stands_for_the_next_read(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    endpoint: TokenEndpoint,
) -> None:
    sharing_lists: list[SharingList | None] = [None]

    def refuse_then_accept(centre: ServedCentre) -> None:
        put_in_the_book(an_open_call(epoch=0))
        with captured("board-messenger") as lines:
            with keeping_its_seat(centre.port, mcp_url) as messenger:
                arrived(lines, "messenger.accept_refused")
                assert not messenger.done()
            standing_invitation = the_book_holds().invitation
            refused = told(lines, MESSENGER_LOGGER)

            sharing_lists[0] = a_list_of(VIEWER, OWNER)
            with keeping_its_seat(centre.port, mcp_url):
                arrived(lines, "messenger.seated")

        assert standing_invitation is not None
        assert refused == [
            ("messenger.started", False),
            ("messenger.accept_refused", AcceptInvitationRefusal.NO_SHARING_LIST.value),
        ]
        assert the_book_holds() == BookEntry(epoch=0)

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        refuse_then_accept,
        sharing_list=lambda: sharing_lists[0],
    )


class FailingPlaceStore(InMemoryPlaceStore):
    """A place store that fails every renewal of a lease while `failing`, so the front answers 503."""

    failing = False

    @override
    async def renew(self, principal: Principal, facts: MemberFacts) -> LeaseRenewal:
        if self.failing:
            raise PlaceStoreError("failed")
        return await super().renew(principal, facts)


def test_it_waits_out_a_board_that_cannot_serve_and_goes_on_in_the_seat_board_kept(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    endpoint: TokenEndpoint,
) -> None:
    store = FailingPlaceStore()

    def restart_into_a_failing_store(centre: ServedCentre) -> None:
        with captured("board-messenger") as lines:
            with keeping_its_seat(centre.port, mcp_url):
                arrived(lines, "messenger.started")
                assert centre.press().is_success
                arrived(lines, "messenger.seated")

            store.failing = True
            before = len(told(lines, MESSENGER_LOGGER))
            wait = HeldWait()
            with keeping_its_seat(centre.port, mcp_url, wait=wait):
                arrived(lines, "messenger.waiting")
                store.failing = False
                assert wait.seconds() > 0
                arrived(lines, "messenger.resumed")

        assert told(lines, MESSENGER_LOGGER)[before:] == [
            ("messenger.waiting", "http_503"),
            ("messenger.started", True),
            ("messenger.resumed", None),
        ]

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        restart_into_a_failing_store,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_a_token_board_refuses_is_dropped_and_minted_anew_after_a_wait(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    endpoint: TokenEndpoint,
) -> None:
    endpoint.claims = {"aud": "https://elsewhere.test/mcp"}

    def refuse_then_admit(centre: ServedCentre) -> None:
        wait = HeldWait()
        with captured("board-messenger") as lines, keeping_its_seat(centre.port, mcp_url, wait=wait):
            arrived(lines, "messenger.waiting")
            endpoint.claims = {}
            wait.seconds()
            arrived(lines, "messenger.resumed")

        assert told(lines, MESSENGER_LOGGER) == [
            ("messenger.waiting", "http_401"),
            ("messenger.started", False),
            ("messenger.resumed", None),
        ]
        assert len(endpoint.granted) == 2

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, refuse_then_admit)


def test_a_board_that_refuses_the_account_ends_it(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    endpoint: TokenEndpoint,
) -> None:
    endpoint.claims = {"groups": [AGENT_GROUP]}

    def refused(centre: ServedCentre) -> None:
        with keeping_its_seat(centre.port, mcp_url) as messenger, pytest.raises(MessengerEndedError, match="http_403"):
            messenger.result(timeout=WAIT_SECONDS)

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, refused)


class ScriptedSession:
    """A member session whose standing holds `standing` and whose stream Board ends at once."""

    def __init__(self, standing: MemberStanding) -> None:
        self._standing = standing

    @asynccontextmanager
    async def listen(self) -> AsyncGenerator[AsyncGenerator[object]]:
        async def no_wakes() -> AsyncGenerator[object]:
            return
            yield

        yield no_wakes()

    async def read_standing(self) -> MemberStanding:
        return self._standing

    async def accept(self, arguments: AcceptInvitationArguments) -> None:
        raise AssertionError(arguments)


def keep_a_scripted_seat(*rounds: MemberStanding | Exception, wait: Wait = never_waits) -> None:
    """Runs the messenger's loop over scripted rounds, each of which opens a session on that standing or fails with
    that error. After the last, Board refuses the account, which ends the loop."""
    remaining = list(rounds)

    @asynccontextmanager
    async def open_session(url: str, bearer: Callable[[], SecretStr]) -> AsyncGenerator[ScriptedSession]:
        if not remaining:
            raise StatusFailure(HTTPStatus.FORBIDDEN)
        scripted = remaining.pop(0)
        if isinstance(scripted, Exception):
            raise scripted
        yield ScriptedSession(scripted)

    async def grant() -> GrantedToken:
        return GrantedToken(SecretStr("a-token"), lifetime_seconds=300)

    async def run() -> None:
        token = KeptToken(grant, clock=time.monotonic)
        await keep_the_seat(PUBLIC_ORIGIN, token, wait=wait, open_session=open_session)

    asyncio.run(run())


@pytest.mark.parametrize(
    ("states", "seated"),
    [
        pytest.param((), False, id="no-place"),
        pytest.param((StandingState.ACTIVE,), True, id="an-active-place"),
        pytest.param((StandingState.PAUSED,), True, id="a-paused-place"),
    ],
)
def test_a_stream_board_ends_is_followed_by_a_new_listen_without_a_wait(
    states: tuple[StandingState, ...], seated: bool
) -> None:
    standing = MemberStanding(standings=tuple(Standing(place=CENTRE, state=state) for state in states))

    with captured("board-messenger") as lines, pytest.raises(MessengerEndedError, match="http_403"):
        keep_a_scripted_seat(standing, standing)

    assert told(lines, MESSENGER_LOGGER) == [("messenger.started", seated)]


def test_a_late_answer_in_a_group_of_failures_is_waited_out() -> None:
    late = ExceptionGroup("the session failed", [anyio.BrokenResourceError()])
    waits: list[float] = []

    async def wait(seconds: float) -> None:
        waits.append(seconds)

    with captured("board-messenger") as lines, pytest.raises(MessengerEndedError, match="http_403"):
        keep_a_scripted_seat(late, MemberStanding(standings=()), wait=wait)

    assert len(waits) == 1
    assert told(lines, MESSENGER_LOGGER) == [
        ("messenger.waiting", "network"),
        ("messenger.started", False),
        ("messenger.resumed", None),
    ]
