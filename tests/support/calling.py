"""The scene of the centre's calling control: a viewer, the owner of an agent that listens on its standing, and what the
control reads about them, which a test over the composed app and a test over a migrated database share."""

from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any, override

import httpx2
from agents.mcp_server import InMemoryPlaceStore, PlaceStoreError
from agents.mcp_server.place_store import ResourceChange
from agents.member import STANDING_URI
from agents.sharing import SharingList
from starlette.requests import Request

from board.config.settings import read_database_settings
from board.store.centre import open_centre_book
from board.store.postgres import database_engine
from board.web.calling import CALLING_GROUP, CENTRE_AGENT_CALL_PATH, CENTRE_AGENTS_PATH, calling_readers
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket, serving_on_loopback
from tests.support.mcp import AGENT_SUBJECT, Listen, listening_on, resource_token, standing_read_by
from tests.support.people import seed_account
from tests.support.serve import serve_and_run
from tests.support.sign_in import ISSUER_URL, LOGIN_GROUP, PUBLIC_ORIGIN, member_claims, sign_in

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agents.calling import BookEntry
    from agents.mcp_server.place_store import PlaceSignal
    from agents.member import MemberStanding
    from fastapi import FastAPI
    from httpx2 import Response
    from starlette.types import ASGIApp
    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

VIEWER = "viewer-subject"
OWNER = "owner-account"
AGENT_NAME = "Beethoven"
# What a press carries for webauth's origin check when its page made it.
SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}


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


DEFAULT_SCENE = Scene()


def row_key_of(app: ASGIApp, agent: str) -> str:
    """The row key `app` gives the agent account `agent`."""
    return calling_readers(Request({"type": "http", "app": app})).row_key(agent)


class WakeRecordingPlaceStore(InMemoryPlaceStore):
    """A place store that keeps every signal published through it."""

    def __init__(self) -> None:
        super().__init__()
        self.published: list[PlaceSignal] = []

    @override
    async def publish(self, signal: PlaceSignal) -> None:
        self.published.append(signal)
        await super().publish(signal)

    def standings_woken(self) -> list[str]:
        """The accounts whose listen on their standing was woken, in the order of the wakes."""
        return [
            signal.principal.sub
            for signal in self.published
            if isinstance(signal, ResourceChange) and signal.uri == STANDING_URI
        ]


class PublishRefusingPlaceStore(InMemoryPlaceStore):
    """A place store that refuses to publish a signal."""

    @override
    async def publish(self, signal: PlaceSignal) -> None:
        raise PlaceStoreError("refused")


def the_place_store(store: InMemoryPlaceStore) -> Callable[[object], InMemoryPlaceStore]:
    """The factory `main` takes, which hands out `store`."""
    return lambda _settings: store


class ToLoopbackSync(httpx2.BaseTransport):
    """Sends a request, whatever address it names, to a port on loopback, with the Host header it was made with."""

    def __init__(self, port: int) -> None:
        self._port = port
        self._transport = httpx2.HTTPTransport()

    @override
    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        to_loopback = httpx2.Request(
            request.method,
            request.url.copy_with(scheme="http", host=LOOPBACK_HOST, port=self._port),
            headers=request.headers,
            stream=request.stream,
            extensions=request.extensions,
        )
        return self._transport.handle_request(to_loopback)


@dataclass(frozen=True)
class ServedCentre:
    """The viewer signed in at the app, and the agent that listens on its standing, both through the app served on
    loopback, so that a wake a request makes reaches the listen on the loop that serves it."""

    app: FastAPI
    viewer: httpx2.Client
    port: int
    mcp_url: str
    token: str
    listen: Listen

    def agents(self) -> Response:
        return self.viewer.get(CENTRE_AGENTS_PATH)

    def press(self) -> Response:
        key = row_key_of(self.app, AGENT_SUBJECT)
        return self.viewer.post(CENTRE_AGENT_CALL_PATH.format(key=key), headers=SAME_ORIGIN)

    def standing(self) -> MemberStanding:
        return standing_read_by(self.port, self.mcp_url, self.token)


def serve_the_centre(
    database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    body: Callable[[ServedCentre], None],
    **outside: Any,
) -> None:
    """`board serve` over the migrated `database`, where the owner holds a live session and the viewer, a member of the
    calling group, signs in, while the agent listens on its standing; `body` runs with them. `outside` replaces what
    `main` takes from outside the process."""
    seed_account(database, OWNER, sessions=1)

    def run_the_app(app: FastAPI) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT, {"agent_owner": OWNER, "agent_name": AGENT_NAME})
        with ExitStack() as stack:
            listener = stack.enter_context(bound_loopback_socket())
            stack.enter_context(serving_on_loopback(app, listener))
            port = listener.getsockname()[1]
            # The cookies are `Secure`, so the viewer talks to the public origin's https address.
            viewer = stack.enter_context(
                httpx2.Client(base_url=PUBLIC_ORIGIN, transport=ToLoopbackSync(port), follow_redirects=False)
            )
            sign_in(viewer, issuer, VIEWER, member_claims(groups=(LOGIN_GROUP, CALLING_GROUP)))
            listen = stack.enter_context(listening_on(port, token, STANDING_URI))
            body(ServedCentre(app, viewer, port, mcp_url, token, listen))

    serve_and_run(build_directory, issuer, run_the_app, **outside)


def put_in_the_book(entry: BookEntry) -> None:
    """The entry as the agent's row, written the way the app writes it."""
    with database_engine(read_database_settings()) as engine, open_centre_book(engine) as book:
        book.entries([AGENT_SUBJECT])
        book.save(AGENT_SUBJECT, entry)


def the_book_holds() -> BookEntry:
    """The agent's row as the database holds it."""
    with database_engine(read_database_settings()) as engine, open_centre_book(engine) as book:
        return book.entry_unlocked(AGENT_SUBJECT)
