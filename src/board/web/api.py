"""Board's schema routes: the routes whose paths and answer models the frontend's wire types are generated from."""

from typing import TYPE_CHECKING

from board.web.account import serve_account
from board.web.calling import serve_calling
from board.web.decisions import serve_cards

if TYPE_CHECKING:
    from fastapi import FastAPI


# Every route of the schema answers under it, and every answer of it is private and fresh.
API_PREFIX = "/api/"


def serve_api(app: FastAPI) -> None:
    """Installs every route in the OpenAPI document; the composed app and the wire generator both call it."""
    serve_account(app)
    serve_calling(app)
    serve_cards(app)
