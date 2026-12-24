"""platform's people-sharing on loopback: the list Board's reader fetches, which a test changes while Board reads it."""

import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import uvicorn
from agents.sharing import SHARING_LIST_MARGIN
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket, serving
from tests.support.sign_in import ISSUER_URL

if TYPE_CHECKING:
    from collections.abc import Generator

    from starlette.requests import Request

LIST_PATH = "/sharing.json"


@dataclass
class PeopleSharing:
    """What the service at `url` answers each fetch: `status`, and with a 200 the list of `issuer` that says yes for the
    accounts `yes` and is valid for the whole margin from the service's time, which is `ahead` of the real one. It
    answers 503 until the test serves a list, and counts its `answers`."""

    url: str
    status: HTTPStatus = HTTPStatus.SERVICE_UNAVAILABLE
    issuer: str = ISSUER_URL
    yes: tuple[str, ...] = ()
    ahead: timedelta = timedelta(0)
    answers: int = 0

    def serve(self, *yes: str) -> None:
        """Serves the list on which the accounts `yes` said yes."""
        self.yes = yes
        self.status = HTTPStatus.OK

    async def answer(self, _request: Request) -> Response:
        self.answers += 1
        if self.status is not HTTPStatus.OK:
            return Response(status_code=self.status)
        served = {
            "version": 1,
            "issuer": self.issuer,
            "valid_until": (datetime.now(UTC) + self.ahead + SHARING_LIST_MARGIN).isoformat(),
            "agents": list(self.yes),
            "public": [],
            "agent_accounts": [],
        }
        return Response(json.dumps(served), media_type="application/json")


@contextmanager
def serving_sharing_list() -> Generator[PeopleSharing]:
    """The service on a free loopback port while the block runs."""
    with bound_loopback_socket() as listener:
        sharing = PeopleSharing(f"http://{LOOPBACK_HOST}:{listener.getsockname()[1]}{LIST_PATH}")
        app = Starlette(routes=[Route(LIST_PATH, sharing.answer)])
        with serving(uvicorn.Config(app, log_config=None), listener):
            yield sharing
