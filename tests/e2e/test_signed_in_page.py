"""The signed-in page's shell in Chromium: its column at each width, the account row's address, and the words of a read
that failed."""

from typing import TYPE_CHECKING

import pytest
from design.testing import STANDARD_SIZES
from playwright.sync_api import expect

from board.web.account import ACCOUNT_PATH
from board.web.words import LANGUAGES, text

if TYPE_CHECKING:
    from design.testing import Size
    from playwright.sync_api import BrowserContext, Page, Route

    from board.web.words import Language
    from tests.support.issuer_in_browser import RunningBoard

pytestmark = pytest.mark.e2e

in_each_language = pytest.mark.parametrize("browser_language", LANGUAGES)


def signed_in_page(context: BrowserContext, board: RunningBoard) -> Page:
    page = context.new_page()
    page.goto(board.origin)
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    return page


@in_each_language
@pytest.mark.parametrize("size", STANDARD_SIZES, ids=lambda size: f"{size['width']}x{size['height']}")
def test_the_column_has_the_width_the_page_leaves_it_and_the_page_does_not_scroll_sideways(
    context: BrowserContext, board: RunningBoard, size: Size
) -> None:
    page = signed_in_page(context, board)
    page.set_viewport_size(size)

    main = page.get_by_role("main").bounding_box()
    rail = page.get_by_role("navigation").bounding_box()

    assert main is not None
    assert rail is not None
    assert page.evaluate("document.documentElement.scrollWidth") <= size["width"]
    if size["width"] > 820:
        assert main["x"] >= rail["x"] + rail["width"]
    else:
        assert (main["x"], main["width"]) == (0, size["width"])
        assert main["y"] >= rail["y"] + rail["height"]


@in_each_language
def test_the_account_row_opens_the_realms_account_console(context: BrowserContext, board: RunningBoard) -> None:
    page = signed_in_page(context, board)

    page.get_by_role("button", name="anna").click()

    expect(page.get_by_role("link", name="anna")).to_have_attribute("href", f"{board.issuer_url}/account")


@in_each_language
def test_a_failed_read_of_the_account_shows_the_catalogs_words(
    context: BrowserContext, board: RunningBoard, browser_language: Language
) -> None:
    page = signed_in_page(context, board)

    def fail(route: Route) -> None:
        route.fulfill(status=500)

    page.route(f"**{ACCOUNT_PATH}", fail)
    page.reload()

    expect(page.get_by_role("alert")).to_have_text(text(browser_language, "error.read"))
