"""Agents' scenarios for a keeping call, run against Board's own `/mcp` composed by `board serve` over a migrated
database: the agent keeps a card through a real accept and ask, and the people erase of the opener, the bystander and
the agent's account each deletes it. The owner of the agent holds a live session and is never erased, so the seat that
names it stays. The opener is not the owner: the scenarios expect every holder that is not erased to count what it
counted before the keep, which cannot hold for an owner, whose own erase ends her agent's stay and whose admission to
that stay goes with the agent's erase."""

import queue
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, override

import pytest
from agents.calling import BookEntry
from agents.conformance import Erased, KeepHost, KeepScenarios, ToolCall, open_portal_session
from agents.turn import Principal
from anyio.from_thread import start_blocking_portal
from fastapi.testclient import TestClient
from pydantic import SecretStr

from board.config.settings import REALM_PREFIX, setting_name
from board.web.centre import CENTRE
from tests.support.calling import a_list_of, an_invitation_by, put_in_the_book
from tests.support.card import ask_arguments
from tests.support.mcp import AGENT_OWNER, AGENT_SUBJECT, resource_token
from tests.support.people import PEOPLE_CLIENT_ID, erase, people_token, seed_account
from tests.support.serve import serve_and_run
from tests.support.sign_in import ISSUER_URL, PUBLIC_ORIGIN
from tests.support.waiting import WAIT_SECONDS

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from agents.member import PlaceRef
    from anyio.from_thread import BlockingPortal
    from fastapi import FastAPI
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

OPENER = "opener-anna"
BYSTANDER = "bystander-berta"
AN_HOUR = timedelta(hours=1)
WAKE_WITHIN_SECONDS = 10
PEOPLE_CLIENT_SETTING = setting_name("people_client_id", REALM_PREFIX)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


@contextmanager
def served_app(build_directory: Path, issuer: FakeIssuer, **outside: Any) -> Generator[FastAPI]:
    """The app `board serve` composes over the environment, alive while the block runs: the serve runs on a thread of
    its own, which hands the app over and keeps its engine until the block ends. `outside` replaces what `main` takes
    from outside the process."""
    handed: queue.Queue[FastAPI | BaseException] = queue.Queue()
    release = threading.Event()

    def hold(app: FastAPI) -> None:
        handed.put(app)
        release.wait()

    def serve() -> None:
        try:
            serve_and_run(build_directory, issuer, hold, **outside)
        except BaseException as failure:
            handed.put(failure)

    thread = threading.Thread(target=serve)
    thread.start()
    try:
        app = handed.get(timeout=WAIT_SECONDS)
        if isinstance(app, BaseException):
            raise app
        yield app
    finally:
        release.set()
        thread.join(WAIT_SECONDS)


class BoardKeepHost(KeepHost):
    """Board as a keeping host: the app's own portal, its agent account's token, a place seated through an invitation in
    the book and the agent's real accept, and the people erase through the route the app mounts."""

    def __init__(
        self, app: FastAPI, portal: BlockingPortal, issuer: FakeIssuer, mcp_url: str, database: ScratchDatabase
    ) -> None:
        self._app = app
        self._portal = portal
        self._issuer = issuer
        self._url = mcp_url
        self._people = TestClient(app, base_url=PUBLIC_ORIGIN, follow_redirects=False)
        seed_account(database, AGENT_OWNER, sessions=1)
        seed_account(database, OPENER)
        seed_account(database, BYSTANDER)

    @property
    @override
    def app(self) -> FastAPI:
        return self._app

    @property
    @override
    def portal(self) -> BlockingPortal:
        return self._portal

    @property
    @override
    def url(self) -> str:
        return self._url

    @property
    @override
    def agent(self) -> Principal:
        return Principal(iss=ISSUER_URL, sub=AGENT_SUBJECT)

    @override
    def agent_bearer(self) -> SecretStr:
        return SecretStr(resource_token(self._issuer, self._url, AGENT_SUBJECT))

    @property
    @override
    def opener(self) -> Principal:
        return Principal(iss=ISSUER_URL, sub=OPENER)

    @override
    def bystander(self) -> Principal:
        return Principal(iss=ISSUER_URL, sub=BYSTANDER)

    @override
    def keep_call(self, place: PlaceRef) -> ToolCall:
        return ToolCall("ask", ask_arguments())

    @override
    def erase(self, person: Principal, *, dry_run: bool) -> Erased:
        answer = erase(self._people, person.sub, people_token(self._issuer), dry_run=dry_run)
        answer.raise_for_status()
        counted: dict[str, Any] = answer.json()
        return Erased(
            kinds=sum(kind["count"] for kind in counted["kinds"]),
            affects_others=sum(kind["count"] for kind in counted["affects_others"]),
        )

    @override
    def seated_place(self) -> PlaceRef:
        with open_portal_session(
            self._app, self._portal, self._url, self.agent_bearer, wake_within_seconds=WAKE_WITHIN_SECONDS
        ) as member:
            # The account of the agent exists from its admission, so the opener's invitation is put in its entry.
            put_in_the_book(BookEntry(epoch=0, invitation=an_invitation_by(OPENER, datetime.now(UTC) + AN_HOUR)))
            member.accept(CENTRE)
        return CENTRE


@pytest.fixture
def keep_host(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[KeepHost]:
    monkeypatch.setenv(PEOPLE_CLIENT_SETTING, PEOPLE_CLIENT_ID)
    with (
        served_app(build_directory, issuer, sharing_list=lambda: a_list_of(AGENT_OWNER, OPENER)) as app,
        start_blocking_portal() as portal,
        portal.wrap_async_context_manager(app.router.lifespan_context(app)),
    ):
        yield BoardKeepHost(app, portal, issuer, mcp_url, migrated_database)


class TestBoardKeeps(KeepScenarios):
    pass
