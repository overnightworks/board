"""Board's sign-in over an issuer that runs in the test: the realm, the settings and secret files that name it, and the
app composed from them over webauth's single-process stores."""

import secrets
from contextlib import asynccontextmanager, contextmanager, nullcontext
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, NoReturn, override

from agents.calling import NO_BOOK_ENTRY, BookEntry
from agents.mcp_server import PlaceStoreError
from agents.mcp_server.memory_place_store import InMemoryPlaceStore
from fastapi.testclient import TestClient
from webauth.postgres import SessionStoreError
from webauth.testing import FakeIssuer
from webauth.testing.single_process_stores import SingleProcessStores
from webauth.web_auth import IssuerCalls, WebAuthStores

from board.config.settings import (
    ADMIN_GROUP_SETTING,
    CLIENT_ID_SETTING,
    CREDENTIALS_FILE_SETTING,
    LOGIN_GROUP_SETTING,
    MCP_CLIENT_ID_SETTING,
    MCP_SCOPE_SETTING,
    OIDC_CLIENT_SECRET_FILE_SETTING,
    OIDC_ISSUER_SETTING,
    PUBLIC_ORIGIN_SETTING,
    REALM_PREFIX,
    REDIS_URL_SETTING,
    SESSION_SECRET_FILE_SETTING,
    read_realm_settings,
    read_sign_in_settings,
    setting_name,
)
from board.host.app import AppStores, create_app
from board.host.sign_in import SIGN_IN_PATHS, SignInConfiguration
from board.store.accounts import LoggingAuditSink
from board.store.centre import Seat
from tests.support.loopback import LOOPBACK_HOST, free_port
from tests.support.object_store import in_memory_object_store
from tests.support.readiness import the_database_answers
from tests.support.settings import BUCKET_SETTING, ENDPOINT_SETTING, REGION_SETTING, SHARING_LIST_SETTING

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Collection, Generator, Mapping, Sequence
    from contextlib import AbstractContextManager
    from datetime import datetime, timedelta
    from pathlib import Path

    import httpx2
    from agents.config import SharingSource
    from agents.mcp_server import AgentPlaceStore
    from agents.mcp_server.place_store import ListeningTurn, PlaceSignal
    from agents.turn import Principal
    from fastapi import FastAPI
    from webauth.config import SessionLifetime
    from webauth.ports import ErasureIncomplete, HeldExport, KindCount, PersonCounts

    from board.config.settings import RedisSettings
    from board.host.sharing_list import SharingListSource
    from board.store.cards import ListedCard, ListedReport
    from board.web.centre import CentreBook, ListNow

REALM_PATH = "/realms/board"
ISSUER_URL = f"https://issuer.example{REALM_PATH}"
CLIENT_ID = "board"
LOGIN_GROUP = "/apps/board"
ADMIN_GROUP = "/apps/board/admin"
MCP_GROUP = "/apps/board/mcp"
AGENT_GROUP = "/agents"
MCP_SCOPE = "board:mcp"
MCP_CLIENT_ID = "board-mcp"
PUBLIC_ORIGIN = "https://board.test"
LOCAL_ORIGIN = "http://127.0.0.1:8000"
# What the refusal tests put where a password or a secret value would stand; no line may repeat it.
SENTINEL = "sentinel-value"
REDIS_URL = "redis://redis.test:6379/0"
BUCKET = "board-bucket"
# A bucket nothing reaches: a test that serves a real one sets the run's Garage over these.
ENDPOINT = "http://objects.test:3900"
REGION = "garage"
# The pod network, whose proxy names the client.
TRUSTED_PROXIES = "10.42.0.0/16"


