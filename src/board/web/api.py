"""Board's schema routes: the routes whose paths and answer models the frontend's wire types are generated from."""

from typing import TYPE_CHECKING

from board.web.account import serve_account

if TYPE_CHECKING:
    from fastapi import FastAPI


def serve_api(app: FastAPI) -> None:
    """Installs every route in the OpenAPI document; the composed app and the wire generator both call it."""
    serve_account(app)
