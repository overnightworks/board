"""Which language a request is answered in.

webauth's resolver decides it, from the browser's `Accept-Language`, else the default; Board offers the languages of
its catalog files. A signed-in account's language joins the resolver's input when sign-in lands.
"""

from webauth.languages import AppLanguages, resolve_language

from board.web.words import LANGUAGES, SOURCE_LANGUAGE, Language

APP_LANGUAGES = AppLanguages(offered=LANGUAGES, default=SOURCE_LANGUAGE)


def language_of_request(accept_language: str | None) -> Language:
    tag = resolve_language(APP_LANGUAGES, account_tag=None, accept_language=accept_language)
    return next(language for language in LANGUAGES if language == tag)
