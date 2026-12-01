from http import HTTPStatus
from typing import TYPE_CHECKING

from fastapi.responses import JSONResponse

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

HEALTH_PATH = "/health"


def serve_health(app: FastAPI, database_answers: Callable[[], bool]) -> None:
    """Adds the readiness path: public, and 503 while the database cannot serve."""

    @app.get(HEALTH_PATH, include_in_schema=False)
    def health() -> JSONResponse:
        if not database_answers():
            return JSONResponse({"status": "unavailable"}, status_code=HTTPStatus.SERVICE_UNAVAILABLE)
        return JSONResponse({"status": "ok"})
