"""Board's page in each language its catalogs hold: the heading and the sentence read as the catalog says, and
`<html lang>` names the language."""

from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from board.web.words import LANGUAGES, SOURCE_LANGUAGE, text

if TYPE_CHECKING:
    from collections.abc import Iterator

    from playwright.sync_api import Browser, BrowserContext

    from board.web.words import Language

pytestmark = pytest.mark.e2e

# A browser's language the app does not offer is answered in the source language.
NOT_OFFERED = "fr"


@pytest.fixture
def context(browser: Browser, browser_language: str) -> Iterator[BrowserContext]:
    with browser.new_context(locale=browser_language) as context:
        yield context


@pytest.mark.parametrize(
    ("browser_language", "page_language"),
    [pytest.param(language, language, id=language) for language in LANGUAGES]
    + [pytest.param(NOT_OFFERED, SOURCE_LANGUAGE, id="not-offered")],
)
def test_the_page_renders_the_catalogs_words_in_the_browsers_language(
    context: BrowserContext, board_address: str, browser_language: str, page_language: Language
) -> None:
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    page.goto(board_address)

    expect(page.locator("html")).to_have_attribute("lang", page_language)
    expect(page.get_by_role("heading", level=1)).to_have_text(text(page_language, "home.title"))
    expect(page.get_by_role("main")).to_contain_text(text(page_language, "home.lead"))
    expect(page).to_have_title(text(page_language, "home.title"))
    assert errors == []
