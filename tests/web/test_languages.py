import pytest
from starlette.requests import Request

from board.web.languages import language_decision


def decided_language(*, accept_language: list[str], account_tag: str | None) -> str:
    headers = [(b"accept-language", line.encode()) for line in accept_language]
    return language_decision(lambda _request: account_tag)(Request({"type": "http", "headers": headers}))


@pytest.mark.parametrize(
    ("accept_language", "expected"),
    [
        pytest.param(["en"], "en", id="an-offered-language"),
        pytest.param(["en-GB,en;q=0.9"], "en", id="a-regional-tag-finds-its-language"),
        pytest.param(["fr;q=1.0, en;q=0.5"], "en", id="the-heaviest-offered-range-wins"),
        pytest.param(["de"], "de", id="the-source-language"),
        pytest.param(["fr"], "de", id="no-offered-language-gives-the-source-language"),
        pytest.param([], "de", id="no-header-gives-the-source-language"),
        pytest.param(["fr", "en"], "en", id="every-header-line-counts"),
    ],
)
def test_without_an_account_language_the_browsers_header_decides(accept_language: list[str], expected: str) -> None:
    assert decided_language(accept_language=accept_language, account_tag=None) == expected


@pytest.mark.parametrize(
    ("accept_language", "account_tag", "expected"),
    [
        pytest.param(["de"], "en", "en", id="the-account-beats-a-german-browser"),
        pytest.param(["en"], "de", "de", id="the-account-beats-an-english-browser"),
        pytest.param(["en"], "de-AT", "de", id="a-regional-account-tag-finds-its-language"),
        pytest.param(["en"], "fr", "en", id="an-unoffered-account-language-leaves-it-to-the-browser"),
    ],
)
def test_the_account_language_comes_before_the_browsers_header(
    accept_language: list[str], account_tag: str, expected: str
) -> None:
    assert decided_language(accept_language=accept_language, account_tag=account_tag) == expected
