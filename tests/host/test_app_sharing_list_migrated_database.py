"""`board serve` judges on the list platform serves, fetched by production's source from the address its setting names.
Before the first valid list no stay is judged, nobody is admitted and no seat is shown, `/mcp` answers 503, and only a
send-away takes effect; the first list then judges every stay that remains, and a list that turns invalid ends them."""

from dataclasses import dataclass
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2
import pytest
from agents.calling import BookEntry, ControlRefusal
from agents.member import ACCEPT_INVITATION_TOOL, STANDING_URI
from agents.sharing import SHARING_LIST_MARGIN
from agents.sharing_fetch import SharingReader
from webauth.ports import AccountKind

from board.host.sharing_list import ServedSharingList, served_sharing_list
from board.web.calling import CENTRE_AGENT_CALL_PATH, CENTRE_AGENT_SEND_AWAY_PATH, CENTRE_AGENTS_PATH
from board.web.centre import CENTRE, FirstList
from board.web.decisions import CARDS_PATH
from board.web.health import HEALTH_PATH, LIVE_PATH
from tests.support.calling import (
    AGENT_NAME,
    MEMBER_OF_THE_OWNERS_GROUP,
    OWNER,
    SAME_ORIGIN,
    VIEWER,
    ServedCentre,
    WakeRecordingPlaceStore,
    accept_arguments,
    an_open_call,
    put_in_the_book,
    row_key_of,
    serve_the_centre,
    signed_in,
    the_book_holds,
    the_place_store,
    the_seats_hold,
)
from tests.support.loopback import ToLoopbackSync, bound_loopback_socket, serving_on_loopback
from tests.support.mcp import (
    AGENT_SUBJECT,
    discover_status,
    lease_of,
    listen_status,
    listening_on,
    resource_token,
    window_read_by,
)
from tests.support.people import erase, people_token, seat_account, seed_account
from tests.support.serve import serve_and_run
from tests.support.served_sharing_list import serving_sharing_list
from tests.support.settings import SHARING_LIST_SETTING
from tests.support.sign_in import ISSUER_URL, LOGIN_GROUP, PUBLIC_ORIGIN
from tests.support.waiting import wait_for

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from datetime import datetime
    from pathlib import Path

    from agents.config import SharingSource
    from fastapi import FastAPI
    from webauth.testing import FakeIssuer

    from board.host.sharing_list import CentreSharingList
    from board.web.centre import ListNow
    from tests.support.scratch_database import ScratchDatabase
    from tests.support.served_sharing_list import PeopleSharing

ANOTHER_AGENT = "another-agent"
ANOTHER_OWNER = "another-owner"
EPOCH = 3
ADMITTED = "SELECT agent_account_id, person_account_id FROM centre_admissions ORDER BY 1, 2"
# Short enough that a test soon sees a changed list. It also cuts a fetch, so it is long enough for one over loopback on
# a loaded machine.
PAUSE = timedelta(seconds=1)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


@pytest.fixture
def sharing(monkeypatch: pytest.MonkeyPatch) -> Generator[PeopleSharing]:
    """The list's service, at the address the environment names."""
    with serving_sharing_list() as served:
        monkeypatch.setenv(SHARING_LIST_SETTING, served.url)
        yield served


class ReadingOften:
    """Production's source over a reader that fetches every `PAUSE` and reads the time `ahead` of the app's clock, a
    clock that raises once `clock_broken`. The test reads what it answers here, which judges nothing."""

    def __init__(self) -> None:
        self.ahead = timedelta(0)
        self.clock_broken = False
        self._source: CentreSharingList | None = None

    def __call__(self, source: SharingSource, issuer: str, now: Callable[[], datetime]) -> CentreSharingList:
        def clock() -> datetime:
            if self.clock_broken:
                raise RuntimeError("the reader's clock is broken")
            return now() + self.ahead

        reader = SharingReader(source, issuer=issuer, every=PAUSE, clock=clock)
        self._source = ServedSharingList(reader)
        return self._source

    def current(self) -> ListNow:
        assert self._source is not None
        return self._source.current()


