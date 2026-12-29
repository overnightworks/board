"""The centre's agents route over the composed app, on a book that holds no call: a signed-in person who may call an
agent, its owner or a member of that owner's callers group, sees it as available while it listens on its standing and
the owner is present; an agent whose owner is away, that does not listen or that the person may not call lists no row.
An agent that sits lists a here row to whoever may send it away, whether or not it listens. A press that the control
refuses answers the control's reason and writes nothing; a send-away the person may make removes the seat and wakes the
agent's standing. The agent listens through a real `/mcp` call on the loopback server, which also makes its lease."""

from contextlib import contextmanager
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.calling import BookEntry, ControlRefusal, ControlRowState, callers_group
from agents.member import STANDING_URI, Standing, StandingState
from fastapi import FastAPI
from mcp_types import INTERNAL_ERROR
from starlette.requests import Request
from webauth.ports import StoreUnavailableError
from webauth.postgres import SessionStoreError

from board.web.calling import (
    CENTRE_AGENT_CALL_PATH,
    CENTRE_AGENT_SEND_AWAY_PATH,
    CENTRE_AGENTS_PATH,
    calling_readers,
)
from board.web.centre import CENTRE
from tests.support.calling import (
    AGENT_NAME,
    DEFAULT_SCENE,
    MEMBER_OF_THE_OWNERS_GROUP,
    OWNER,
    SAME_ORIGIN,
    VIEWER,
    Agent,
    Scene,
    WakeRecordingPlaceStore,
    a_list_of,
    a_seat_of,
    row_key_of,
)
from tests.support.loopback import bound_loopback_socket, serving_on_loopback
from tests.support.mcp import (
    AGENT_SUBJECT,
    listening_on,
    resource_list_answer,
    resource_token,
    resources_listed_to,
    standing_read_by,
)
from tests.support.sign_in import (
    LOGIN_GROUP,
    InMemoryBook,
    UnreadablePlaceStore,
    a_book_that_fails_to_lock,
    a_book_that_holds_no_call,
    a_book_that_seats,
    composed_app,
    member_claims,
    opening,
    sign_in,
    these_accounts_are_live,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager
    from datetime import datetime
    from pathlib import Path

    from agents.mcp_server import AgentPlaceStore
    from fastapi.testclient import TestClient
    from httpx2 import Response
    from webauth.config import SessionLifetime
    from webauth.testing import FakeIssuer

    from board.store.centre import Seat
    from board.web.centre import CentreBook

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("sign_in_settings")]

EVERYONE_AGREES = a_list_of(VIEWER, OWNER)
NEW_OWNER = "new-owner-account"


@contextmanager
def centre_of(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    scene: Scene = DEFAULT_SCENE,
    *,
    place_store: AgentPlaceStore | None = None,
    live_accounts: Callable[[datetime, SessionLifetime], frozenset[str]] | None = None,
    open_centre_book: Callable[[], AbstractContextManager[CentreBook]] | None = None,
) -> Generator[TestClient]:
    """The viewer's client, signed in at the app, while the agent is as `scene` says and the app serves on a loopback
    port. `place_store` and `open_centre_book` replace what the scene arranges, and `live_accounts` replaces who holds
    a live session once the agent has arranged itself, for the agent's own reads end a stay by that answer too."""
    accounts = these_accounts_are_live(*scene.present)

    def live_now(at: datetime, lifetime: SessionLifetime) -> frozenset[str]:
        return accounts(at, lifetime)

    served = composed_app(
        build_directory,
        issuer,
        place_store=place_store,
        live_accounts=live_now,
        sharing_list=lambda: scene.sharing_list,
        open_centre_book=open_centre_book
        or a_book_that_seats({} if scene.seat is None else {AGENT_SUBJECT: scene.seat}),
    )
    viewer = served.client()
    sign_in(viewer, issuer, VIEWER, member_claims(groups=scene.groups))
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT, {"agent_owner": scene.owner, "agent_name": AGENT_NAME})
    with bound_loopback_socket() as listener, serving_on_loopback(served.app, listener):
        port = listener.getsockname()[1]
        if scene.agent is Agent.LISTENS:
            with listening_on(port, token, STANDING_URI):
                accounts = live_accounts or accounts
                yield viewer
        else:
            resources_listed_to(port, token)
            accounts = live_accounts or accounts
            yield viewer


