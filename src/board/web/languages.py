"""Which language a request is answered in.

webauth's `request_language` decides it from the account's language, else the browser's `Accept-Language`, else the
default; Board offers the languages of its catalog files.
"""

from typing import TYPE_CHECKING

from webauth.dependencies import request_language as webauth_request_language
from webauth.languages import AppLanguages

from board.web.words import LANGUAGES, SOURCE_LANGUAGE, Language

if TYPE_CHECKING:
    from starlette.requests import Request

APP_LANGUAGES = AppLanguages(offered=LANGUAGES, default=SOURCE_LANGUAGE)


def request_language(request: Request) -> Language:
    """The language of a request, over the `APP_LANGUAGES` the app's `WebAuthSettings` carries. A store that fails
    on a gated request fails it with webauth's 503; on a public one the browser's header answers."""
    tag = webauth_request_language(request)
    return next(language for language in LANGUAGES if language == tag)
