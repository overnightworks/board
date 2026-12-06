from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import FastAPI
from webauth.config import WebAuthSettingError
from webauth.middleware import BearerGate

from board.host.mcp import build_mcp
from board.host.people import build_people
from board.host.session_sweep import SESSION_SWEEP_INTERVAL_SECONDS, sweeping_while_serving
from board.host.sign_in import SignInConfiguration, build_sign_in, refused_setting
from board.web.api import serve_api
from board.web.health import serve_health
from board.web.pages import load_pages, serve_pages

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from agents.mcp_server import PlaceStore
    from webauth.ports import PersonHoldings
    from webauth.web_auth import WebAuth, WebAuthStores

    from board.host.mcp import McpMount
    from board.host.people import PeopleMount
    from board.host.session_sweep import Lifespan, Sweep
    from board.web.ask import KeepsCard
    from board.web.pages import Pages


@dataclass(frozen=True)
class AppStores:
    """What the app reads and keeps outside the process: the schema check, the sessions and sign-ins, the readiness
    answer, the seat reader, the card keeper, the holdings of a person, the sweep of expired sessions and the place
    store. `require_schema` raises `StartRefusedError` for a store that is not at this image's schema."""

    require_schema: Callable[[], None]
    web_auth: WebAuthStores
    database_answers: Callable[[], Awaitable[bool]]
    seat_generation: Callable[[str], str | None]
    keep_card: KeepsCard[bool]
    person_holdings: PersonHoldings
    sweep_sessions: Sweep
    places: PlaceStore


def _bearer_gate(mcp: McpMount, people: PeopleMount | None) -> BearerGate:
    """The one gate for every bearer token the app takes: the MCP resource's and the people client's."""
    machine_paths = None if people is None else people.machine_paths
    return BearerGate(resource=mcp.resource, machine_paths=machine_paths)


def create_app(sign_in: SignInConfiguration, build_directory: Path, stores: AppStores) -> FastAPI:
    """The one composer of the app: its pages, its account, readiness and liveness paths, its MCP endpoint, and
    webauth's sign-in routes, gates and people routes, installed after the last route, over `stores`. The sweep of
    expired sessions and the MCP front run while the app serves. It enters and starts nothing itself. Raises
    `StartRefusedError` for a page build the shell refuses, a store not at this image's schema, a secret file or
    discovery that fails, and a setting webauth refuses, in that order."""
    pages = load_pages(build_directory)
    stores.require_schema()
    auth = build_sign_in(sign_in, pages=pages, stores=stores.web_auth)
    mcp = build_mcp(sign_in.settings, sign_in.realm, stores.seat_generation, stores.keep_card, stores.places)
    people = build_people(sign_in.realm, stores.person_holdings)
    sweep = sweeping_while_serving(stores.sweep_sessions, SESSION_SWEEP_INTERVAL_SECONDS)
    return _mounted_app(pages, stores.database_answers, auth, mcp, people, sweep)


def _mounted_app(
    pages: Pages,
    database_answers: Callable[[], Awaitable[bool]],
    auth: WebAuth,
    mcp: McpMount,
    people: PeopleMount | None,
    lifespan: Lifespan,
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
    mcp.add_route(app)
    try:
        auth.install(app, bearer=_bearer_gate(mcp, people), people=None if people is None else people.holdings)
    except WebAuthSettingError as refusal:
        raise refused_setting(refusal) from None
    return app
