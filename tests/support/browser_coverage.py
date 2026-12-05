"""Chromium's precise V8 coverage of every page an end-to-end test opens, written for the CI report.

Collecting is off unless the environment names a directory, so local runs pay nothing.
A page-started document navigation would drop its page's counters, so the collector cancels a GET
navigation with a 204, takes the page's coverage and re-issues the URL; a non-GET navigation takes
the page's coverage before letting the request continue.
"""

import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import Error as PlaywrightError

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Frame, Page, Request, Route


class ProfilerSession(Protocol):
    def send(self, method: str, params: dict[str, object] | None = None) -> dict[str, object]: ...


BROWSER_COVERAGE_DIRECTORY_VARIABLE = "BOARD_BROWSER_COVERAGE_DIR"
APP_SCRIPT_PATH_PREFIX = "/_app/"
NO_CONTENT = 204
# The driver evaluates this as a JavaScript regex against the whole URL, so requests under
# /_app/ never reach Python. The literal "/" after the host keeps backtracking from dodging the lookahead.
ROUTED_URL_PATTERN = re.compile(rf"^[^:]+://[^/]+/(?!{re.escape(APP_SCRIPT_PATH_PREFIX.lstrip('/'))})")


def frame_of(request: Request) -> Frame | None:
    """None for the first request of a new tab, which Chromium issues before the tab's frame exists."""
    try:
        return request.frame
    except PlaywrightError:
        return None


class BrowserCoverage:
    def __init__(self, directory: Path | None) -> None:
        self._directory = directory
        self._sessions: dict[Page, ProfilerSession] = {}
        self._with_app_code: set[Page] = set()
        self._reissue_pending: set[tuple[Page, str]] = set()

    @classmethod
    def from_environment(cls) -> BrowserCoverage:
        directory = os.environ.get(BROWSER_COVERAGE_DIRECTORY_VARIABLE)
        return cls(Path(directory) if directory else None)

    def watch(self, context: BrowserContext) -> None:
        """Start the profiler on every page the context opens."""
        if self._directory is None:
            return
        context.on("page", self._start)
        context.on("request", self._mark_app_code)
        context.route(ROUTED_URL_PATTERN, self._on_request)

    def _capture_before_navigation(self, route: Route) -> bool:
        request = route.request
        frame = frame_of(request)
        if frame is None:
            return False
        page = frame.page
        reissue = (page, request.url)
        if reissue in self._reissue_pending:
            self._reissue_pending.discard(reissue)
            self._with_app_code.discard(page)
            return False
        if page not in self._with_app_code or page not in self._sessions:
            self._with_app_code.discard(page)
            return False
        if request.method != "GET":
            self._with_app_code.discard(page)
            self._take(page)
            return False
        route.fulfill(status=NO_CONTENT)
        self._take(page)
        self._reissue_pending.add(reissue)
        page.evaluate("url => location.assign(url)", request.url)
        return True

    def _mark_app_code(self, request: Request) -> None:
        frame = frame_of(request)
        if (
            frame is not None
            and frame.page.main_frame is frame
            and request.resource_type == "script"
            and urlsplit(request.url).path.startswith(APP_SCRIPT_PATH_PREFIX)
        ):
            self._with_app_code.add(frame.page)

    def _on_request(self, route: Route) -> None:
        request = route.request
        frame = frame_of(request)
        if (
            frame is not None
            and frame.page.main_frame is frame
            and request.resource_type == "document"
            and self._capture_before_navigation(route)
        ):
            return
        route.fallback()

    def _start(self, page: Page) -> None:
        # A popup shares its opener's renderer on the same origin; closing its session drops the opener's counts.
        if page.opener() is not None:
            return
        session = cast("ProfilerSession", page.context.new_cdp_session(page))
        session.send("Profiler.enable")
        session.send("Profiler.startPreciseCoverage", {"callCount": True, "detailed": True})
        self._sessions[page] = session

    def _take(self, page: Page) -> None:
        assert self._directory is not None
        self._directory.mkdir(parents=True, exist_ok=True)
        taken = self._sessions[page].send("Profiler.takePreciseCoverage")
        (self._directory / f"{uuid4().hex}.json").write_text(json.dumps(taken), encoding="utf-8")

    def write(self) -> None:
        """Take the coverage of every page still open; call it before its context closes.

        Taking a page's coverage lets events run, so a page can open meanwhile; the pass repeats over a
        snapshot until every open page has been taken.
        """
        taken: set[Page] = set()
        while pages := [page for page in list(self._sessions) if page not in taken and not page.is_closed()]:
            for page in pages:
                self._take(page)
                taken.add(page)
