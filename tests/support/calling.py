"""The scene of the centre's calling control: a viewer, the owner of an agent that listens on its standing, and what the
control reads about them, which a test over the composed app and a test over a migrated database share."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, TypedDict, override

import httpx2
from agents.calling import BookEntry, OpenInvitation, callers_group
from agents.mcp_server import PlaceStoreError
from agents.mcp_server.memory_place_store import InMemoryPlaceStore
from agents.mcp_server.place_store import ResourceChange
from agents.member import (
    STANDING_URI,
    AcceptInvitationArguments,
    DeclineInvitationArguments,
    DeclineInvitationReason,
    place_window_uri,
)
from agents.sharing import SharingList
from agents.tools import ToolOutcome
from starlette.requests import Request

from board.config.settings import read_database_settings
from board.store.centre import Seat, open_centre_book
from board.store.postgres import database_engine
from board.web.calling import (
    CENTRE_AGENT_CALL_PATH,
    CENTRE_AGENT_SEND_AWAY_PATH,
    CENTRE_AGENTS_PATH,
    calling_readers,
)
from board.web.centre import CENTRE
from tests.support.card import ask_arguments
from tests.support.loopback import ToLoopbackSync, bound_loopback_socket, serving_on_loopback
from tests.support.mcp import (
    AGENT_OWNER,
    AGENT_SUBJECT,
    Listen,
    listening_on,
    people_meta,
    resource_token,
    standing_read_by,
    tool_called_by,
    window_read_by,
)
from tests.support.people import seed_account
from tests.support.serve import serve_and_run, serve_on_loopback
from tests.support.sign_in import ISSUER_URL, LOGIN_GROUP, PUBLIC_ORIGIN, member_claims, sign_in

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Mapping
    from pathlib import Path

    from agents.mcp_client.results import Relayed
    from agents.mcp_server.place_store import PlaceSignal
    from agents.member import MemberFacts, MemberStanding, PlaceRef, PlaceWindow, RelayedCallRefusal
    from agents.turn import JsonObject, Principal
    from fastapi import FastAPI
    from httpx2 import Response
    from starlette.types import ASGIApp
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

VIEWER = "viewer-subject"
OWNER = AGENT_OWNER
AGENT_NAME = "Beethoven"
# What a press carries for webauth's origin check when its page made it.
SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}


INVITATION_ID = "standing-invitation"
# The groups of a person who signs in to the app and may call the owner's agents without owning them.
MEMBER_OF_THE_OWNERS_GROUP = (LOGIN_GROUP, callers_group(OWNER))


class Agent(StrEnum):
    LISTENS = "listens on its standing"
    HOLDS_A_LEASE_ONLY = "was admitted but listens to nothing"


def a_seat_of(
    owner: str = OWNER,
    name: str = AGENT_NAME,
    admitted: Collection[str] = (VIEWER, OWNER),
    keep_days: int | None = None,
) -> Seat:
    """The seat the agent holds for `owner` under `name`, whose runner keeps what it remembers for `keep_days` days,
    with the `admitted` people admitted to its stay."""
    return Seat(generation="a-stay", owner=owner, name=name, keep_days=keep_days, admitted=frozenset(admitted))


def a_list_of(*yes: str, issuer: str = ISSUER_URL) -> SharingList:
    return SharingList(
        version=1,
        issuer=issuer,
        valid_until=datetime.now(UTC) + timedelta(days=1),
        agents=frozenset(yes),
        public=frozenset(),
        agent_accounts=frozenset(),
    )


@dataclass
class ListHolder:
    """The sharing list the app reads, which the test replaces while the app runs."""

    current: SharingList | None


def a_person_leaves(database: ScratchDatabase, subject: str) -> None:
    """Ends every session of the person `subject`, so that she is no longer present."""
    with database.connect() as connection:
        connection.execute("DELETE FROM sessions WHERE account_id = %s", [subject])


def the_owner_leaves(database: ScratchDatabase) -> None:
    """Ends every session of the agent's owner, so that the owner is no longer present."""
    a_person_leaves(database, OWNER)


class AList(TypedDict):
    """What `main` takes to read the sharing list."""

    sharing_list: Callable[[], SharingList | None]