def press(viewer: TestClient, key: str, path: str = CENTRE_AGENT_CALL_PATH) -> Response:
    """The viewer's press of the control's `path` on the agent whose row key is `key`, as the page makes it."""
    return viewer.post(path.format(key=key), headers=SAME_ORIGIN)


def read_or_press(viewer: TestClient, path: str | None) -> Response:
    """The viewer's read of the control when `path` is None, else her press of `path` on the agent's row."""
    if path is None:
        return viewer.get(CENTRE_AGENTS_PATH)
    return press(viewer, row_key_of(viewer.app, AGENT_SUBJECT), path)


EACH_PRESS = [
    pytest.param(CENTRE_AGENT_CALL_PATH, id="a-call"),
    pytest.param(CENTRE_AGENT_SEND_AWAY_PATH, id="a-send-away"),
]


@pytest.mark.parametrize(
    ("scene", "names", "shown"),
    [
        pytest.param(Scene(), [AGENT_NAME], True, id="available-under-no-list"),
        pytest.param(Scene(sharing_list=EVERYONE_AGREES), [AGENT_NAME], True, id="available-under-all-yes"),
        pytest.param(Scene(sharing_list=a_list_of(VIEWER)), [AGENT_NAME], True, id="available-under-a-no"),
        pytest.param(Scene(present=(VIEWER,)), [], True, id="no-row-while-the-owner-is-away-under-no-list"),
        pytest.param(
            Scene(present=(VIEWER,), sharing_list=a_list_of(VIEWER)),
            [],
            True,
            id="no-row-while-the-owner-is-away-under-a-no",
        ),
        pytest.param(
            Scene(present=(VIEWER,), sharing_list=EVERYONE_AGREES),
            [],
            True,
            id="no-row-while-the-owner-is-away-under-all-yes",
        ),
        pytest.param(Scene(agent=Agent.HOLDS_A_LEASE_ONLY), [], True, id="no-row-for-an-agent-that-does-not-listen"),
        pytest.param(Scene(groups=(LOGIN_GROUP,)), [], False, id="no-row-for-a-viewer-in-no-owners-group"),
        pytest.param(
            Scene(groups=(LOGIN_GROUP, callers_group(NEW_OWNER))),
            [],
            True,
            id="shown-with-no-row-to-a-member-of-another-owners-group",
        ),
        pytest.param(
            Scene(present=(VIEWER,), groups=(LOGIN_GROUP,), owner=VIEWER),
            [AGENT_NAME],
            True,
            id="available-to-the-owner-in-no-owners-group",
        ),
    ],
)
def test_the_centre_lists_an_agent_by_what_holds_now(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, scene: Scene, names: list[str], shown: bool
) -> None:
    with centre_of(build_directory, issuer, mcp_url, scene) as viewer:
        answer = viewer.get(CENTRE_AGENTS_PATH)

    assert answer.status_code == HTTPStatus.OK
    body = answer.json()
    assert [row["name"] for row in body["rows"]] == names
    assert {row["state"] for row in body["rows"]} <= {ControlRowState.AVAILABLE}
    assert (body["shown"], body["full"]) == (shown, False)


