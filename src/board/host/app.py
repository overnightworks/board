import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from agents.calling import row_key
from agents.member import STANDING_URI
from fastapi import FastAPI
from webauth.config import WebAuthSettingError
from webauth.middleware import BearerGate
from webauth.session_groups import SessionGroups

from board.host.mcp import build_mcp, on_a_thread, standing_wake
from board.host.people import build_people
from board.host.session_sweep import SESSION_SWEEP_INTERVAL_SECONDS, sweeping_while_serving
from board.host.sign_in import SignInConfiguration, build_sign_in, refused_setting
from board.web.api import serve_api
from board.web.calling import CallingReaders, install_calling
from board.web.health import serve_health
from board.web.pages import load_pages, serve_pages

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from contextlib import AbstractContextManager
    from pathlib import Path

    from agents.mcp_server import AgentPlaceStore
    from agents.sharing import SharingList
    from webauth.config import SessionLifetime
    from webauth.ports import PersonHoldings
    from webauth.web_auth import WebAuth, WebAuthStores

    from board.host.mcp import McpMount
    from board.host.people import PeopleMount
    from board.host.session_sweep import Lifespan, Sweep
    from board.web.ask import KeepsCard
    from board.web.centre import CentreBook, OnTheCentreBook, PresentAt
    from board.web.pages import Pages


@dataclass(frozen=True)
class AppStores:
    """What the app reads and keeps outside the process: the schema check, the sessions and sign-ins, the readiness
    answer, the seat reader, the card keeper, the holdings of a person, the sweep of expired sessions, the place store
    and the leases it keeps, the accounts that hold a live session at a time under a session lifetime, the list of who
    shares places with agents, and the centre's book of calls, which `open_centre_book` opens as one transaction.
    `require_schema` raises `StartRefusedError` for a store that is not at this image's schema."""

    require_schema: Callable[[], None]
    web_auth: WebAuthStores
    database_answers: Callable[[], Awaitable[bool]]
    seat_generation: Callable[[str], str | None]
    keep_card: KeepsCard[bool]
    person_holdings: PersonHoldings
    sweep_sessions: Sweep
    places: AgentPlaceStore
    live_accounts: Callable[[datetime, SessionLifetime], frozenset[str]]
    sharing_list: Callable[[], SharingList | None]
    open_centre_book: Callable[[], AbstractContextManager[CentreBook]]


def _on_the_book(open_centre_book: Callable[[], AbstractContextManager[CentreBook]]) -> OnTheCentreBook:
    """The runner of one act on the book: the act runs on a worker thread inside one transaction, which commits when
    the act returns and ends without a trace when it raises."""

    def in_a_transaction[Result](act: Callable[[CentreBook], Result]) -> Result:
        with open_centre_book() as book:
            return act(book)

    async def on_the_book[Result](act: Callable[[CentreBook], Result], /) -> Result:
        return await asyncio.to_thread(in_a_transaction, act)

    return on_the_book


def _bearer_gate(mcp: McpMount, people: PeopleMount | None) -> BearerGate:
    """The one gate for every bearer token the app takes: the MCP resource's and the people client's."""
    machine_paths = None if people is None else people.machine_paths
    return BearerGate(resource=mcp.resource, machine_paths=machine_paths)


def create_app(sign_in: SignInConfiguration, build_directory: Path, stores: AppStores) -> FastAPI:
    """The one composer of the app: its pages, its account, centre and readiness and liveness paths, its MCP endpoint,
    and webauth's sign-in routes, gates and people routes, installed after the last route, over `stores`. The sweep of
    expired sessions, the MCP front and its leases run while the app serves. It enters and starts nothing itself. Raises
    `StartRefusedError` for a page build the shell refuses, a store not at this image's schema, a secret file or
    discovery that fails, and a setting webauth refuses, in that order."""
    pages = load_pages(build_directory)
    stores.require_schema()
    auth = build_sign_in(sign_in, pages=pages, stores=stores.web_auth)
    now = partial(_wall_clock, auth.config.wall_clock)
    present = _present(stores, auth.config.session_lifetime)
    on_the_book = _on_the_book(stores.open_centre_book)
    mcp = build_mcp(
        sign_in.settings,
        sign_in.realm,
        stores.seat_generation,
        stores.keep_card,
        stores.places,
        now,
        present,
        on_the_book,
    )
    people = build_people(sign_in.realm, stores.person_holdings)
    sweep = sweeping_while_serving(stores.sweep_sessions, SESSION_SWEEP_INTERVAL_SECONDS)
    readers = _calling_readers(sign_in.settings.oidc_issuer, auth, mcp, stores, now, present, on_the_book)
    return _mounted_app(pages, stores.database_answers, auth, mcp, people, sweep, readers)


def _wall_clock(seconds_since_epoch: Callable[[], float]) -> datetime:
    return datetime.fromtimestamp(seconds_since_epoch(), UTC)


def _present(stores: AppStores, lifetime: SessionLifetime) -> PresentAt:
    """Who holds a live session at a time under the gate's own lifetime."""

    def present(at: datetime) -> frozenset[str]:
        return stores.live_accounts(at, lifetime)

    return on_a_thread(present)


def _calling_readers(
    issuer: str,
    auth: WebAuth,
    mcp: McpMount,
    stores: AppStores,
    now: Callable[[], datetime],
    present: PresentAt,
    on_the_book: OnTheCentreBook,
) -> CallingReaders:
    """What the centre's agents route reads: the groups of a session fresh from the issuer, who is present, the members
    that listen on their standing and their leases, the seats, and the book of calls with the wake of a standing."""
    return CallingReaders(
        now=now,
        groups_of=SessionGroups(auth.relying_party, stores.web_auth.sessions, auth.config).of_connection,
        present=present,
        listeners=partial(mcp.changes.listeners, STANDING_URI),
        member_facts=mcp.leases.facts,
        seat_generation=on_a_thread(stores.seat_generation),
        sharing_list=stores.sharing_list,
        on_the_book=on_the_book,
        standing_changed=standing_wake(mcp.changes),
        issuer=issuer,
        row_key=partial(row_key, auth.config.signing_key),
    )


def _mounted_app(
    pages: Pages,
    database_answers: Callable[[], Awaitable[bool]],
    auth: WebAuth,
    mcp: McpMount,
    people: PeopleMount | None,
    lifespan: Lifespan,
    readers: CallingReaders,
) -> FastAPI:
    # The pages are the whole surface; no schema or documentation routes.
    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=mcp.serving_while(lifespan),
    )
    serve_pages(app, pages)
    serve_health(app, database_answers, mcp.alive)
    serve_api(app)
    install_calling(app, readers)
    mcp.add_route(app)
    try:
        auth.install(app, bearer=_bearer_gate(mcp, people), people=None if people is None else people.holdings)
    except WebAuthSettingError as refusal:
        raise refused_setting(refusal) from None
    return app
