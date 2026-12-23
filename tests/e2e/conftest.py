from typing import TYPE_CHECKING
from uuid import uuid4

import logline.testing
import pytest
from playwright.sync_api import expect

from board.web.words import LANGUAGES
from tests.support.issuer_in_browser import (
    PersonAtTheIssuer,
    RunningBoard,
    SignedInSessions,
    browser_context,
)
from tests.support.scratch_database import scratch_database
from tests.support.served_board import serving_board

if TYPE_CHECKING:
    from collections.abc import Iterator

    from playwright.sync_api import APIRequestContext, Browser, BrowserContext, Page, Playwright

    from board.web.words import Language
    from tests.support.scratch_database import ScratchDatabase


@pytest.fixture(scope="session")
def board_database(worker_id: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[ScratchDatabase]:
    """The empty database `board` brings to head and serves over; a test seeds what Board holds through it."""
    with scratch_database(worker_id, tmp_path_factory.mktemp("board-database")) as database:
        yield database


@pytest.fixture(scope="session")
def board(board_database: ScratchDatabase, tmp_path_factory: pytest.TempPathFactory) -> Iterator[RunningBoard]:
    """Board serving the empty database, as `serving_board` serves it."""
    with (
        logline.testing.configured("board"),
        serving_board(board_database, tmp_path_factory.mktemp("board")) as running,
    ):
        yield running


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
