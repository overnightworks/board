from typing import TYPE_CHECKING

from fastapi import FastAPI
from webauth.config import WebAuthSettingError
from webauth.middleware import BearerGate

from board.host.sign_in import refused_setting
from board.web.api import serve_api
from board.web.health import serve_health
from board.web.pages import serve_pages

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from webauth.web_auth import WebAuth

    from board.host.mcp import McpMount
    from board.host.people import PeopleMount
    from board.host.session_sweep import Lifespan
    from board.web.pages import Pages


def _bearer_gate(mcp: McpMount, people: PeopleMount | None) -> BearerGate:
    """The one gate for every bearer token the app takes: the MCP resource's and the people client's."""
    machine_paths = None if people is None else people.machine_paths
    return BearerGate(resource=mcp.resource, machine_paths=machine_paths)


def create_app(
    pages: Pages,
    database_answers: Callable[[], Awaitable[bool]],
    auth: WebAuth,
    mcp: McpMount,
    people: PeopleMount | None,
    lifespan: Lifespan | None = None,
) -> FastAPI:
    """The composition root: the app with its pages, its account, readiness and liveness paths, its MCP endpoint, and
    webauth's sign-in routes, gates and people routes, installed after the last route. `lifespan` runs while the app
    serves, with the MCP front running; `people` is none without a people client, and then no people route exists.
    Raises `StartRefusedError` naming the setting webauth refuses."""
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