def named_by(current: ListNow) -> frozenset[str]:
    """The accounts the list `current` says yes for, or none while there is no valid list."""
    return frozenset() if current is None or current is FirstList.AWAITED else current.agents


def test_a_call_at_board_seats_the_agent_on_the_list_the_setting_names(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    sharing: PeopleSharing,
) -> None:
    sharing.serve(VIEWER, OWNER)

    def run(centre: ServedCentre) -> None:
        assert centre.press().status_code == HTTPStatus.OK
        [held] = centre.standing().standings
        assert held.invitation is not None
        arguments = accept_arguments(invitation=held.invitation.id, epoch=held.invitation.epoch)

        assert not centre.answer(ACCEPT_INVITATION_TOOL, arguments).is_error

        assert list(the_seats_hold()) == [AGENT_SUBJECT]
        assert [agent["name"] for agent in centre.agents().json()["seated"]] == [AGENT_NAME]

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, run, list_source=served_sharing_list)


@dataclass(frozen=True)
class Board:
    """The app `board serve` composed, on a loopback port."""

    app: FastAPI
    port: int
    issuer: FakeIssuer
    mcp_url: str

    def probed(self, path: str) -> int:
        """The status a probe of the platform reads at `path`."""
        return httpx2.get(f"http://127.0.0.1:{self.port}{path}").status_code

    def token(self) -> str:
        """The seated agent's token."""
        return resource_token(
            self.issuer, self.mcp_url, AGENT_SUBJECT, {"agent_owner": OWNER, "agent_name": AGENT_NAME}
        )


def served(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    body: Callable[[Board], None],
    **outside: object,
) -> None:
    """`board serve` over the environment, its app on a loopback port while `body` runs; no agent listens yet."""

    def run_the_app(app: FastAPI) -> None:
        with bound_loopback_socket() as listener, serving_on_loopback(app, listener):
            body(Board(app, listener.getsockname()[1], issuer, mcp_url))

    serve_and_run(build_directory, issuer, run_the_app, **outside)


def seated(agent: str, *, owner: str = OWNER, admitted: tuple[str, ...] = (VIEWER, OWNER)) -> None:
    """The agent's book at `EPOCH` and its seat for `owner`, to whose stay the `admitted` people are admitted."""
    put_in_the_book(BookEntry(epoch=EPOCH), agent)
    seat_account(agent, owner=owner, name=AGENT_NAME, admitted=admitted)


def accounts(database: ScratchDatabase) -> None:
    """The owner with a live session, the viewer, the seated agent and another one."""
    seed_account(database, OWNER, sessions=1)
    seed_account(database, VIEWER)
    seed_account(database, AGENT_SUBJECT, kind=AccountKind.AGENT)
    seed_account(database, ANOTHER_AGENT, kind=AccountKind.AGENT)


def press(client: httpx2.Client, board: Board, path: str, agent: str) -> httpx2.Response:
    return client.post(path.format(key=row_key_of(board.app, agent)), headers=SAME_ORIGIN)


def answered(answer: httpx2.Response) -> tuple[int, object]:
    return answer.status_code, answer.json()


TRY_AGAIN = (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.TRY_AGAIN})


def test_a_seat_stands_over_a_restart_of_board(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    sharing: PeopleSharing,
) -> None:
    accounts(migrated_database)
    seated(AGENT_SUBJECT, admitted=(OWNER,))
    sharing.serve(VIEWER, OWNER)

    def run(board: Board) -> None:
        with signed_in(board.port, issuer, VIEWER) as viewer:
            answer = viewer.get(CENTRE_AGENTS_PATH)

        assert [agent["name"] for agent in answer.json()["seated"]] == [AGENT_NAME]
        assert list(the_seats_hold()) == [AGENT_SUBJECT]
        assert the_book_holds() == BookEntry(epoch=EPOCH)

    served(build_directory, issuer, mcp_url, run, list_source=served_sharing_list)