def everyone_agrees(*people: str) -> AList:
    """What `main` takes so that a call or an accept is judged on a list on which `people` said yes."""
    return {"sharing_list": lambda: a_list_of(*people)}


def an_invitation_by(inviter: str, ends: datetime, owner: str = OWNER) -> OpenInvitation:
    """The invitation `inviter` holds open until `ends`, for the agent's `owner` at the centre."""
    return OpenInvitation(id=INVITATION_ID, expires_at=ends, owner=owner, bound_to=CENTRE.id, inviter=inviter)


def an_open_call(*, epoch: int, inviter: str = VIEWER) -> BookEntry:
    """The book of an agent `inviter` called, at `epoch`, whose invitation runs for another hour."""
    return BookEntry(epoch=epoch, invitation=an_invitation_by(inviter, datetime.now(UTC) + timedelta(hours=1)))


def accept_arguments(
    *, invitation: str = INVITATION_ID, epoch: int, place: PlaceRef = CENTRE, keep_days: int | None = None
) -> JsonObject:
    """The arguments of the agent's accept, as the library declares them."""
    return AcceptInvitationArguments(place=place, invitation=invitation, epoch=epoch, keep_days=keep_days).model_dump(
        mode="json"
    )


def decline_arguments(*, invitation: str = INVITATION_ID, epoch: int, place: PlaceRef = CENTRE) -> JsonObject:
    """The arguments of the agent's decline, as the library declares them."""
    return DeclineInvitationArguments(
        place=place, invitation=invitation, epoch=epoch, reason=DeclineInvitationReason.BUSY
    ).model_dump(mode="json")


@dataclass(frozen=True)
class Scene:
    """The viewer's groups, who is present, the agent's standing in the realm, the owner its token names, the seat it
    holds and the sharing list; each default is a call that lists the agent."""

    present: tuple[str, ...] = (VIEWER, OWNER)
    groups: tuple[str, ...] = MEMBER_OF_THE_OWNERS_GROUP
    owner: str = OWNER
    agent: Agent = Agent.LISTENS
    seat: Seat | None = None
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

    def woken_on(self, uri: str) -> list[str]:
        """The accounts whose listen on `uri` was woken, in the order of the wakes."""
        return [
            signal.principal.sub
            for signal in self.published
            if isinstance(signal, ResourceChange) and signal.uri == uri
        ]

    def standings_woken(self) -> list[str]:
        """The accounts whose listen on their standing was woken, in the order of the wakes."""
        return self.woken_on(STANDING_URI)

    def windows_woken(self) -> list[str]:
        """The accounts whose listen on the centre's window was woken, in the order of the wakes."""
        return self.woken_on(place_window_uri(CENTRE))


class LeaseFactsLosingPlaceStore(InMemoryPlaceStore):
    """A place store that has lost the facts of every lease, as a store does that lost its data."""

    @override
    async def facts(self, principals: Collection[Principal]) -> Mapping[Principal, MemberFacts]:
        return {}


class PublishRefusingPlaceStore(InMemoryPlaceStore):
    """A place store that refuses to publish a signal."""

    @override
    async def publish(self, signal: PlaceSignal) -> None:
        raise PlaceStoreError("refused")


def the_place_store(store: InMemoryPlaceStore) -> Callable[[object], InMemoryPlaceStore]:
    """The factory `main` takes, which hands out `store`."""
    return lambda _settings: store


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

    def rows(self) -> list[tuple[str, str, str | None]]:
        """The state and name of each row the viewer's control lists, and the outcome of a row that shows one."""
        answer = self.agents()
        assert answer.status_code == HTTPStatus.OK
        return [(row["state"], row["name"], row.get("outcome")) for row in answer.json()["rows"]]

    def press(self, agent: str = AGENT_SUBJECT, client: httpx2.Client | None = None) -> Response:
        """The call of `agent` by the person of `client`, by default the viewer."""
        return self._post(CENTRE_AGENT_CALL_PATH, agent, client)

    def send_away(self, agent: str = AGENT_SUBJECT, client: httpx2.Client | None = None) -> Response:
        """The send-away of `agent` by the person of `client`, by default the viewer."""
        return self._post(CENTRE_AGENT_SEND_AWAY_PATH, agent, client)

    def _post(self, path: str, agent: str, client: httpx2.Client | None) -> Response:
        key = row_key_of(self.app, agent)
        return (client or self.viewer).post(path.format(key=key), headers=SAME_ORIGIN)

    def standing(self) -> MemberStanding:
        return standing_read_by(self.port, self.mcp_url, self.token)

    def answer(self, tool: str, arguments: JsonObject) -> ToolOutcome:
        """The outcome of the agent's call of `tool`."""
        outcome = tool_called_by(self.port, self.mcp_url, self.token, tool, arguments, None)
        assert isinstance(outcome, ToolOutcome)
        return outcome

    def window(self) -> PlaceWindow | None:
        return window_read_by(self.port, self.mcp_url, self.token, CENTRE)

    def ask(self) -> ToolOutcome | Relayed[ToolOutcome] | RelayedCallRefusal:
        """What the front answers the agent's ask, whose turn reached the viewer and drew on the owner."""
        meta = people_meta(listeners=(VIEWER,), concerned=(OWNER,))
        return tool_called_by(self.port, self.mcp_url, self.token, "ask", ask_arguments(), meta)


