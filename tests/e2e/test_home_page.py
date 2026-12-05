"""Board's home page in Chromium: the account menu toggles, switches the theme, closes on Escape, outside clicks and
the account link, and an account lookup failure surfaces an error page."""

from typing import TYPE_CHECKING

import pytest
from design.words import text as kit_text  # pyright: ignore[reportMissingTypeStubs]
from playwright.sync_api import expect

from tests.support.issuer_in_browser import sign_in_as_a_member

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext

    from tests.support.issuer_in_browser import RunningBoard

pytestmark = pytest.mark.e2e


def test_the_account_menu_switches_theme_and_closes_on_escape_outside_click_and_account_link(
    context: BrowserContext, board: RunningBoard
) -> None:
    page = sign_in_as_a_member(context, board)
    trigger = page.get_by_role("button", name="anna")
    dark = page.get_by_role("radio", name=kit_text("en", "account.dark"))

    trigger.click()
    expect(trigger).to_have_attribute("aria-expanded", "true")
    expect(dark).to_be_visible()

    dark.click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")

    page.keyboard.press("Tab")
    expect(trigger).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("Escape")
    expect(trigger).to_have_attribute("aria-expanded", "false")

    trigger.click()
    expect(trigger).to_have_attribute("aria-expanded", "true")
    page.get_by_role("heading", level=1).click()
    expect(trigger).to_have_attribute("aria-expanded", "false")

    trigger.click()
    with context.expect_page() as opened:
        page.get_by_role("link", name="anna").click()
    expect(trigger).to_have_attribute("aria-expanded", "false")
    opened.value.close()


def test_a_failing_account_lookup_surfaces_the_error_status(context: BrowserContext, board: RunningBoard) -> None:
    sign_in_as_a_member(context, board)
    page = context.new_page()
    page.route("**/api/account", lambda route: route.fulfill(status=503))

    page.goto(board.origin)

    expect(page.get_by_role("heading", level=1)).to_have_text("503")