def a_seat_and_an_open_call(database: ScratchDatabase) -> None:
    """One agent sits and another holds the viewer's open invitation."""
    accounts(database)
    seated(AGENT_SUBJECT)
    put_in_the_book(an_open_call(epoch=0), ANOTHER_AGENT)


def test_before_the_first_list_no_stay_is_judged_and_mcp_reads_and_calls_are_refused(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    sharing: PeopleSharing,
) -> None:
    store = WakeRecordingPlaceStore()
    a_seat_and_an_open_call(migrated_database)
    invited = the_book_holds(ANOTHER_AGENT)

    def run(board: Board) -> None:
        with signed_in(board.port, issuer, VIEWER) as viewer:
            assert answered(viewer.get(CENTRE_AGENTS_PATH)) == TRY_AGAIN
            assert answered(press(viewer, board, CENTRE_AGENT_CALL_PATH, AGENT_SUBJECT)) == TRY_AGAIN
            assert viewer.get(CARDS_PATH).status_code == HTTPStatus.OK

        assert discover_status(board.port, board.token()) == HTTPStatus.SERVICE_UNAVAILABLE
        assert listen_status(board.port, board.token(), STANDING_URI) == HTTPStatus.SERVICE_UNAVAILABLE
        assert lease_of(store, AGENT_SUBJECT) is None
        assert board.probed(HEALTH_PATH) == HTTPStatus.OK
        assert board.probed(LIVE_PATH) == HTTPStatus.OK
        assert list(the_seats_hold()) == [AGENT_SUBJECT]
        assert (the_book_holds(), the_book_holds(ANOTHER_AGENT)) == (BookEntry(epoch=EPOCH), invited)
        assert store.published == []

    served(
        build_directory,
        issuer,
        mcp_url,
        run,
        list_source=served_sharing_list,
        place_store=the_place_store(store),
    )


@pytest.mark.usefixtures("migrated_database")
def test_a_list_reader_that_stopped_fails_the_live_path_and_leaves_the_health_path(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, sharing: PeopleSharing
) -> None:
    often = ReadingOften()
    sharing.serve(VIEWER, OWNER)

    def run(board: Board) -> None:
        assert board.probed(LIVE_PATH) == HTTPStatus.OK

        often.clock_broken = True

        wait_for(lambda: board.probed(LIVE_PATH) == HTTPStatus.SERVICE_UNAVAILABLE)
        assert board.probed(HEALTH_PATH) == HTTPStatus.OK

    served(build_directory, issuer, mcp_url, run, list_source=often)


@dataclass(frozen=True)
class Sending:
    """Who sends which agent away before the first list: the person, the groups she is in and whether the control shows
    once it worked."""

    person: str
    groups: tuple[str, ...]
    shown: bool


