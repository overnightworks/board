"""The signed-in page's shell in Chromium, in each language: its column at each standard width, the views' navigation
and the account's place, the account row's address, and the words of a read that failed. One person signs in once, and
both languages reuse that session."""

from typing import TYPE_CHECKING, Protocol

import pytest
from design.testing import STANDARD_SIZES
from playwright.sync_api import expect

from board.web.account import ACCOUNT_PATH
from board.web.words import text
from tests.support.calling import a_person_leaves
from tests.support.issuer_in_browser import FRAME_MILLISECONDS, answering, become, paused_clock

if TYPE_CHECKING:
    from collections.abc import Iterator

    from design.testing import Size
    from playwright.sync_api import BrowserContext, Page

    from board.web.words import Key, Language
    from tests.support.issuer_in_browser import PersonAtTheIssuer, RunningBoard, SignedInSessions
    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.e2e

PHONE, DESKTOP = STANDARD_SIZES


class DevToolsSession(Protocol):
    """The part of Playwright's DevTools session a test calls, whose own signature leaves the parameters untyped."""

    def send(self, method: str, params: dict[str, object]) -> object: ...


def set_data_saving(browser_tools: DevToolsSession, *, saves_data: bool) -> None:
    """Puts the page of the session into the browser's data saving, or out of it."""
    browser_tools.send("Emulation.setDataSaverOverride", {"dataSaverEnabled": saves_data})


@pytest.fixture(scope="module")
def signed_in_context(sessions: SignedInSessions, language: Language) -> Iterator[BrowserContext]:
    with sessions.context("subject-signed-in-page", language) as context:
        yield context


@pytest.mark.parametrize(
    ("size", "rail_beside_the_column"),
    [
        pytest.param(DESKTOP, True, id="left-rail-beside-the-column"),
        pytest.param(PHONE, False, id="top-bar-above-the-column"),
    ],
)
def test_the_column_has_the_width_the_page_leaves_it_and_the_page_does_not_scroll_sideways(
    home: Page, size: Size, rail_beside_the_column: bool
) -> None:
    home.set_viewport_size(size)
    main = home.get_by_role("main").bounding_box()
    rail = home.get_by_role("complementary").bounding_box()
    assert main is not None
    assert rail is not None
    assert home.evaluate("document.documentElement.scrollWidth") <= size["width"]
    if rail_beside_the_column:
        assert main["x"] >= rail["x"] + rail["width"]
    else:
        assert (main["x"], main["width"]) == (0, size["width"])
        assert main["y"] >= rail["y"] + rail["height"]


VIEWS = pytest.mark.parametrize(
    ("address", "current", "other"),
    [
        pytest.param("/", "decisions.title", "agents.title", id="decisions"),
        pytest.param("/agents", "agents.title", "decisions.title", id="agents"),
    ],
)


@VIEWS
def test_the_views_navigation_marks_the_shown_view_current_and_the_account_stands_apart_at_the_foot(
    home: Page, board: RunningBoard, language: Language, address: str, current: Key, other: Key
) -> None:
    home.set_viewport_size(DESKTOP)
    home.goto(f"{board.origin}{address}")
    views = home.get_by_role("navigation", name=text(language, "nav.views"))
    account = home.get_by_role("button", name="anna")

    expect(views.get_by_role("link")).to_have_text([text(language, "agents.title"), text(language, "decisions.title")])
    expect(views.get_by_role("link", name=text(language, current))).to_have_attribute("aria-current", "page")
    expect(views.get_by_role("link", name=text(language, other))).not_to_have_attribute("aria-current", "page")
    rail, views_box, account_box = (box.bounding_box() for box in (home.get_by_role("complementary"), views, account))
    assert rail is not None
    assert views_box is not None
    assert account_box is not None
    assert views_box["y"] + views_box["height"] < account_box["y"]
    assert account_box["y"] + account_box["height"] <= rail["y"] + rail["height"]


def test_a_view_is_left_for_the_other_by_its_entry(home: Page, board: RunningBoard, language: Language) -> None:
    views = home.get_by_role("navigation", name=text(language, "nav.views"))

    views.get_by_role("link", name=text(language, "agents.title")).click()
    expect(home.get_by_role("heading", level=1)).to_have_text(text(language, "agents.title"))
    assert home.url == f"{board.origin}/agents"

    views.get_by_role("link", name=text(language, "decisions.title")).click()
    expect(home.get_by_role("heading", level=1)).to_have_text(text(language, "decisions.title"))


@pytest.mark.parametrize("saves_data", [pytest.param(False, id="as-ever"), pytest.param(True, id="saving-data")])
@pytest.mark.parametrize(
    ("address", "entry", "target"),
    [
        pytest.param("/", "agents.title", "/agents", id="to-agents"),
        pytest.param("/agents", "decisions.title", "/", id="to-decisions"),
    ],
)
def test_a_switch_of_view_after_the_session_ended_goes_to_sign_in_and_back_to_the_view_asked_for(
    context: BrowserContext,
    board: RunningBoard,
    board_database: ScratchDatabase,
    person: PersonAtTheIssuer,
    address: str,
    entry: Key,
    target: str,
    saves_data: bool,
) -> None:
    page = context.new_page()
    set_data_saving(context.new_cdp_session(page), saves_data=saves_data)
    page.goto(f"{board.origin}{address}")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    page.wait_for_load_state("networkidle")
    signed_in = len(person.authorization_urls)
    a_person_leaves(board_database, person.subject)

    page.get_by_role("link", name=text("en", entry)).click()

    expect(page.get_by_role("heading", level=1)).to_have_text(text("en", entry))
    expect(page.get_by_role("alert")).to_have_count(0)
    assert page.url == f"{board.origin}{target}"
    assert len(person.authorization_urls) == signed_in + 1


