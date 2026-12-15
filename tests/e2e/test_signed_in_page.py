"""The signed-in page's shell in Chromium, in each language: its column at each standard width, the views' navigation
and the account's place, the account row's address, and the words of a read that failed. One sign-in per language
serves the module: Board spends a budget on each sign-in."""

from typing import TYPE_CHECKING

import pytest
from design.testing import STANDARD_SIZES
from playwright.sync_api import expect

from board.web.account import ACCOUNT_PATH
from board.web.words import LANGUAGES, text

if TYPE_CHECKING:
    from collections.abc import Iterator

    from design.testing import Size
    from playwright.sync_api import Browser, BrowserContext, Page, Route

    from board.web.words import Language
    from tests.support.issuer_in_browser import RunningBoard

pytestmark = pytest.mark.e2e

PHONE, DESKTOP = STANDARD_SIZES


@pytest.fixture(scope="module", params=LANGUAGES)
def language(request: pytest.FixtureRequest) -> Language:
    return request.param


@pytest.fixture(scope="module")
def signed_in_context(browser: Browser, board: RunningBoard, language: Language) -> Iterator[BrowserContext]:
    board.person.start_over("subject-signed-in-page")
    with browser.new_context(locale=language, ignore_https_errors=True) as context:
        page = context.new_page()
        page.goto(board.origin)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        page.close()
        yield context


@pytest.fixture
def page(signed_in_context: BrowserContext, board: RunningBoard) -> Iterator[Page]:
    page = signed_in_context.new_page()
    page.goto(board.origin)
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    yield page
    page.close()


@pytest.mark.parametrize(
    ("size", "rail_beside_the_column"),
    [
        pytest.param(DESKTOP, True, id="left-rail-beside-the-column"),
        pytest.param(PHONE, False, id="top-bar-above-the-column"),
    ],
)
def test_the_column_has_the_width_the_page_leaves_it_and_the_page_does_not_scroll_sideways(
    page: Page, size: Size, rail_beside_the_column: bool
) -> None:
    page.set_viewport_size(size)
    main = page.get_by_role("main").bounding_box()
    rail = page.get_by_role("complementary").bounding_box()
    assert main is not None
    assert rail is not None
    assert page.evaluate("document.documentElement.scrollWidth") <= size["width"]
    if rail_beside_the_column:
        assert main["x"] >= rail["x"] + rail["width"]
    else:
        assert (main["x"], main["width"]) == (0, size["width"])
        assert main["y"] >= rail["y"] + rail["height"]


def test_the_views_navigation_holds_the_current_decisions_entry_and_the_account_stands_apart_at_the_foot(
    page: Page, language: Language
) -> None:
    views = page.get_by_role("navigation", name=text(language, "nav.views"))
    entry = views.get_by_role("link", name=text(language, "decisions.title"))
    account = page.get_by_role("button", name="anna")

    page.set_viewport_size(DESKTOP)
    expect(entry).to_have_attribute("aria-current", "page")
    rail, views_box, account_box = (box.bounding_box() for box in (page.get_by_role("complementary"), views, account))
    assert rail is not None
    assert views_box is not None
    assert account_box is not None
    assert views_box["y"] + views_box["height"] < account_box["y"]
    assert account_box["y"] + account_box["height"] <= rail["y"] + rail["height"]


def test_the_views_navigation_is_the_tab_bar_at_the_foot_of_a_phone_and_the_account_is_in_its_top_bar(
    page: Page, language: Language
) -> None:
    page.set_viewport_size(PHONE)
    views = page.get_by_role("navigation", name=text(language, "nav.views")).bounding_box()
    account = page.get_by_role("button", name="anna").bounding_box()
    top_bar = page.get_by_role("complementary").bounding_box()
    assert views is not None
    assert account is not None
    assert top_bar is not None
    assert views["y"] + views["height"] == PHONE["height"]
    assert account["y"] + account["height"] <= top_bar["y"] + top_bar["height"]


def test_the_account_row_opens_the_realms_account_console(page: Page, board: RunningBoard) -> None:
    page.get_by_role("button", name="anna").click()

    expect(page.get_by_role("link", name="anna")).to_have_attribute("href", f"{board.issuer_url}/account")


def test_a_failed_read_of_the_account_shows_the_catalogs_words(page: Page, language: Language) -> None:
    def fail(route: Route) -> None:
        route.fulfill(status=500)

    page.route(f"**{ACCOUNT_PATH}", fail)
    page.reload()

    expect(page.get_by_role("alert")).to_have_text(text(language, "error.read"))