@pytest.mark.parametrize(
    ("groups", "owner", "keep_days"),
    [
        pytest.param((LOGIN_GROUP,), OWNER, 30, id="to-a-person-without-a-right-over-the-agent"),
        pytest.param(MEMBER_OF_THE_OWNERS_GROUP, OWNER, 30, id="to-a-member-of-the-owners-group"),
        pytest.param((LOGIN_GROUP,), VIEWER, 30, id="to-the-owner-in-no-owners-group"),
        pytest.param(MEMBER_OF_THE_OWNERS_GROUP, OWNER, None, id="without-a-keep-period"),
    ],
)
def test_the_centre_answers_who_sits_with_the_keep_period_and_without_the_owner(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, groups: tuple[str, ...], owner: str, keep_days: int | None
) -> None:
    seat = a_seat_of(owner=owner, keep_days=keep_days)
    scene = Scene(groups=groups, owner=owner, seat=seat, sharing_list=EVERYONE_AGREES)
    with centre_of(build_directory, issuer, mcp_url, scene) as viewer:
        answer = viewer.get(CENTRE_AGENTS_PATH)
        key = row_key_of(viewer.app, AGENT_SUBJECT)

    assert answer.status_code == HTTPStatus.OK
    assert answer.json()["seated"] == [{"key": key, "name": AGENT_NAME, "keep_days": keep_days}]


@pytest.mark.parametrize(
    ("scene", "rows", "shown"),
    [
        pytest.param(
            Scene(seat=a_seat_of(), sharing_list=EVERYONE_AGREES), [AGENT_NAME], True, id="to-a-member-who-is-present"
        ),
        pytest.param(
            Scene(groups=(LOGIN_GROUP,), owner=VIEWER, seat=a_seat_of(owner=VIEWER), sharing_list=EVERYONE_AGREES),
            [AGENT_NAME],
            True,
            id="to-the-agents-owner-in-no-owners-group",
        ),
        pytest.param(
            Scene(agent=Agent.HOLDS_A_LEASE_ONLY, seat=a_seat_of(name="Stored"), sharing_list=EVERYONE_AGREES),
            ["Stored"],
            True,
            id="by-the-stored-name-while-the-runner-does-not-listen",
        ),
        pytest.param(
            Scene(groups=(LOGIN_GROUP,), seat=a_seat_of(), sharing_list=EVERYONE_AGREES),
            [],
            False,
            id="not-to-a-person-who-is-neither-owner-nor-in-the-owners-group",
        ),
        pytest.param(
            Scene(present=(OWNER,), seat=a_seat_of(), sharing_list=EVERYONE_AGREES),
            [],
            False,
            id="not-to-a-person-who-is-not-present",
        ),
    ],
)
def test_the_centre_lists_a_seated_agent_as_here_to_whoever_may_send_it_away(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, scene: Scene, rows: list[str], *, shown: bool
) -> None:
    with centre_of(build_directory, issuer, mcp_url, scene) as viewer:
        answer = viewer.get(CENTRE_AGENTS_PATH)

    assert answer.status_code == HTTPStatus.OK
    body = answer.json()
    assert [(row["state"], row["name"]) for row in body["rows"]] == [(ControlRowState.HERE, name) for name in rows]
    assert (body["shown"], body["full"]) == (shown, False)


@pytest.mark.parametrize(
    ("path", "seat"),
    [
        pytest.param(None, None, id="a-read"),
        pytest.param(CENTRE_AGENT_CALL_PATH, None, id="a-call"),
        pytest.param(CENTRE_AGENT_SEND_AWAY_PATH, a_seat_of(), id="a-send-away"),
    ],
)
def test_a_group_read_the_issuer_cannot_serve_answers_try_again(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, path: str | None, seat: Seat | None
) -> None:
    # Each press would write to the book if the person's groups were read.
    scene = Scene(seat=seat, sharing_list=EVERYONE_AGREES)
    with centre_of(build_directory, issuer, mcp_url, scene) as viewer:
        issuer.token_endpoint_down = True

        answer = read_or_press(viewer, path)

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.TRY_AGAIN})


def an_unreachable_session_store(_at: datetime, _lifetime: SessionLifetime) -> frozenset[str]:
    raise StoreUnavailableError("unreachable")


def a_failing_session_store(_at: datetime, _lifetime: SessionLifetime) -> frozenset[str]:
    raise SessionStoreError("failed")


