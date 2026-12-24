"""The realm's pages, served to a browser: the fake issuer serves no socket, and Playwright does not route the hops of
a server's redirect chain, so the two endpoints a browser visits (authorization and end-session) run as an https
server on loopback that answers the redirects the real issuer would send."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from ipaddress import ip_network
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import trustme
import uvicorn
from starlette.applications import Starlette
from starlette.responses import RedirectResponse
from starlette.routing import Route

from board.host.sign_in import SIGN_IN_PATHS
from tests.support.loopback import serving
from tests.support.sign_in import LOGIN_GROUP, member_claims

if TYPE_CHECKING:
    import socket
    from collections.abc import Callable, Mapping
    from contextlib import AbstractContextManager
    from pathlib import Path

    from playwright.sync_api import Browser, BrowserContext, Page, StorageState
    from playwright.sync_api import Route as BrowserRoute
    from starlette.requests import Request
    from starlette.responses import Response
    from webauth.testing import FakeIssuer


@dataclass
class PersonAtTheIssuer:
    """The person who signs in at the issuer in one test: a member of the login group unless the test changes
    `claims`, or a person who turns the sign-in down."""

    subject: str
    claims: Mapping[str, object] = field(default_factory=lambda: member_claims(groups=(LOGIN_GROUP,)))
    refuses: bool = False
    authorization_urls: list[str] = field(default_factory=lambda: list[str]())
    callback_queries: list[str] = field(default_factory=lambda: list[str]())
    end_session_forms: list[dict[str, str]] = field(default_factory=lambda: list[dict[str, str]]())

    def start_over(self, subject: str, groups: tuple[str, ...] = (LOGIN_GROUP,)) -> None:
        """A new person for the next test, a member of `groups`, on the pages the server already runs."""
        self.subject = subject
        self.claims = member_claims(groups=groups)
        self.refuses = False
        self.authorization_urls.clear()
        self.callback_queries.clear()
        self.end_session_forms.clear()


@dataclass(frozen=True)
class RunningBoard:
    """A Board that `board serve` composed over a migrated database, reached at `origin`."""

    origin: str
    issuer_url: str
    issuer: FakeIssuer
    person: PersonAtTheIssuer
    session_cookie_name: str


# Benchmarking addresses, which name no real client.
_CLIENT_ADDRESSES = ip_network("198.18.0.0/15").hosts()


def browser_context(browser: Browser, language: str, storage_state: StorageState | None = None) -> BrowserContext:
    """A context in `language` that names a client address of its own to a board that trusts loopback as its front, so
    what it draws on the sign-in budget leaves every other context's budget whole."""
    # The issuer's pages answer over a certificate the test made.
    return browser.new_context(
        locale=language,
        ignore_https_errors=True,
        storage_state=storage_state,
        extra_http_headers={"X-Forwarded-For": str(next(_CLIENT_ADDRESSES))},
    )


class SignedInSessions:
    """The sessions of one served board: each person signs in once, and every context after that carries the session
    cookie, so a module walks the sign-in once per person and not once per test."""

    def __init__(self, browser: Browser, board: RunningBoard) -> None:
        self._browser = browser
        self._board = board
        self._states: dict[tuple[str, tuple[str, ...]], StorageState] = {}

    def context(self, subject: str, language: str, groups: tuple[str, ...] = (LOGIN_GROUP,)) -> BrowserContext:
        """A context in `language` signed in as `subject`, a member of `groups`; the session is shared, so a test that
        ends it uses a subject of its own."""
        person = (subject, groups)
        if person not in self._states:
            self._states[person] = self._sign_in(subject, language, groups)
        return browser_context(self._browser, language, self._states[person])

    def _sign_in(self, subject: str, language: str, groups: tuple[str, ...]) -> StorageState:
        self._board.person.start_over(subject, groups)
        with browser_context(self._browser, language) as context:
            page = context.new_page()
            page.goto(self._board.origin)
            page.wait_for_url(f"{self._board.origin}/")
            return context.storage_state()


def issuer_pages(issuer: FakeIssuer, issuer_url: str, board_origin: str, person: PersonAtTheIssuer) -> Starlette:
    """The issuer's authorization and end-session endpoints as its metadata names them, answering for `person`;
    `board_origin` is where the callback and the post-logout page live."""
    metadata: dict[str, str] = json.loads(issuer.fetch_provider_metadata(issuer_url))

    def authorization(request: Request) -> Response:
        url = str(request.url)
        person.authorization_urls.append(url)
        callback_query = (
            issuer.refuse_authorization(url)
            if person.refuses
            else issuer.authorize(url, subject=person.subject, claims=person.claims)
        )
        person.callback_queries.append(callback_query)
        return RedirectResponse(f"{board_origin}{SIGN_IN_PATHS.callback}?{callback_query}", status_code=302)

    async def end_session(request: Request) -> Response:
        body = parse_qs((await request.body()).decode())
        form = {name: values[0] for name, values in body.items()}
        person.end_session_forms.append(form)
        return RedirectResponse(issuer.end_session(form), status_code=303)

    return Starlette(
        routes=[
            Route(urlsplit(metadata["authorization_endpoint"]).path, authorization),
            Route(urlsplit(metadata["end_session_endpoint"]).path, end_session, methods=["POST"]),
        ]
    )


def serving_over_https(app: Starlette, listener: socket.socket, directory: Path) -> AbstractContextManager[None]:
    """Serves `app` on `listener` over https until the block ends, with a certificate for `localhost` that the browser
    of a test accepts by `ignore_https_errors`."""
    chain_file = directory / "issuer-key-and-certificate.pem"
    trustme.CA().issue_cert("localhost").private_key_and_cert_chain_pem.write_to_path(chain_file)
    return serving(uvicorn.Config(app, log_config=None, ssl_certfile=str(chain_file)), listener)


def become(page: Page, state: str) -> None:
    """Tells the page its visibility changed, as the browser does when its tab is hidden or shown: Chromium's headless
    pages are always visible, and its lifecycle state drives freezing, which fires no `visibilitychange`."""
    page.evaluate(
        """state => {
            Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
            document.dispatchEvent(new Event("visibilitychange"));
        }""",
        state,
    )


# Past the frame, at most 100 ms, that SvelteKit lets the browser paint before it starts a navigation after a click.
FRAME_MILLISECONDS = 100


def paused_clock(page: Page) -> None:
    """Puts `page` on a clock that stands until the test moves it, from before the page loads: no timer of the page
    fires by surprise, and `performance.now()` stands with it."""
    started = datetime.now(UTC)
    page.clock.install(time=started)
    page.clock.pause_at(started + timedelta(seconds=1))


def answering(status: int, refusal: str | None = None) -> Callable[[BrowserRoute], None]:
    """The handler of a routed request that answers `status` in the server's place, with `refusal` as the reason."""

    def fulfill(route: BrowserRoute) -> None:
        route.fulfill(status=status, json=None if refusal is None else {"refusal": refusal})

    return fulfill
