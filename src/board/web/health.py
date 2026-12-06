from http import HTTPStatus
from typing import TYPE_CHECKING

from anyio.lowlevel import checkpoint
from fastapi.responses import JSONResponse

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi import FastAPI

HEALTH_PATH = "/health"
LIVE_PATH = "/health/live"


def _with_and_without_slash(path: str) -> tuple[str, str]:
    return path, path + "/"


# Every address the two probes answer at, which the session gate and the rate limit leave out.
HEALTH_PATHS = frozenset(path for base_path in (HEALTH_PATH, LIVE_PATH) for path in _with_and_without_slash(base_path))


def serve_health(
    app: FastAPI, database_answers: Callable[[], Awaitable[bool]], front_alive: Callable[[], bool]
) -> None:
    """Adds the readiness and the liveness path, both public. Readiness is 503 while the database cannot serve; its
    handler awaits the check on the event loop, so a database that stalls holds no thread of the pool that answers the
    page. Liveness is 200 whenever the process answers and the front is alive, 503 once `front_alive` says it is not,
    and checks nothing else, so an outage of the database or of Redis never restarts the pod."""

    async def health() -> JSONResponse:
        if not await database_answers():
            return JSONResponse({"status": "unavailable"}, status_code=HTTPStatus.SERVICE_UNAVAILABLE)
        return JSONResponse({"status": "ok"})

    # A liveness answer must not wait for a thread of the pool, so the handler is async and only yields to the loop.
    async def live() -> JSONResponse:
        await checkpoint()
        if not front_alive():
            return JSONResponse({"status": "dead"}, status_code=HTTPStatus.SERVICE_UNAVAILABLE)
        return JSONResponse({"status": "ok"})

    # A client that adds a slash or probes with HEAD gets the answer too, not a redirect or a 405.
    for base_path, handler in ((HEALTH_PATH, health), (LIVE_PATH, live)):
        for path in _with_and_without_slash(base_path):
            app.add_api_route(path, handler, methods=["GET", "HEAD"], include_in_schema=False)