@pytest.mark.parametrize(
    "live_accounts",
    [
        pytest.param(an_unreachable_session_store, id="the-session-store-is-unreachable"),
        pytest.param(a_failing_session_store, id="the-session-store-fails"),
    ],
)
def test_a_session_store_that_fails_answers_the_agents_resource_list_with_the_fronts_resource_error(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    live_accounts: Callable[[datetime, SessionLifetime], frozenset[str]],
) -> None:
    served = composed_app(build_directory, issuer, live_accounts=live_accounts, sharing_list=lambda: EVERYONE_AGREES)
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
    with bound_loopback_socket() as listener, serving_on_loopback(served.app, listener):
        answer = resource_list_answer(listener.getsockname()[1], token)

    assert "result" not in answer
    assert answer["error"]["code"] == INTERNAL_ERROR


@pytest.mark.parametrize("path", [pytest.param(None, id="a-read"), *EACH_PRESS])
@pytest.mark.parametrize(
    ("scene", "place_store", "live_accounts", "open_centre_book"),
    [
        pytest.param(
            Scene(agent=Agent.HOLDS_A_LEASE_ONLY),
            UnreadablePlaceStore(),
            None,
            a_book_that_holds_no_call,
            id="the-place-store-fails",
        ),
        pytest.param(
            Scene(agent=Agent.HOLDS_A_LEASE_ONLY),
            None,
            an_unreachable_session_store,
            a_book_that_holds_no_call,
            id="the-session-store-is-unreachable",
        ),
        pytest.param(
            Scene(agent=Agent.HOLDS_A_LEASE_ONLY),
            None,
            a_failing_session_store,
            a_book_that_holds_no_call,
            id="the-session-store-fails",
        ),
        pytest.param(Scene(), None, None, a_book_that_fails_to_lock, id="the-book-fails"),
    ],
)
def test_a_store_that_fails_answers_try_again(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    scene: Scene,
    place_store: AgentPlaceStore | None,
    live_accounts: Callable[[datetime, SessionLifetime], frozenset[str]] | None,
    open_centre_book: Callable[[], AbstractContextManager[CentreBook]],
    path: str | None,
) -> None:
    with centre_of(
        build_directory,
        issuer,
        mcp_url,
        scene,
        place_store=place_store,
        live_accounts=live_accounts,
        open_centre_book=open_centre_book,
    ) as viewer:
        answer = read_or_press(viewer, path)

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.TRY_AGAIN})


@pytest.mark.parametrize(
    ("scene", "refusal"),
    [
        pytest.param(Scene(), ControlRefusal.TRY_AGAIN, id="try-again-under-no-list"),
        pytest.param(
            Scene(sharing_list=a_list_of(VIEWER)),
            ControlRefusal.NOT_EVERYONE_AGREED,
            id="not-everyone-agreed-under-a-no",
        ),
        pytest.param(Scene(groups=(LOGIN_GROUP,)), ControlRefusal.NOT_ALLOWED, id="not-allowed-in-no-owners-group"),
        pytest.param(Scene(present=(OWNER,)), ControlRefusal.NOT_ALLOWED, id="not-allowed-while-not-present"),
        pytest.param(
            Scene(present=(VIEWER,), sharing_list=a_list_of(VIEWER)),
            ControlRefusal.OWNER_ABSENT,
            id="owner-absent-while-the-owner-is-away",
        ),
        pytest.param(
            Scene(seat=a_seat_of(), sharing_list=EVERYONE_AGREES),
            ControlRefusal.AGENT_UNAVAILABLE,
            id="agent-unavailable-for-a-seated-agent",
        ),
        pytest.param(
            Scene(present=(OWNER,), seat=a_seat_of(), sharing_list=EVERYONE_AGREES),
            ControlRefusal.NOT_ALLOWED,
            id="not-allowed-while-not-present-for-a-seated-agent",
        ),
        pytest.param(
            Scene(groups=(LOGIN_GROUP,), seat=a_seat_of(), sharing_list=EVERYONE_AGREES),
            ControlRefusal.NOT_ALLOWED,
            id="not-allowed-in-no-owners-group-for-a-seated-agent",
        ),
    ],
)
def test_a_press_the_control_refuses_answers_its_reason_and_writes_nothing(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, scene: Scene, refusal: ControlRefusal
) -> None:
    with centre_of(build_directory, issuer, mcp_url, scene) as viewer:
        answer = press(viewer, row_key_of(viewer.app, AGENT_SUBJECT))

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": refusal})


