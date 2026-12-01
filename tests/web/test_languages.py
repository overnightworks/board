import pytest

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
    assert language_of_request(accept_language) == expected
