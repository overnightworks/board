from http import HTTPStatus
from typing import TYPE_CHECKING

from fastapi.responses import JSONResponse

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

HEALTH_PATH = "/health"


def serve_health(app: FastAPI, database_answers: Callable[[], bool]) -> None:
    """Adds the readiness path: public, and 503 while the database cannot serve."""

    def health() -> JSONResponse:
        if not database_answers():
            return JSONResponse({"status": "unavailable"}, status_code=HTTPStatus.SERVICE_UNAVAILABLE)
        return JSONResponse({"status": "ok"})

    # A client that adds a slash or probes with HEAD gets the answer too, not a redirect or a 405.
    for path in (HEALTH_PATH, HEALTH_PATH + "/"):
        app.add_api_route(path, health, methods=["GET", "HEAD"], include_in_schema=False)
