from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import Request, Response  # noqa: TC002  FastAPI reads the handler annotations at runtime
from webauth.page_shell import BuiltSignInPages, PageShell, SignInPageAddresses

from board.web.languages import APP_LANGUAGES, request_language

if TYPE_CHECKING:
    from fastapi import FastAPI

BUILD_DIRECTORY = Path(__file__).parent / "build"
HOME_PATH = "/"
SIGN_IN_ADDRESSES = SignInPageAddresses(signed_out="/login", no_access="/no-access")


@dataclass(frozen=True)
class Pages:
    """What `make frontend` wrote, as webauth's page shell holds it: the shell and the sign-in pages per language."""

    shell: PageShell
    sign_in_pages: BuiltSignInPages


def load_pages(build: Path) -> Pages:
    """Reads the build once; raises `PageBuildError` for a build the shell refuses. Each page is answered in the
    request's language. The shell writes no theme, because the page's own script applies the choice this browser
    stores and would remove the attribute."""
    shell = PageShell.load(build, APP_LANGUAGES, language_of=request_language, theme_of=lambda _request: None)
    return Pages(shell, shell.load_sign_in_pages(SIGN_IN_ADDRESSES))


def serve_pages(app: FastAPI, pages: Pages) -> None:
    """Adds the home page and the two sign-in pages, in the request's language, and the assets they load."""

    def home(request: Request) -> Response:
        return pages.shell.page(request)

    app.add_api_route(HOME_PATH, home, methods=["GET"], include_in_schema=False)
    app.add_api_route(
        SIGN_IN_ADDRESSES.signed_out, pages.sign_in_pages.signed_out, methods=["GET"], include_in_schema=False
    )
    app.add_api_route(
        SIGN_IN_ADDRESSES.no_access, pages.sign_in_pages.no_access, methods=["GET"], include_in_schema=False
    )
    app.router.routes.append(pages.shell.asset_mount)
