"""The centre's agents route over the composed app: a signed-in person in the calling group sees an agent that listens
on its standing, whose owner is present, as available; an agent whose owner is away, that does not listen, that sits
or that is called by a person outside the group lists no row. The agent listens through a real `/mcp` call on the
loopback server, which also makes its lease."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.calling import ControlRefusal, ControlRowState
from agents.member import STANDING_URI, Standing, StandingState
from agents.sharing import SharingList
from fastapi import FastAPI
from starlette.requests import Request
from webauth.ports import StoreUnavailableError
from webauth.postgres import SessionStoreError

from board.web.calling import CALLING_GROUP, CENTRE_AGENTS_PATH, calling_readers
from board.web.centre import CENTRE
from tests.support.loopback import bound_loopback_socket, serving_on_loopback
from tests.support.mcp import AGENT_SUBJECT, listening_on, resource_token, resources_listed_to, standing_read_by
from tests.support.sign_in import (
    ISSUER_URL,
    LOGIN_GROUP,
    UnreadablePlaceStore,
    composed_app,
    member_claims,
    sign_in,
    these_accounts_are_live,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from agents.mcp_server import AgentPlaceStore
    from fastapi.testclient import TestClient
    from webauth.config import SessionLifetime
    from webauth_testing import FakeIssuer

pytestmark = pytest.mark.usefixtures("sign_in_settings")

VIEWER = "viewer-subject"
OWNER = "owner-account"
AGENT_NAME = "Beethoven"


class Agent(StrEnum):
    LISTENS = "listens on its standing"
    HOLDS_A_LEASE_ONLY = "was admitted but listens to nothing"


def a_list_of(*yes: str) -> SharingList:
    return SharingList(
        version=1,
        issuer=ISSUER_URL,
        valid_until=datetime.now(UTC) + timedelta(days=1),
        agents=frozenset(yes),
        public=frozenset(),
        agent_accounts=frozenset(),
    )


@dataclass(frozen=True)
class Scene:
    """The viewer's groups, who is present, the agent's standing in the realm and the sharing list; each default is a
    call that lists the agent."""

    present: tuple[str, ...] = (VIEWER, OWNER)
    groups: tuple[str, ...] = (LOGIN_GROUP, CALLING_GROUP)
    agent: Agent = Agent.LISTENS
    seated: bool = False
    sharing_list: SharingList | None = field(default=None)


@contextmanager
def centre_of(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    scene: Scene = Scene(),
    *,
    place_store: AgentPlaceStore | None = None,
    live_accounts: Callable[[datetime, SessionLifetime], frozenset[str]] | None = None,
) -> Generator[TestClient]:
    """The viewer's client, signed in at the app, while the agent is as `scene` says and the app serves on a loopback
    port. `place_store` and `live_accounts` replace what the scene arranges."""
    served = composed_app(
        build_directory,
        issuer,
        place_store=place_store,
        live_accounts=live_accounts or these_accounts_are_live(*scene.present),
        seated=(AGENT_SUBJECT,) if scene.seated else (),
        sharing_list=lambda: scene.sharing_list,
    )
    viewer = served.client()
    sign_in(viewer, issuer, VIEWER, member_claims(groups=scene.groups))
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT, {"agent_owner": OWNER, "agent_name": AGENT_NAME})
    with bound_loopback_socket() as listener, serving_on_loopback(served.app, listener):
        port = listener.getsockname()[1]
        if scene.agent is Agent.LISTENS:
            with listening_on(port, token, STANDING_URI):
                yield viewer
        else:
            resources_listed_to(port, token)
            yield viewer


@pytest.mark.parametrize(
    ("scene", "names", "shown"),
    [
        pytest.param(Scene(), [AGENT_NAME], True, id="available-under-no-list"),
        pytest.param(Scene(sharing_list=a_list_of(VIEWER, OWNER)), [AGENT_NAME], True, id="available-under-all-yes"),
        pytest.param(Scene(sharing_list=a_list_of(VIEWER)), [AGENT_NAME], True, id="available-under-a-no"),
        pytest.param(Scene(present=(VIEWER,)), [], True, id="no-row-while-the-owner-is-away-under-no-list"),
        pytest.param(
            Scene(present=(VIEWER,), sharing_list=a_list_of(VIEWER)),
            [],
            True,
            id="no-row-while-the-owner-is-away-under-a-no",
        ),
        pytest.param(
            Scene(present=(VIEWER,), sharing_list=a_list_of(VIEWER, OWNER)),
            [],
            True,
            id="no-row-while-the-owner-is-away-under-all-yes",
        ),
        pytest.param(Scene(agent=Agent.HOLDS_A_LEASE_ONLY), [], True, id="no-row-for-an-agent-that-does-not-listen"),
        pytest.param(Scene(groups=(LOGIN_GROUP,)), [], False, id="no-row-for-a-viewer-outside-the-calling-group"),
        pytest.param(
            Scene(groups=(LOGIN_GROUP, f"{CALLING_GROUP}/sub")),
            [],
            False,
            id="no-row-for-a-subgroup-of-the-calling-group",
        ),
        pytest.param(
            Scene(groups=(LOGIN_GROUP, f"{CALLING_GROUP}-old")),
            [],
            False,
            id="no-row-for-a-group-named-like-the-calling-group",
        ),
        pytest.param(
            Scene(groups=(LOGIN_GROUP, f"/other{CALLING_GROUP}")),
            [],
            False,
            id="no-row-for-a-group-below-another-parent",
        ),
        pytest.param(Scene(seated=True), [], True, id="no-row-for-an-agent-that-sits"),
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


def test_a_group_read_the_issuer_cannot_serve_answers_try_again(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    with centre_of(build_directory, issuer, mcp_url) as viewer:
        issuer.token_endpoint_down = True

        answer = viewer.get(CENTRE_AGENTS_PATH)

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.TRY_AGAIN})


def an_unreachable_session_store(_at: datetime, _lifetime: SessionLifetime) -> frozenset[str]:
    raise StoreUnavailableError("unreachable")


def a_failing_session_store(_at: datetime, _lifetime: SessionLifetime) -> frozenset[str]:
    raise SessionStoreError("failed")


@pytest.mark.parametrize(
    ("place_store", "live_accounts"),
    [
        pytest.param(UnreadablePlaceStore(), None, id="the-place-store-fails"),
        pytest.param(None, an_unreachable_session_store, id="the-session-store-is-unreachable"),
        pytest.param(None, a_failing_session_store, id="the-session-store-fails"),
    ],
)
def test_a_store_that_fails_answers_try_again(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    place_store: AgentPlaceStore | None,
    live_accounts: Callable[[datetime, SessionLifetime], frozenset[str]] | None,
) -> None:
    scene = Scene(agent=Agent.HOLDS_A_LEASE_ONLY)
    with centre_of(
        build_directory, issuer, mcp_url, scene, place_store=place_store, live_accounts=live_accounts
    ) as viewer:
        answer = viewer.get(CENTRE_AGENTS_PATH)

    assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": ControlRefusal.TRY_AGAIN})


def test_a_session_the_issuer_no_longer_refreshes_is_sent_to_sign_in(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    with centre_of(build_directory, issuer, mcp_url) as viewer:
        issuer.end_sso_session()

        answer = viewer.get(CENTRE_AGENTS_PATH)

    assert answer.status_code == HTTPStatus.UNAUTHORIZED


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
    served = composed_app(build_directory, issuer, seated=(AGENT_SUBJECT,) if seated else ())
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
    with bound_loopback_socket() as listener, serving_on_loopback(served.app, listener):
        standing = standing_read_by(listener.getsockname()[1], mcp_url, token)

    assert list(standing.standings) == standings


def test_an_app_without_calling_readers_fails_loud() -> None:
    request = Request({"type": "http", "app": FastAPI()})

    with pytest.raises(RuntimeError, match="install_calling"):
        calling_readers(request)