@pytest.mark.parametrize("path", [pytest.param(None, id="a-read"), *EACH_PRESS])
def test_a_person_not_admitted_while_an_agent_sits_is_refused_by_every_centre_route_with_not_known_yes(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, path: str | None
) -> None:
    seat = a_seat_of(admitted=(OWNER,), keep_days=30)
    book = InMemoryBook(entries={AGENT_SUBJECT: BookEntry(epoch=4)}, seats={AGENT_SUBJECT: seat})
    with centre_of(
        build_directory, issuer, mcp_url, Scene(sharing_list=a_list_of(OWNER)), open_centre_book=opening(book)
    ) as viewer:
        answer = read_or_press(viewer, path)

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": "not-known-yes"})
    assert (book.seats(), book.saved) == ({AGENT_SUBJECT: seat}, [])


@pytest.mark.parametrize(
    ("agent", "refusal"),
    [
        pytest.param(
            Agent.LISTENS,
            ControlRefusal.TRY_AGAIN,
            id="under-no-list-the-agents-listen-ends-the-stay-and-the-call-answers-try-again",
        ),
        pytest.param(
            Agent.HOLDS_A_LEASE_ONLY,
            ControlRefusal.AGENT_UNAVAILABLE,
            id="under-no-list-the-agents-resource-list-ends-the-stay-and-a-stopped-runner-is-unavailable",
        ),
    ],
)
def test_a_stay_that_the_agents_own_read_ended_under_no_list_is_gone_before_the_persons_press(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, agent: Agent, refusal: ControlRefusal
) -> None:
    book = InMemoryBook(entries={AGENT_SUBJECT: BookEntry(epoch=4)}, seats={AGENT_SUBJECT: a_seat_of()})
    with centre_of(build_directory, issuer, mcp_url, Scene(agent=agent), open_centre_book=opening(book)) as viewer:
        before_the_press = (book.seats(), list(book.saved))

        answer = press(viewer, row_key_of(viewer.app, AGENT_SUBJECT))

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": refusal})
    assert before_the_press == (book.seats(), book.saved) == ({}, [(AGENT_SUBJECT, BookEntry(epoch=5))])


@pytest.mark.parametrize(
    ("scene", "key", "refusal"),
    [
        pytest.param(
            Scene(groups=(LOGIN_GROUP,), seat=a_seat_of(), sharing_list=EVERYONE_AGREES),
            None,
            ControlRefusal.NOT_ALLOWED,
            id="not-allowed-to-a-person-who-is-neither-owner-nor-in-the-owners-group",
        ),
        pytest.param(
            Scene(present=(OWNER,), seat=a_seat_of(), sharing_list=EVERYONE_AGREES),
            None,
            ControlRefusal.NOT_ALLOWED,
            id="not-allowed-while-not-present",
        ),
        pytest.param(
            Scene(
                present=(OWNER,),
                groups=(LOGIN_GROUP,),
                owner=VIEWER,
                seat=a_seat_of(owner=VIEWER),
                sharing_list=EVERYONE_AGREES,
            ),
            None,
            ControlRefusal.NOT_ALLOWED,
            id="not-allowed-to-the-owner-who-is-not-present",
        ),
        pytest.param(
            Scene(), None, ControlRefusal.AGENT_UNAVAILABLE, id="agent-unavailable-for-an-agent-that-holds-no-seat"
        ),
        pytest.param(
            Scene(seat=a_seat_of(), sharing_list=EVERYONE_AGREES),
            "a-key-no-agent-has",
            ControlRefusal.AGENT_UNAVAILABLE,
            id="agent-unavailable-for-an-unknown-key",
        ),
    ],
)
def test_a_send_away_the_control_refuses_answers_its_reason_and_writes_nothing(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, scene: Scene, key: str | None, refusal: ControlRefusal
) -> None:
    with centre_of(build_directory, issuer, mcp_url, scene) as viewer:
        answer = press(viewer, key or row_key_of(viewer.app, AGENT_SUBJECT), CENTRE_AGENT_SEND_AWAY_PATH)

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": refusal})