def fake_issuer(client_secret: str, issuer_url: str = ISSUER_URL) -> FakeIssuer:
    return FakeIssuer(issuer=issuer_url, client_id=CLIENT_ID, client_secret=client_secret)


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def serve_environment(
    directory: Path, client_secret: str, public_origin: str = PUBLIC_ORIGIN, issuer_url: str = ISSUER_URL
) -> dict[str, str]:
    """The environment `board serve` reads beyond the database, with the two secrets and the bucket's key in files of
    `directory`. The sharing list's address is a loopback port nobody listens on, so no test asks one outside."""
    session_secret_file = directory / "session-secret"
    session_secret_file.write_text(new_secret() + "\n")
    client_secret_file = directory / "oidc-client-secret"
    client_secret_file.write_text(client_secret + "\n")
    credentials_file = directory / "object-store-credentials"
    credentials_file.write_text(
        f"[default]\naws_access_key_id = {new_secret()}\naws_secret_access_key = {new_secret()}\n"
    )
    return {
        OIDC_ISSUER_SETTING: issuer_url,
        PUBLIC_ORIGIN_SETTING: public_origin,
        setting_name("trusted_proxies"): TRUSTED_PROXIES,
        SESSION_SECRET_FILE_SETTING: str(session_secret_file),
        OIDC_CLIENT_SECRET_FILE_SETTING: str(client_secret_file),
        REDIS_URL_SETTING: REDIS_URL,
        CLIENT_ID_SETTING: CLIENT_ID,
        LOGIN_GROUP_SETTING: LOGIN_GROUP,
        ADMIN_GROUP_SETTING: ADMIN_GROUP,
        setting_name("mcp_group", REALM_PREFIX): MCP_GROUP,
        MCP_SCOPE_SETTING: MCP_SCOPE,
        setting_name("agent_group", REALM_PREFIX): AGENT_GROUP,
        MCP_CLIENT_ID_SETTING: MCP_CLIENT_ID,
        BUCKET_SETTING: BUCKET,
        ENDPOINT_SETTING: ENDPOINT,
        REGION_SETTING: REGION,
        CREDENTIALS_FILE_SETTING: str(credentials_file),
        SHARING_LIST_SETTING: f"http://{LOOPBACK_HOST}:{free_port()}/sharing.json",
    }


def in_memory_place_store(_settings: RedisSettings) -> AgentPlaceStore:
    """The place store of tests that need no Redis."""
    return InMemoryPlaceStore()


class RefusingPlaceStore(InMemoryPlaceStore):
    """A place store that refuses every subscription at once."""

    @asynccontextmanager
    async def following(
        self,
        *,
        on_resync: Callable[[], None],
        on_signal: Callable[[PlaceSignal | ListeningTurn], None],
        on_failed: Callable[[Exception], None],
        ready_within: timedelta,
    ) -> AsyncGenerator[None]:
        raise PlaceStoreError("refused")
        yield


class UnreadablePlaceStore(InMemoryPlaceStore):
    """A place store that fails every read of who listens."""

    @override
    async def listeners(self, uri: str) -> frozenset[Principal]:
        raise PlaceStoreError("unreadable")


class StoppingLeaseStore(InMemoryPlaceStore):
    """A place store whose service of lapsed leases ends in an error that is no failure of the store."""

    @override
    async def serve_lapses(self, handle: Callable[[Principal, str], Awaitable[None]]) -> NoReturn:
        raise RuntimeError("stopped")


def refusing_place_store(_settings: RedisSettings) -> AgentPlaceStore:
    """The place store of tests whose start the Redis refuses."""
    return RefusingPlaceStore()


def issuer_arguments(issuer: FakeIssuer) -> dict[str, Any]:
    """The calls `main` makes to the issuer, answered by `issuer`."""
    return {
        "issuer_calls": IssuerCalls(
            post_token_request=issuer.post_token_request,
            fetch_key_set=issuer.fetch_key_set,
            fetch_provider_metadata=issuer.fetch_provider_metadata,
        ),
    }


def no_list() -> None:
    """A list that was lost: none is valid."""


@dataclass(frozen=True)
class HandedInList:
    """The source of the sharing list a test holds, in place of the one that fetches it: `current` answers the list at
    each act. It fetches nothing, so it is never dead."""

    current: Callable[[], ListNow]

    @property
    def dead(self) -> bool:
        return False

    @asynccontextmanager
    async def running(self) -> AsyncGenerator[None]:
        yield


def handing_in(current: Callable[[], ListNow]) -> SharingListSource:
    """The factory `main` takes, whose source answers what `current` answers, whatever address it is given."""

    def source(_address: SharingSource, _issuer: str, _now: Callable[[], datetime]) -> HandedInList:
        return HandedInList(current)

    return source


