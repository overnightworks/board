"""The account's language, read from the session the request's cookie names, for the web layer's language decision."""

from typing import TYPE_CHECKING

from webauth.config import web_auth_config
from webauth.dependencies import account_language_of_session, session_id_from_request

if TYPE_CHECKING:
    from fastapi import Request
    from webauth.ports import SessionTransaction

    from board.web.languages import AccountLanguageOf


def session_account_language(sessions: SessionTransaction) -> AccountLanguageOf:
    """Reads the language tag the issuer gave at sign-in; `None` for a request without a live session. A store that
    fails raises, so the request fails and never falls back to the browser's language. A request without a session
    cookie opens no transaction."""

    def account_language_of(request: Request) -> str | None:
        config = web_auth_config(request)
        if session_id_from_request(request, config) is None:
            return None
        with sessions() as session_store:
            return account_language_of_session(request, sessions=session_store, config=config)

    return account_language_of
