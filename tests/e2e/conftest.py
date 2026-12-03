import threading
import time
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import uuid4

import logline.testing
import pytest
import uvicorn
from webauth.config import installed_web_auth_config

from board.host.main import main, server_config
from tests.support.issuer_in_browser import PersonAtTheIssuer, issuer_pages, serving_over_https
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket
from tests.support.scratch_database import scratch_database
from tests.support.sign_in import REALM_PATH, fake_issuer, issuer_arguments, new_secret, sign_in_environment

if TYPE_CHECKING:
    import socket
    from collections.abc import Iterator, Mapping

    from fastapi import FastAPI
    from playwright.sync_api import APIRequestContext, Browser, BrowserContext, Playwright
    from webauth_testing import FakeIssuer

READINESS_POLL_INTERVAL_SECONDS = 0.1
READINESS_DEADLINE_SECONDS = 20
SERVER_STOP_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class RunningBoard:
    """A Board that `board serve` composed over a migrated database, reached at `origin`."""

    origin: str
    issuer: FakeIssuer
    person: PersonAtTheIssuer
    session_cookie_name: str


class ServerThread(threading.Thread):
    """`main(["serve"])` on a thread of its own, with a server that records the app and stops when asked."""

    def __init__(self, listener: socket.socket, issuer: FakeIssuer) -> None:
        super().__init__(daemon=True)
        self._listener = listener
        self._issuer = issuer
        self.app: FastAPI | None = None
        self.server: uvicorn.Server | None = None
        self.failure: BaseException | None = None

    def run(self) -> None:
        port = self._listener.getsockname()[1]
        try:
            main(
                ["serve", "--host", LOOPBACK_HOST, "--port", str(port)],
                run_server=self._run_server,
                **issuer_arguments(self._issuer),
            )
        except BaseException as failure:
            self.failure = failure

    def _run_server(self, app: FastAPI, *, host: str, port: int) -> None:
        self.app = app
        self.server = uvicorn.Server(server_config(app, host=host, port=port))
        self.server.run(sockets=[self._listener])

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
        self.join(timeout=SERVER_STOP_TIMEOUT_SECONDS)


def wait_until_served(thread: ServerThread, origin_address: str) -> None:
    deadline = time.monotonic() + READINESS_DEADLINE_SECONDS
    while True:
        if not thread.is_alive():
            pytest.fail(f"board serve ended before it served: {thread.failure!r}")
        try:
            with urllib.request.urlopen(f"{origin_address}/health/live", timeout=1):  # noqa: S310 - a loopback http address
                return
        except OSError:
            if time.monotonic() > deadline:
                pytest.fail(f"board serve did not serve within {READINESS_DEADLINE_SECONDS} seconds")
            time.sleep(READINESS_POLL_INTERVAL_SECONDS)


def started_board(
    environment: Mapping[str, str], listener: socket.socket, issuer: FakeIssuer, address: str
) -> ServerThread:
    """`board migrate` and `board serve` over `environment`, which they read only while they compose the app: it stays
    set for no longer."""
    with pytest.MonkeyPatch.context() as patched:
        for name, value in environment.items():
            patched.setenv(name, value)
        main(["migrate"])
        thread = ServerThread(listener, issuer)
        thread.start()
        try:
            wait_until_served(thread, address)
        except BaseException:
            thread.stop()
            raise
    return thread


@pytest.fixture(scope="session")
def board(worker_id: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[RunningBoard]:
    """Board composed as `board serve` composes it, in this process on a free loopback port over a database that
    `board migrate` brought to head, its page built by `make frontend`, and a fake issuer in place of the realm whose
    browser-facing pages run over https on a port of their own.

    The origin is `http://localhost:<port>`: Chromium treats it as secure, so the session cookie keeps its `Secure`
    attribute without a certificate.
    """
    directory = tmp_path_factory.mktemp("board")
    with (
        bound_loopback_socket() as listener,
        bound_loopback_socket() as issuer_listener,
        logline.testing.configured("board"),
    ):
        port, issuer_port = listener.getsockname()[1], issuer_listener.getsockname()[1]
        origin = f"http://localhost:{port}"
        issuer_url = f"https://localhost:{issuer_port}{REALM_PATH}"
        client_secret = new_secret()
        issuer = fake_issuer(client_secret, issuer_url)
        person = PersonAtTheIssuer(subject="no-one-yet")
        with (
            scratch_database(worker_id, directory) as database,
            serving_over_https(issuer_pages(issuer, origin, person), issuer_listener, directory),
        ):
            environment = {**database.environment, **sign_in_environment(directory, client_secret, origin, issuer_url)}
            thread = started_board(environment, listener, issuer, f"http://{LOOPBACK_HOST}:{port}")
            try:
                assert thread.app is not None
                yield RunningBoard(origin, issuer, person, installed_web_auth_config(thread.app).session_cookie_name)
            finally:
                thread.stop()
    assert thread.failure is None or isinstance(thread.failure, SystemExit)


@pytest.fixture
def board_address(board: RunningBoard) -> str:
    return board.origin


@pytest.fixture
def person(board: RunningBoard) -> PersonAtTheIssuer:
    """The person who signs in in this test's browser: a member of the login group, until the test says otherwise."""
    board.person.start_over(f"subject-{uuid4().hex}")
    return board.person


@pytest.fixture
def browser_language() -> str:
    """The language of the browser; a test that depends on it parametrizes this name."""
    return "en"


@pytest.fixture
def context(browser: Browser, browser_language: str, person: PersonAtTheIssuer) -> Iterator[BrowserContext]:
    # The issuer's pages answer over a certificate the test made.
    with browser.new_context(locale=browser_language, ignore_https_errors=True) as context:
        yield context


@pytest.fixture
def issuer_call(playwright: Playwright) -> Iterator[APIRequestContext]:
    """The issuer's own calls to Board, which carry none of a browser's cookies."""
    call = playwright.request.new_context()
    yield call
    call.dispose()
