"""Board's pages in each language its catalogs hold: the words read as the catalogs say, and `<html lang>` names the
language."""

from typing import TYPE_CHECKING

import pytest
from design.words import text as kit_text
from playwright.sync_api import expect

from board.web.words import LANGUAGES, text

if TYPE_CHECKING:
    from design.words import Key
    from playwright.sync_api import BrowserContext

    from board.web.words import Language

pytestmark = pytest.mark.e2e

in_each_language = pytest.mark.parametrize("browser_language", LANGUAGES)


@in_each_language
def test_the_page_renders_the_catalogs_words_in_the_browsers_language(
    context: BrowserContext, board_address: str, browser_language: Language
) -> None:
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    page.goto(board_address)

    expect(page.locator("html")).to_have_attribute("lang", browser_language)
    expect(page.get_by_role("heading", level=1)).to_have_text(text(browser_language, "home.title"))
    expect(page.get_by_role("main")).to_contain_text(text(browser_language, "home.lead"))
    expect(page).to_have_title(text(browser_language, "home.title"))
    assert errors == []


@in_each_language
@pytest.mark.parametrize(
    ("address", "heading_key"),
    [
        pytest.param("/login", "signIn.loggedOut", id="signed-out"),
        pytest.param("/no-access", "signIn.noAccess", id="no-access"),
    ],
)
def test_a_sign_in_page_renders_the_kits_words_in_the_browsers_language_without_a_script(
    context: BrowserContext,
    board_address: str,
    address: str,
    heading_key: Key,
    browser_language: Language,
) -> None:
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    response = page.goto(f"{board_address}{address}")

    assert response is not None
    assert "<script" not in response.text()
    expect(page.locator("html")).to_have_attribute("lang", browser_language)
    expect(page.get_by_role("heading", level=1)).to_contain_text(kit_text(browser_language, heading_key))
    expect(page).to_have_title(text(browser_language, "home.title"))
    assert errors == []