@pytest.mark.parametrize(
    "sending",
    [
        pytest.param(
            Sending(VIEWER, MEMBER_OF_THE_OWNERS_GROUP, shown=True), id="by-a-member-admitted-to-this-stay-alone"
        ),
        pytest.param(Sending(OWNER, (LOGIN_GROUP,), shown=False), id="by-the-owner-in-no-callers-group"),
    ],
)
def test_a_send_away_before_the_first_list_ends_this_stay_alone_and_shows_no_seat(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    sharing: PeopleSharing,
    sending: Sending,
) -> None:
    store = WakeRecordingPlaceStore()
    often = ReadingOften()
    accounts(migrated_database)
    seated(AGENT_SUBJECT)
    seated(ANOTHER_AGENT, admitted=(OWNER,))

    def run(board: Board) -> None:
        with signed_in(board.port, issuer, sending.person, sending.groups) as person:
            answer = press(person, board, CENTRE_AGENT_SEND_AWAY_PATH, AGENT_SUBJECT)

            assert answered(answer) == (
                HTTPStatus.OK,
                {"shown": sending.shown, "full": False, "rows": [], "seated": []},
            )
            assert list(the_seats_hold()) == [ANOTHER_AGENT]
            assert (the_book_holds(), the_book_holds(ANOTHER_AGENT)) == (
                BookEntry(epoch=EPOCH + 1),
                BookEntry(epoch=EPOCH),
            )
            assert store.standings_woken() == [AGENT_SUBJECT]
            assert store.windows_woken() == [ANOTHER_AGENT]
            assert migrated_database.rows(ADMITTED) == [(ANOTHER_AGENT, OWNER)]

            again = press(person, board, CENTRE_AGENT_SEND_AWAY_PATH, AGENT_SUBJECT)

            assert answered(again) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.AGENT_UNAVAILABLE})
            assert the_book_holds() == BookEntry(epoch=EPOCH + 1)

            sharing.serve(VIEWER, OWNER)
            wait_for(lambda: often.current() is not FirstList.AWAITED)
            read = person.get(CENTRE_AGENTS_PATH).json()

            assert [agent["key"] for agent in read["seated"]] == [row_key_of(board.app, ANOTHER_AGENT)]

    served(build_directory, issuer, mcp_url, run, list_source=often, place_store=the_place_store(store))


@pytest.mark.parametrize(
    ("person", "groups", "agent"),
    [
        pytest.param(VIEWER, MEMBER_OF_THE_OWNERS_GROUP, ANOTHER_AGENT, id="by-a-member-not-admitted-to-this-stay"),
        pytest.param(VIEWER, (LOGIN_GROUP,), AGENT_SUBJECT, id="by-neither-the-owner-nor-a-member"),
    ],
)
def test_a_send_away_before_the_first_list_is_refused_to_whom_agents_refuses_it(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    sharing: PeopleSharing,
    person: str,
    groups: tuple[str, ...],
    agent: str,
) -> None:
    accounts(migrated_database)
    seated(AGENT_SUBJECT)
    seated(ANOTHER_AGENT, admitted=(OWNER,))

    def run(board: Board) -> None:
        with signed_in(board.port, issuer, person, groups) as client:
            answer = press(client, board, CENTRE_AGENT_SEND_AWAY_PATH, agent)

        assert answered(answer) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.NOT_ALLOWED})
        assert sorted(the_seats_hold()) == sorted([AGENT_SUBJECT, ANOTHER_AGENT])
        assert migrated_database.rows(ADMITTED) == sorted(
            [(AGENT_SUBJECT, OWNER), (AGENT_SUBJECT, VIEWER), (ANOTHER_AGENT, OWNER)]
        )

    served(build_directory, issuer, mcp_url, run, list_source=served_sharing_list)


def the_agent_is_served(board: Board) -> None:
    """The agent's listen opens and its window is served."""
    with listening_on(board.port, board.token(), STANDING_URI):
        assert window_read_by(board.port, board.mcp_url, board.token(), CENTRE) is not None


@pytest.mark.parametrize(
    ("yes", "seats", "epoch"),
    [
        pytest.param((VIEWER, OWNER), [AGENT_SUBJECT], EPOCH, id="a-yes-keeps-the-stay"),
        pytest.param((OWNER,), [], EPOCH + 1, id="a-present-persons-no-ends-it-once"),
    ],
)
def test_the_first_list_judges_the_stays_that_remain(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    sharing: PeopleSharing,
    yes: tuple[str, ...],
    seats: list[str],
    epoch: int,
) -> None:
    often = ReadingOften()
    a_seat_and_an_open_call(migrated_database)

    def run(board: Board) -> None:
        with signed_in(board.port, issuer, VIEWER) as viewer:
            assert answered(viewer.get(CENTRE_AGENTS_PATH)) == TRY_AGAIN
            sharing.serve(*yes)
            wait_for(lambda: often.current() is not FirstList.AWAITED)

            assert viewer.get(CENTRE_AGENTS_PATH).status_code == HTTPStatus.OK
            assert viewer.get(CENTRE_AGENTS_PATH).status_code == HTTPStatus.OK

        assert list(the_seats_hold()) == seats
        assert the_book_holds() == BookEntry(epoch=epoch)
        if seats:
            the_agent_is_served(board)

    served(build_directory, issuer, mcp_url, run, list_source=often)


