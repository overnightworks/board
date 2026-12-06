"""Pages of a build, as the static adapter writes them."""

from typing import TYPE_CHECKING

from board.web.words import LANGUAGES

if TYPE_CHECKING:
    from pathlib import Path

SIGN_IN_PAGE_NAMES = ("login", "login-failed", "no-access")
ROUTE_ANNOUNCER_CHUNK = (
    'const announcer=`<div id="svelte-announcer" aria-live="assertive" style="position: absolute; width: 1px">`;'
)


def page_of(name: str, language: str = "en") -> str:
    """A page of a build, as the static adapter writes it: one `html` tag with the language the page was built in."""
    return f'<!doctype html><html lang="{language}"><head><title>{name}</title></head><body>{name}</body></html>'


def write_page_build(directory: Path) -> Path:
    """A page build as `make frontend` writes it: the shell, an asset, the chunk that writes the route announcer,
    and the three sign-in pages for each language."""
    immutable = directory / "_app" / "immutable"
    immutable.mkdir(parents=True)
    (directory / "index.html").write_text(page_of("shell"))
    (directory / "_app" / "entry.js").write_text("console.log('board');")
    (immutable / "announcer.js").write_text(ROUTE_ANNOUNCER_CHUNK)
    for language in LANGUAGES:
        (directory / language).mkdir()
        for name in SIGN_IN_PAGE_NAMES:
            (directory / language / f"{name}.html").write_text(page_of(name, language))
    return directory
