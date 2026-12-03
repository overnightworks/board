"""Which language a request is answered in.

webauth's resolver decides it from the account's language, which the host reads from the session, else the browser's
`Accept-Language`, else the default; Board offers the languages of its catalog files.
"""

from typing import TYPE_CHECKING

from webauth.languages import AppLanguages, resolve_language

from board.web.words import LANGUAGES, SOURCE_LANGUAGE, Language

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.requests import Request

APP_LANGUAGES = AppLanguages(offered=LANGUAGES, default=SOURCE_LANGUAGE)

type AccountLanguageOf = Callable[[Request], str | None]
type LanguageOf = Callable[[Request], Language]


def language_decision(account_language_of: AccountLanguageOf) -> LanguageOf:
    """The language of a request, from the account language `account_language_of` reads, which may raise for a store
    that fails: the request fails with it."""

    def language_of_request(request: Request) -> Language:
        # Header lines of one name join with commas, which is one list of ranges (RFC 9110 5.3).
        accept_language = ",".join(request.headers.getlist("accept-language")) or None
        tag = resolve_language(APP_LANGUAGES, account_tag=account_language_of(request), accept_language=accept_language)
        return next(language for language in LANGUAGES if language == tag)

    return language_of_request