def outside_arguments(
    issuer: FakeIssuer,
    *,
    sharing_list: Callable[[], ListNow] = no_list,
    list_source: SharingListSource | None = None,
    **outside: Any,
) -> dict[str, Any]:
    """What `main` takes from outside the process: its calls to the issuer, a place store and a bucket that keep their
    state in the process, and the sharing list, which `sharing_list` answers unless `list_source` builds a source of its
    own. `outside` replaces any of them."""
    return {
        **issuer_arguments(issuer),
        "place_store": in_memory_place_store,
        "object_store": in_memory_object_store,
        "sharing_list": list_source or handing_in(sharing_list),
        **outside,
    }


def sign_in_configuration(issuer: FakeIssuer) -> SignInConfiguration:
    """The configuration the environment names, its calls to the issuer answered by `issuer`."""
    return SignInConfiguration(read_sign_in_settings(), read_realm_settings(), **issuer_arguments(issuer))


@dataclass(frozen=True)
class SignedOutApp:
    """The composed app."""

    app: FastAPI

    def client(self, *, raise_server_exceptions: bool = True) -> TestClient:
        # The cookies are `Secure`, so the client talks to the public origin's https address.
        return TestClient(
            self.app,
            base_url=PUBLIC_ORIGIN,
            follow_redirects=False,
            raise_server_exceptions=raise_server_exceptions,
        )


def single_process_stores() -> WebAuthStores:
    stores = SingleProcessStores(audit=LoggingAuditSink())
    return WebAuthStores(sign_in=stores.transaction, sessions=lambda: nullcontext(stores.sessions))


def these_accounts_are_live(*accounts: str) -> Callable[[datetime, SessionLifetime], frozenset[str]]:
    """The read of who holds a live session, which answers `accounts` whatever the time."""
    return lambda _at, _lifetime: frozenset(accounts)


NOBODY_IS_LIVE = these_accounts_are_live()


async def nobody_is_present(_at: datetime) -> frozenset[str]:
    return frozenset()


@dataclass(frozen=True)
class Seating:
    """A seat an act wrote: the agent and the stay's generation, the owner and name and the keep period."""

    agent: str
    generation: str
    owner: str
    name: str
    keep_days: int | None


class InMemoryBook:
    """A book in memory: it holds the entries and the seats it is given, reads an agent no entry holds at epoch 0, and
    keeps what an act saves, seats and unseats."""

    def __init__(self, entries: Mapping[str, BookEntry] | None = None, seats: Mapping[str, Seat] | None = None) -> None:
        self._entries = dict(entries or {})
        self._seats = dict(seats or {})
        self.saved: list[tuple[str, BookEntry]] = []
        self.seatings: list[Seating] = []

    def entries(self, agents: Collection[str]) -> Mapping[str, BookEntry]:
        return {agent: self.entry_unlocked(agent) for agent in agents}

    def entry_unlocked(self, agent: str) -> BookEntry:
        return self._entries.get(agent, NO_BOOK_ENTRY)

    def seats(self) -> Mapping[str, Seat]:
        return dict(self._seats)

    def save(self, agent: str, entry: BookEntry) -> None:
        self.saved.append((agent, entry))
        self._entries[agent] = entry

    def seat(self, agent: str, *, generation: str, owner: str, name: str, keep_days: int | None) -> None:
        self.seatings.append(Seating(agent, generation, owner, name, keep_days))
        self._seats[agent] = Seat(generation, owner, name, keep_days, admitted=frozenset())

    def admit(self, agent: str, people: Collection[str]) -> None:
        seat = self._seats[agent]
        self._seats[agent] = replace(seat, admitted=seat.admitted | set(people))

    def unseat(self, agent: str) -> None:
        del self._seats[agent]


class HoldsNoCall(InMemoryBook):
    """A book that holds no call and takes none: it reads every agent at epoch 0, holds the seats it is given, and a
    write fails the test."""

    @override
    def save(self, agent: str, entry: BookEntry) -> None:
        raise AssertionError((agent, entry))

    @override
    def seat(self, agent: str, *, generation: str, owner: str, name: str, keep_days: int | None) -> None:
        raise AssertionError((agent, generation, owner, name, keep_days))

    @override
    def admit(self, agent: str, people: Collection[str]) -> None:
        raise AssertionError((agent, people))

    @override
    def unseat(self, agent: str) -> None:
        raise AssertionError(agent)


class FailsToLock(HoldsNoCall):
    """A book that reads its seats and fails at the lock an act takes first, as a store that fails under an act does."""

    @override
    def entries(self, agents: Collection[str]) -> Mapping[str, BookEntry]:
        raise SessionStoreError("failed")