@pytest.mark.parametrize(
    ("groups", "owner"),
    [
        pytest.param(MEMBER_OF_THE_OWNERS_GROUP, OWNER, id="by-a-member-of-the-owners-group"),
        pytest.param((LOGIN_GROUP,), VIEWER, id="by-the-owner-in-no-owners-group"),
    ],
)
def test_a_send_away_the_person_may_make_removes_the_seat_raises_the_epoch_and_wakes_the_agents_standing(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, groups: tuple[str, ...], owner: str
) -> None:
    book = InMemoryBook(entries={AGENT_SUBJECT: BookEntry(epoch=4)}, seats={AGENT_SUBJECT: a_seat_of(owner=owner)})
    store = WakeRecordingPlaceStore()
    with centre_of(
        build_directory,
        issuer,
        mcp_url,
        Scene(groups=groups, owner=owner, sharing_list=EVERYONE_AGREES),
        place_store=store,
        open_centre_book=opening(book),
    ) as viewer:
        answer = press(viewer, row_key_of(viewer.app, AGENT_SUBJECT), CENTRE_AGENT_SEND_AWAY_PATH)

    assert answer.status_code == HTTPStatus.OK
    assert [(row["state"], row["name"]) for row in answer.json()["rows"]] == [(ControlRowState.AVAILABLE, AGENT_NAME)]
    assert (book.seats(), book.saved) == ({}, [(AGENT_SUBJECT, BookEntry(epoch=5))])
    assert store.standings_woken() == [AGENT_SUBJECT]


@pytest.mark.parametrize(
    ("groups", "seat_owner", "lease_owner", "may_send_away"),
    [
        pytest.param((LOGIN_GROUP,), OWNER, VIEWER, True, id="by-the-owner-the-lease-names"),
        pytest.param(
            (LOGIN_GROUP, callers_group(NEW_OWNER)),
            OWNER,
            NEW_OWNER,
            True,
            id="by-a-member-of-the-group-of-the-owner-the-lease-names",
        ),
        pytest.param((LOGIN_GROUP,), VIEWER, NEW_OWNER, False, id="not-by-the-former-owner-the-seat-names"),
        pytest.param(
            MEMBER_OF_THE_OWNERS_GROUP,
            OWNER,
            NEW_OWNER,
            False,
            id="not-by-a-member-of-the-former-owners-group",
        ),
    ],
)
def test_a_seated_agent_that_listens_is_here_for_and_sent_away_by_the_people_of_the_owner_its_lease_names(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    groups: tuple[str, ...],
    seat_owner: str,
    lease_owner: str,
    *,
    may_send_away: bool,
) -> None:
    seat = a_seat_of(owner=seat_owner)
    book = InMemoryBook(entries={AGENT_SUBJECT: BookEntry(epoch=4)}, seats={AGENT_SUBJECT: seat})
    scene = Scene(groups=groups, owner=lease_owner, sharing_list=EVERYONE_AGREES)
    with centre_of(build_directory, issuer, mcp_url, scene, open_centre_book=opening(book)) as viewer:
        listed = viewer.get(CENTRE_AGENTS_PATH).json()["rows"]

        answer = press(viewer, row_key_of(viewer.app, AGENT_SUBJECT), CENTRE_AGENT_SEND_AWAY_PATH)

    assert [row["state"] for row in listed] == ([ControlRowState.HERE] if may_send_away else [])
    if may_send_away:
        assert (answer.status_code, book.seats()) == (HTTPStatus.OK, {})
    else:
        assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.NOT_ALLOWED})
        assert (book.seats(), book.saved) == ({AGENT_SUBJECT: seat}, [])


def test_a_press_on_a_key_no_listening_agent_has_answers_agent_unavailable(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    with centre_of(build_directory, issuer, mcp_url) as viewer:
        answer = press(viewer, "a-key-no-agent-has")

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.AGENT_UNAVAILABLE})


