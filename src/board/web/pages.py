from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from board.web.languages import language_of_request
from board.web.page_build import APP_DIRECTORY, PageBuild

HOME_PATH = "/"
# The answer depends on the browser's language.
LANGUAGE_VARY = "Accept-Language"


def serve_pages(app: FastAPI, page_build: PageBuild) -> None:
    """Adds the one page, in the browser's language, and the assets it loads."""

    @app.get(HOME_PATH, include_in_schema=False)
    def home(request: Request) -> Response:
        language = language_of_request(request.headers.get("accept-language"))
        return Response(
            page_build.shell_in(language),
            media_type="text/html",
            headers={"Content-Language": language, "Vary": LANGUAGE_VARY},
        )

    app.mount(f"/{APP_DIRECTORY}", StaticFiles(directory=page_build.app_directory), name=APP_DIRECTORY)
