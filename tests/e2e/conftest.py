import threading
from typing import TYPE_CHECKING
from uuid import uuid4

import logline.testing
import pytest
from playwright.sync_api import expect
from webauth.config import installed_web_auth_config

from board.config.settings import setting_name
from board.host.main import main, server_config
from board.web.words import LANGUAGES
from tests.support.issuer_in_browser import (
    PersonAtTheIssuer,
    RunningBoard,
    SignedInSessions,
    browser_context,
    issuer_pages,
    serving_over_https,
)
from tests.support.loopback import (
    LOOPBACK_HOST,
    SERVER_START_DEADLINE_SECONDS,
    SERVER_STOP_TIMEOUT_SECONDS,
    SignalingServer,
    bound_loopback_socket,
)
from tests.support.scratch_database import scratch_database
from tests.support.sign_in import REALM_PATH, fake_issuer, new_secret, outside_arguments, serve_environment

if TYPE_CHECKING:
    import socket
    from collections.abc import Iterator, Mapping

    from fastapi import FastAPI
    from playwright.sync_api import APIRequestContext, Browser, BrowserContext, Page, Playwright
    from webauth.testing import FakeIssuer

    from board.web.words import Language
    from tests.support.scratch_database import ScratchDatabase


class ServerThread(threading.Thread):
    """`main(["serve"])` on a thread of its own, with a server that records the app and stops when asked."""

    def __init__(self, listener: socket.socket, issuer: FakeIssuer) -> None:
        super().__init__(daemon=True)
        self._listener = listener
        self._issuer = issuer
        self.app: FastAPI | None = None
        self.server: SignalingServer | None = None
        self.settled = threading.Event()
        self.failure: BaseException | None = None

    def run(self) -> None:
        port = self._listener.getsockname()[1]
        try:
            main(
                ["serve", "--host", LOOPBACK_HOST, "--port", str(port)],
                run_server=self._run_server,
                **outside_arguments(self._issuer),
            )
        except BaseException as failure:
            self.failure = failure
        finally:
            self.settled.set()

    def _run_server(self, app: FastAPI, *, host: str, port: int) -> None:
        self.app = app
        self.server = SignalingServer(server_config(app, host=host, port=port), self.settled)
        self.server.run(sockets=[self._listener])

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
        self.join(timeout=SERVER_STOP_TIMEOUT_SECONDS)


def wait_until_served(thread: ServerThread) -> None:
    thread.settled.wait(SERVER_START_DEADLINE_SECONDS)
    if thread.server is None or not thread.server.started:
        pytest.fail(f"board serve did not serve within {SERVER_START_DEADLINE_SECONDS} seconds: {thread.failure!r}")


def started_board(environment: Mapping[str, str], listener: socket.socket, issuer: FakeIssuer) -> ServerThread:
    """`board migrate` and `board serve` over `environment`, which they read only while they compose the app: it stays
    set for no longer."""
    with pytest.MonkeyPatch.context() as patched:
        for name, value in environment.items():
            patched.setenv(name, value)
        main(["migrate"])
        thread = ServerThread(listener, issuer)
        thread.start()
        try:
            wait_until_served(thread)
        except BaseException:
            thread.stop()
            raise
    return thread


@pytest.fixture(scope="session")
def board_database(worker_id: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[ScratchDatabase]:
    """The empty database `board` brings to head and serves over; a test seeds what Board holds through it."""
    with scratch_database(worker_id, tmp_path_factory.mktemp("board-database")) as database:
        yield database


@pytest.fixture(scope="session")
def board(board_database: ScratchDatabase, tmp_path_factory: pytest.TempPathFactory) -> Iterator[RunningBoard]:
    """Board composed as `board serve` composes it, in this process on a free loopback port over a database that
    `board migrate` brought to head, its page built by `make frontend`, and a fake issuer in place of the realm whose
    browser-facing pages run over https on a port of their own. It trusts loopback as its front, so each context names
    its own client address and holds its own sign-in budget.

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
        with serving_over_https(issuer_pages(issuer, issuer_url, origin, person), issuer_listener, directory):
            environment = {
                **board_database.environment,
                **serve_environment(directory, client_secret, origin, issuer_url),
                setting_name("trusted_proxies"): LOOPBACK_HOST,
            }
            thread = started_board(environment, listener, issuer)
            try:
                assert thread.app is not None
                session_cookie_name = installed_web_auth_config(thread.app).session_cookie_name
                yield RunningBoard(origin, issuer_url, issuer, person, session_cookie_name)
            finally:
                thread.stop()
    assert thread.failure is None or (isinstance(thread.failure, SystemExit) and thread.failure.code in (None, 0))


@pytest.fixture(scope="module", params=LANGUAGES)
def language(request: pytest.FixtureRequest) -> Language:
    """The language a module of signed-in tests runs in; `sessions` signs a person in once, whatever the language."""
    return request.param


@pytest.fixture
def home(signed_in_context: BrowserContext, board: RunningBoard) -> Iterator[Page]:
    """The home page, open in the module's `signed_in_context`."""
    page = signed_in_context.new_page()
    page.goto(board.origin)
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    yield page
    page.close()


@pytest.fixture(scope="module")
def sessions(browser: Browser, board: RunningBoard) -> SignedInSessions:
    """The people the served board has signed in for this module, each once."""
    return SignedInSessions(browser, board)


@pytest.fixture
def viewer_context(sessions: SignedInSessions, browser_language: str) -> Iterator[BrowserContext]:
    """A context in the browser's language, signed in as a member who holds no card."""
    with sessions.context("subject-viewer", browser_language) as context:
        yield context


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
    with browser_context(browser, browser_language) as context:
        yield context


@pytest.fixture
def issuer_call(playwright: Playwright) -> Iterator[APIRequestContext]:
    """The issuer's own calls to Board, which carry none of a browser's cookies."""
    call = playwright.request.new_context()
    yield call
    call.dispose()