@pytest.mark.usefixtures("people_client")
def test_an_erase_before_the_first_list_ends_the_erased_owners_stay_and_judges_no_other(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    sharing: PeopleSharing,
) -> None:
    accounts(migrated_database)
    seed_account(migrated_database, ANOTHER_OWNER, sessions=1)
    seated(AGENT_SUBJECT)
    seated(ANOTHER_AGENT, owner=ANOTHER_OWNER, admitted=(ANOTHER_OWNER,))

    def run(board: Board) -> None:
        with httpx2.Client(base_url=PUBLIC_ORIGIN, transport=ToLoopbackSync(board.port)) as people:
            answer = erase(people, OWNER, people_token(issuer))

        assert answer.status_code == HTTPStatus.OK
        assert list(the_seats_hold()) == [ANOTHER_AGENT]
        assert (the_book_holds(), the_book_holds(ANOTHER_AGENT)) == (BookEntry(epoch=EPOCH + 1), BookEntry(epoch=EPOCH))

    served(build_directory, issuer, mcp_url, run, list_source=served_sharing_list)


def a_present_persons_no(sharing: PeopleSharing, often: ReadingOften) -> None:
    sharing.serve(OWNER)
    wait_for(lambda: named_by(often.current()) == frozenset({OWNER}))


def the_margin_passes(sharing: PeopleSharing, often: ReadingOften) -> None:
    """Board's time and the service's move past the end of the held list, and the reader takes an answer given since:
    a list it accepts would be valid again."""
    often.ahead = sharing.ahead = SHARING_LIST_MARGIN
    answered_before = sharing.answers
    # The reader asks again only after it has taken the answer before.
    wait_for(lambda: sharing.answers >= answered_before + 2)


def an_answer_of_503_past_the_end(sharing: PeopleSharing, often: ReadingOften) -> None:
    sharing.status = HTTPStatus.SERVICE_UNAVAILABLE
    the_margin_passes(sharing, often)


def another_issuer_past_the_end(sharing: PeopleSharing, often: ReadingOften) -> None:
    sharing.issuer = f"{ISSUER_URL}-other"
    the_margin_passes(sharing, often)


@pytest.mark.parametrize(
    ("turns", "refusal"),
    [
        pytest.param(a_present_persons_no, ControlRefusal.NOT_EVERYONE_AGREED, id="a-present-persons-no"),
        pytest.param(an_answer_of_503_past_the_end, ControlRefusal.TRY_AGAIN, id="503-past-the-end"),
        pytest.param(another_issuer_past_the_end, ControlRefusal.TRY_AGAIN, id="another-issuer-past-the-end"),
    ],
)
def test_a_present_persons_no_or_a_list_that_turns_invalid_ends_the_stay_at_the_next_centre_read(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    sharing: PeopleSharing,
    turns: Callable[[PeopleSharing, ReadingOften], None],
    refusal: ControlRefusal,
) -> None:
    often = ReadingOften()
    sharing.serve(VIEWER, OWNER)

    def run(centre: ServedCentre) -> None:
        seated(AGENT_SUBJECT)
        assert [agent["name"] for agent in centre.agents().json()["seated"]] == [AGENT_NAME]

        turns(sharing, often)

        assert centre.agents().json()["seated"] == []
        assert the_seats_hold() == {}
        assert the_book_holds() == BookEntry(epoch=EPOCH + 1)
        assert answered(centre.press()) == (HTTPStatus.CONFLICT, {"refusal": refusal})

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, run, list_source=often)