@pytest.mark.parametrize(
    ("address", "current", "status", "loaded", "error_words"),
    [
        pytest.param("/", "decisions.title", 500, "decisions.gap", "error.read", id="decisions-an-error"),
        pytest.param("/agents", "agents.title", 500, "agents.none", "agents.unread", id="agents-an-error"),
        pytest.param(
            "/agents", "agents.title", 409, "agents.none", "agents.unread", id="agents-a-refusal-to-try-again"
        ),
    ],
)
def test_a_failed_read_of_the_view_keeps_the_rail_and_the_next_visible_read_brings_the_view_back(
    home: Page,
    board: RunningBoard,
    language: Language,
    address: str,
    current: Key,
    status: int,
    loaded: Key,
    error_words: Key,
) -> None:
    home.goto(f"{board.origin}{address}")
    view = home.get_by_text(text(language, loaded))
    expect(view).to_be_visible()
    home.route("**/api/**", answering(status, "try-again"))

    become(home, "visible")

    expect(home.get_by_role("alert")).to_have_text(text(language, error_words))
    expect(home.get_by_role("heading", level=1)).to_have_text(text(language, current))
    expect(home.get_by_role("navigation", name=text(language, "nav.views"))).to_be_visible()
    expect(home.get_by_role("button", name="anna")).to_be_visible()
    expect(view).to_have_count(0)

    home.unroute("**/api/**")
    become(home, "visible")

    expect(view).to_be_visible()
    expect(home.get_by_role("alert")).to_have_count(0)


@pytest.mark.parametrize(
    "opened", [pytest.param("/", id="opened-directly"), pytest.param("/agents", id="switched-to-from-agents")]
)
def test_the_decisions_view_reads_nothing_by_the_clock(
    sessions: SignedInSessions, board: RunningBoard, language: Language, opened: str
) -> None:
    # A clock stands for its whole context, so this test has one of its own.
    with sessions.context("subject-signed-in-page", language) as context:
        page = context.new_page()
        paused_clock(page)
        page.goto(f"{board.origin}{opened}")
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        page.wait_for_load_state("networkidle")
        if opened != "/":
            page.get_by_role("link", name=text(language, "decisions.title")).click()
            page.clock.fast_forward(FRAME_MILLISECONDS)
            expect(page.get_by_role("heading", level=1)).to_have_text(text(language, "decisions.title"))
            page.wait_for_load_state("networkidle")
        asked: list[str] = []
        page.on("request", lambda request: asked.append(request.url))

        page.clock.fast_forward(60_000)
        page.evaluate("() => fetch('/health').then(answer => answer.text())")

        assert asked == [f"{board.origin}/health"]


def test_on_a_phone_the_two_views_share_the_tab_bar_at_the_foot_equally_and_the_account_is_in_the_top_bar(
    home: Page, language: Language
) -> None:
    home.set_viewport_size(PHONE)
    navigation = home.get_by_role("navigation", name=text(language, "nav.views"))
    views = navigation.bounding_box()
    widths = [entry.bounding_box() for entry in navigation.get_by_role("link").all()]
    account = home.get_by_role("button", name="anna").bounding_box()
    top_bar = home.get_by_role("complementary").bounding_box()
    assert views is not None
    assert account is not None
    assert top_bar is not None
    assert views["y"] + views["height"] == PHONE["height"]
    first, second = (round(box["width"]) for box in widths if box is not None)
    assert first == second
    assert account["y"] + account["height"] <= top_bar["y"] + top_bar["height"]


def test_the_account_row_opens_the_realms_account_console(home: Page, board: RunningBoard) -> None:
    home.get_by_role("button", name="anna").click()

    expect(home.get_by_role("link", name="anna")).to_have_attribute("href", f"{board.issuer_url}/account")


def test_escape_closes_the_account_menu_and_puts_the_focus_back_on_the_account_button(home: Page) -> None:
    account = home.get_by_role("button", name="anna")
    account.focus()
    home.keyboard.press("Enter")
    console = home.get_by_role("link", name="anna")
    expect(console).to_be_visible()
    home.keyboard.press("Shift+Tab")
    expect(home.locator(".popover :focus")).to_have_count(1)

    home.keyboard.press("Escape")

    expect(console).to_have_count(0)
    expect(account).to_be_focused()


def test_escape_with_the_account_menu_closed_leaves_the_focus_where_it_is(home: Page, language: Language) -> None:
    entry = home.get_by_role("link", name=text(language, "agents.title"))
    entry.focus()

    home.keyboard.press("Escape")

    expect(entry).to_be_focused()


def test_a_failed_read_of_the_account_shows_the_catalogs_words(home: Page, language: Language) -> None:
    home.route(f"**{ACCOUNT_PATH}", answering(500))
    home.reload()

    expect(home.get_by_role("alert")).to_have_text(text(language, "error.read"))
