from typing import TYPE_CHECKING

from fastapi import FastAPI
from logline import RequestLineMiddleware

from board.web.health import serve_health
from board.web.pages import serve_pages

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from board.web.pages import Pages


def create_app(pages: Pages, database_answers: Callable[[], Awaitable[bool]]) -> FastAPI:
    """The composition root: the app with its pages and its readiness path."""
    # The pages are the whole surface; no schema or documentation routes.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    serve_pages(app, pages)
    serve_health(app, database_answers)
    app.add_middleware(RequestLineMiddleware)
    return app