@contextmanager
def a_book_that_fails_to_lock() -> Generator[CentreBook]:
    yield FailsToLock()


def opening(book: CentreBook) -> Callable[[], AbstractContextManager[CentreBook]]:
    """The opener of `book`, the same book at each opening, which the test reads afterwards."""

    @contextmanager
    def open_book() -> Generator[CentreBook]:
        yield book

    return open_book


def a_book_that_seats(seats: Mapping[str, Seat] | None = None) -> Callable[[], AbstractContextManager[CentreBook]]:
    """The opener of a book that holds no call and the `seats`."""

    @contextmanager
    def open_book() -> Generator[CentreBook]:
        yield HoldsNoCall(seats=seats)

    return open_book


a_book_that_holds_no_call = a_book_that_seats()


async def on_a_book_that_holds_no_call[Result](act: Callable[[CentreBook], Result], /) -> Result:
    """The runner of the book that holds no call, for what composes the front without an app."""
    return act(HoldsNoCall())


def keeps_no_card(**_card: object) -> bool:
    return False


def keeps_no_report(**_report: object) -> int:
    return 0


def lists_no_card(_listener: str) -> list[ListedCard]:
    return []


def lists_no_report(_listener: str) -> list[ListedReport]:
    return []


class HoldsNobody:
    """The holdings of an app whose test names no people client, so no people route asks for them."""

    def export(self, subject: str) -> HeldExport:
        raise AssertionError(subject)

    def census(self, subject: str) -> PersonCounts:
        raise AssertionError(subject)

    def stop_work(self, subject: str) -> AbstractContextManager[tuple[KindCount, ...]]:
        raise AssertionError(subject)

    def erase(self, subject: str) -> PersonCounts | ErasureIncomplete:
        raise AssertionError(subject)


def sweeps_nothing(_now: datetime) -> int:
    return 0


def composed_app(
    build_directory: Path,
    issuer: FakeIssuer,
    database_answers: Callable[[], Awaitable[bool]] = the_database_answers,
    place_store: AgentPlaceStore | None = None,
    *,
    live_accounts: Callable[[datetime, SessionLifetime], frozenset[str]] = NOBODY_IS_LIVE,
    sharing_list: Callable[[], ListNow] = no_list,
    open_centre_book: Callable[[], AbstractContextManager[CentreBook]] = a_book_that_holds_no_call,
    cards_listed_to: Callable[[str], Sequence[ListedCard]] = lists_no_card,
    reports_listed_to: Callable[[str], Sequence[ListedReport]] = lists_no_report,
) -> SignedOutApp:
    """The app over single-process stores, in which `live_accounts` answers who holds a live session, `sharing_list`
    answers the list, `open_centre_book` opens the book of calls and seats, which by default holds none, and
    `cards_listed_to` and `reports_listed_to` read what names a person as a listener, by default nothing."""
    stores = AppStores(
        require_schema=lambda: None,
        web_auth=single_process_stores(),
        database_answers=database_answers,
        keep_card=keeps_no_card,
        keep_report=keeps_no_report,
        cards_listed_to=cards_listed_to,
        reports_listed_to=reports_listed_to,
        person_holdings=lambda _centre: HoldsNobody(),
        sweep_sessions=sweeps_nothing,
        places=InMemoryPlaceStore() if place_store is None else place_store,
        live_accounts=live_accounts,
        sharing_list=lambda _now: HandedInList(sharing_list),
        open_centre_book=open_centre_book,
    )
    return SignedOutApp(create_app(sign_in_configuration(issuer), build_directory, stores))


def member_claims(*, groups: tuple[str, ...] = (LOGIN_GROUP,), username: str = "anna") -> Mapping[str, object]:
    return {"groups": list(groups), "preferred_username": username}


def sign_in(client: httpx2.Client, issuer: FakeIssuer, subject: str, claims: Mapping[str, object]) -> None:
    """Walks the browser's way through the issuer for `subject`: the start route, the issuer's answer, the callback."""
    authorization_url = client.get(SIGN_IN_PATHS.start).headers["location"]
    callback_query = issuer.authorize(authorization_url, subject=subject, claims=claims)
    client.get(f"{SIGN_IN_PATHS.callback}?{callback_query}")
