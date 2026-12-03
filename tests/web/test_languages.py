import pytest
from starlette.requests import Request

from board.web.languages import language_of_request


@pytest.mark.parametrize(
    ("accept_language", "expected"),
    [
        pytest.param("en", "en", id="an-offered-language"),
        pytest.param("en-GB,en;q=0.9", "en", id="a-regional-tag-finds-its-language"),
        pytest.param("fr;q=1.0, en;q=0.5", "en", id="the-heaviest-offered-range-wins"),
        pytest.param("de", "de", id="the-source-language"),
        pytest.param("fr", "de", id="no-offered-language-gives-the-source-language"),
        pytest.param(None, "de", id="no-header-gives-the-source-language"),
    ],
)
def test_the_language_of_a_request_follows_the_browsers_header(accept_language: str | None, expected: str) -> None:
    headers = [] if accept_language is None else [(b"accept-language", accept_language.encode())]
    request = Request({"type": "http", "headers": headers})

    assert language_of_request(request) == expected


def test_the_language_of_a_request_reads_every_accept_language_line() -> None:
    request = Request({"type": "http", "headers": [(b"accept-language", b"fr"), (b"accept-language", b"en")]})

    assert language_of_request(request) == "en"
