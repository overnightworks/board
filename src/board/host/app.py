from typing import TYPE_CHECKING

from fastapi import FastAPI

from board.web.account import serve_account
from board.web.health import serve_health
from board.web.pages import serve_pages

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from webauth.web_auth import WebAuth

    from board.host.mcp import McpMount
    from board.host.session_sweep import Lifespan
    from board.web.pages import Pages


def create_app(
    pages: Pages,
    database_answers: Callable[[], Awaitable[bool]],
    auth: WebAuth,
    mcp: McpMount | None,
    lifespan: Lifespan | None = None,
) -> FastAPI:
    """The composition root: the app with its pages, its account and readiness paths, its MCP endpoint, and webauth's
    sign-in routes and gates, installed after the last route. `lifespan` runs while the app serves, with the MCP front
    running; `mcp` is none for a local run over plain http."""
    # The pages are the whole surface; no schema or documentation routes.
    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan if mcp is None else mcp.serving_while(lifespan),
    )
    serve_pages(app, pages)
    serve_health(app, database_answers)
    serve_account(app)
    if mcp is not None:
        mcp.add_route(app)
    auth.install(app, bearer=None if mcp is None else mcp.bearer)
    return app