@pytest.mark.parametrize("path", EACH_PRESS)
@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="a-press-that-names-no-origin"),
        pytest.param({"Sec-Fetch-Site": "cross-site"}, id="a-press-from-another-site"),
    ],
)
def test_a_press_that_another_site_made_is_refused_before_it_runs(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, headers: dict[str, str], path: str
) -> None:
    with centre_of(build_directory, issuer, mcp_url) as viewer:
        answer = viewer.post(path.format(key=row_key_of(viewer.app, AGENT_SUBJECT)), headers=headers)

    assert answer.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.parametrize("path", EACH_PRESS)
def test_a_press_without_a_session_is_refused_before_it_runs(
    build_directory: Path, issuer: FakeIssuer, path: str
) -> None:
    answer = press(composed_app(build_directory, issuer).client(), "a-key", path)

    assert answer.status_code == HTTPStatus.UNAUTHORIZED


def test_a_session_the_issuer_no_longer_refreshes_is_sent_to_sign_in(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    with centre_of(build_directory, issuer, mcp_url) as viewer:
        issuer.end_sso_session()

        answer = viewer.get(CENTRE_AGENTS_PATH)

    assert answer.status_code == HTTPStatus.UNAUTHORIZED


def the_issuer_ends_the_session(issuer: FakeIssuer) -> None:
    issuer.end_sso_session()


def the_issuer_goes_down(issuer: FakeIssuer) -> None:
    issuer.token_endpoint_down = True


@pytest.mark.parametrize("path", EACH_PRESS)
@pytest.mark.parametrize(
    ("failing", "status"),
    [
        pytest.param(the_issuer_ends_the_session, HTTPStatus.UNAUTHORIZED, id="the-session-is-no-longer-refreshed"),
        pytest.param(the_issuer_goes_down, HTTPStatus.CONFLICT, id="the-issuer-cannot-serve-the-read"),
    ],
)
def test_after_a_read_the_next_one_needs_no_issuer_and_a_press_asks_it_and_is_refused_by_its_failure(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    failing: Callable[[FakeIssuer], None],
    status: HTTPStatus,
    path: str,
) -> None:
    scene = Scene(sharing_list=EVERYONE_AGREES)
    with centre_of(build_directory, issuer, mcp_url, scene) as viewer:
        first = viewer.get(CENTRE_AGENTS_PATH)
        failing(issuer)

        again = viewer.get(CENTRE_AGENTS_PATH)
        answer = read_or_press(viewer, path)

    assert (again.status_code, again.json()) == (HTTPStatus.OK, first.json())
    assert answer.status_code == status


def test_an_agents_row_key_is_stable_and_names_no_account(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    with centre_of(build_directory, issuer, mcp_url) as viewer:
        [first] = viewer.get(CENTRE_AGENTS_PATH).json()["rows"]
        [second] = viewer.get(CENTRE_AGENTS_PATH).json()["rows"]

    assert first["key"] == second["key"]
    assert first["key"].isascii()
    assert AGENT_SUBJECT not in first["key"]
    assert OWNER not in first["key"]


@pytest.mark.parametrize(
    ("seated", "standings"),
    [
        pytest.param(True, [Standing(place=CENTRE, state=StandingState.ACTIVE)], id="holds-the-centre-with-a-seat"),
        pytest.param(False, [], id="holds-no-place-without-a-seat"),
    ],
)
def test_an_agent_accounts_standing_holds_the_centre_exactly_when_it_has_a_seat(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, seated: bool, standings: list[Standing]
) -> None:
    served = composed_app(
        build_directory,
        issuer,
        sharing_list=lambda: EVERYONE_AGREES,
        open_centre_book=a_book_that_seats({AGENT_SUBJECT: a_seat_of()} if seated else None),
    )
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
    with bound_loopback_socket() as listener, serving_on_loopback(served.app, listener):
        standing = standing_read_by(listener.getsockname()[1], mcp_url, token)

    assert list(standing.standings) == standings


def test_an_app_without_calling_readers_fails_loud() -> None:
    request = Request({"type": "http", "app": FastAPI()})

    with pytest.raises(RuntimeError, match="install_calling"):
        calling_readers(request)
