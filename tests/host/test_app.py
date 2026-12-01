from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from board.host.app import create_app
from board.web.page_build import APP_DIRECTORY, BUILT_LANG, SHELL_FILE, PageBuild

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def client(build_directory: Path) -> TestClient:
    return TestClient(create_app(PageBuild.load(build_directory), lambda: True))


@pytest.mark.parametrize(
    ("accept_language", "language"),
    [
        pytest.param("en", "en", id="english"),
        pytest.param("de", "de", id="german"),
        pytest.param(None, "de", id="none"),
    ],
)
def test_the_page_speaks_the_browsers_language(
    client: TestClient, build_directory: Path, accept_language: str | None, language: str
) -> None:
    headers = {} if accept_language is None else {"Accept-Language": accept_language}

    response = client.get("/", headers=headers)

    built_shell = (build_directory / SHELL_FILE).read_bytes()
    lang_tag = b'<html lang="' + language.encode() + b'">'
    assert response.content.count(lang_tag) == 1
    assert response.content.replace(lang_tag, b"") == built_shell.replace(BUILT_LANG, b"")
    assert response.headers["content-language"] == language
    assert response.headers["vary"] == "Accept-Language"
    assert response.headers["content-type"].startswith("text/html")


def test_the_assets_the_page_loads_are_served(client: TestClient, build_directory: Path) -> None:
    asset = next((build_directory / APP_DIRECTORY).iterdir())

    response = client.get(f"/{APP_DIRECTORY}/{asset.name}")

    assert response.content == asset.read_bytes()


@pytest.mark.parametrize("path", ["/no-such-page", "/docs", "/openapi.json", f"/{SHELL_FILE}"])
def test_no_other_address_answers(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 404