@contextmanager
def signed_in(
    port: int, issuer: FakeIssuer, subject: str, groups: tuple[str, ...] = MEMBER_OF_THE_OWNERS_GROUP
) -> Generator[httpx2.Client]:
    """A client of the app served on `port` with `subject` signed in as a member of `groups`."""
    # The cookies are `Secure`, so the client talks to the public origin's https address.
    with httpx2.Client(base_url=PUBLIC_ORIGIN, transport=ToLoopbackSync(port), follow_redirects=False) as client:
        sign_in(client, issuer, subject, member_claims(groups=groups))
        yield client


def serve_signed_in(
    build_directory: Path,
    issuer: FakeIssuer,
    subjects: tuple[str, ...],
    body: Callable[[int, dict[str, httpx2.Client]], None],
    **outside: Any,
) -> None:
    """`board serve` over the environment on a loopback port while `body` runs with the port and, for each of
    `subjects`, a client with that person signed in as a member of the login group."""

    def run(port: int) -> None:
        with ExitStack() as stack:
            people = {
                subject: stack.enter_context(signed_in(port, issuer, subject, (LOGIN_GROUP,))) for subject in subjects
            }
            body(port, people)

    serve_on_loopback(build_directory, issuer, run, **outside)


def serve_the_centre(
    database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    body: Callable[[ServedCentre], None],
    *,
    groups: tuple[str, ...] = MEMBER_OF_THE_OWNERS_GROUP,
    owner: str = OWNER,
    **outside: Any,
) -> None:
    """`board serve` over the migrated `database`, where the owner holds a live session and the viewer, a member of the
    groups `groups`, signs in, while the agent listens on its standing with a token that names `owner`; `body` runs
    with them. `outside` replaces what `main` takes from outside the process."""
    seed_account(database, OWNER, sessions=1)

    def run_the_app(app: FastAPI) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT, {"agent_owner": owner, "agent_name": AGENT_NAME})
        with ExitStack() as stack:
            listener = stack.enter_context(bound_loopback_socket())
            stack.enter_context(serving_on_loopback(app, listener))
            port = listener.getsockname()[1]
            viewer = stack.enter_context(signed_in(port, issuer, VIEWER, groups))
            listen = stack.enter_context(listening_on(port, token, STANDING_URI))
            body(ServedCentre(app, viewer, port, mcp_url, token, listen))

    serve_and_run(build_directory, issuer, run_the_app, **outside)


def put_in_the_book(entry: BookEntry, agent: str = AGENT_SUBJECT) -> None:
    """The entry as the row of `agent`, written the way the app writes it."""
    with database_engine(read_database_settings()) as engine, open_centre_book(engine) as book:
        book.entries([agent])
        book.save(agent, entry)


def the_seats_hold() -> Mapping[str, Seat]:
    """The seats as the database holds them."""
    with database_engine(read_database_settings()) as engine, open_centre_book(engine) as book:
        return book.seats()


def the_book_holds(agent: str = AGENT_SUBJECT) -> BookEntry:
    """The row of `agent` as the database holds it."""
    with database_engine(read_database_settings()) as engine, open_centre_book(engine) as book:
        return book.entry_unlocked(agent)
