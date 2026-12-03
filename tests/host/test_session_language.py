"""The account language read from the session cookie: a failing store fails the request; no cookie opens no store."""

from typing import TYPE_CHECKING

import pytest
from starlette.requests import Request
from webauth.cookies import DEFAULT_SESSION_COOKIE_NAME, sign_session_id
from webauth.ports import StoreUnavailableError

from board.host.session_language import session_account_language
from board.web.languages import language_decision
from tests.support.sign_in import composed_app

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.applications import Starlette
    from webauth.config import WebAuthConfig
    from webauth.ports import SessionRenewalStore
    from webauth_testing import FakeIssuer

pytestmark = pytest.mark.usefixtures("sign_in_settings")


class CountingSessionTransaction:
    """A session transaction that counts how often it is opened and whose store is out."""

    def __init__(self) -> None:
        self.opened = 0

    def __call__(self) -> CountingSessionTransaction:
        self.opened += 1
        return self

    def __enter__(self) -> SessionRenewalStore:
        raise StoreUnavailableError("the store is out")

    def __exit__(self, *_exception: object) -> None:
        return None


def request_to(app: Starlette, config: WebAuthConfig, *, session_id: str | None) -> Request:
    headers = []
    if session_id is not None:
        headers = [(b"cookie", session_cookie(config, session_id).encode())]
    return Request({"type": "http", "app": app, "headers": headers})


def session_cookie(config: WebAuthConfig, session_id: str) -> str:
    secret = config.session_secret.get_secret_value().encode()
    return f"{DEFAULT_SESSION_COOKIE_NAME}={sign_session_id(session_id, secret)}"


def test_a_store_that_fails_while_reading_the_language_fails_the_request(
    build_directory: Path, issuer: FakeIssuer
) -> None:
    sessions = CountingSessionTransaction()
    composed = composed_app(
        build_directory, issuer, language_of=language_decision(session_account_language(sessions))
    )

    response = composed.client(raise_server_exceptions=False).get(
        "/login",
        headers={"cookie": session_cookie(composed.config, "a-session"), "accept-language": "de"},
    )

    assert (response.is_server_error, sessions.opened) == (True, 1)


def test_a_request_without_a_session_cookie_opens_no_transaction(build_directory: Path, issuer: FakeIssuer) -> None:
    composed = composed_app(build_directory, issuer)
    sessions = CountingSessionTransaction()

    language = session_account_language(sessions)(request_to(composed.app, composed.config, session_id=None))

    assert (language, sessions.opened) == (None, 0)
