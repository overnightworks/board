from typing import TYPE_CHECKING

from fastapi import FastAPI
from webauth.middleware import BearerGate

from board.web.account import serve_account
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
    webauth's sign-in routes and gates, installed after the last route, then the people routes. `lifespan` runs while
    the app serves, with the MCP front running; `people` is none without a people client."""
    # The pages are the whole surface; no schema or documentation routes.
    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=mcp.serving_while(lifespan),
    )
    serve_pages(app, pages)
    serve_health(app, database_answers, mcp.alive)
    serve_account(app)
    mcp.add_route(app)
    auth.install(app, bearer=_bearer_gate(mcp, people))
    if people is not None:
        people.install(app)
    return app
