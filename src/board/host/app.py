from typing import TYPE_CHECKING

from fastapi import FastAPI
from logline import RequestLineMiddleware

from board.web.pages import serve_pages

if TYPE_CHECKING:
    from board.web.page_build import PageBuild


def create_app(page_build: PageBuild) -> FastAPI:
    """The composition root: the app with its one page."""
    # The page is the whole surface; no schema or documentation routes.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    serve_pages(app, page_build)
    app.add_middleware(RequestLineMiddleware)
    return app
