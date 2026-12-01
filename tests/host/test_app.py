import asyncio
from typing import TYPE_CHECKING

import anyio.to_thread
import httpx2
import pytest
from fastapi.testclient import TestClient

from board.host.app import create_app
from board.web.page_build import APP_DIRECTORY, BUILT_LANG, SHELL_FILE, PageBuild
from tests.support.readiness import the_database_answers

if TYPE_CHECKING:
    from pathlib import Path


PROBES_WAIT_SECONDS = 10


@pytest.fixture
def client(build_directory: Path) -> TestClient:
    return TestClient(create_app(PageBuild.load(build_directory), the_database_answers))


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


def test_a_readiness_check_that_stalls_does_not_hold_up_the_page_or_the_live_path(build_directory: Path) -> None:
    async def the_answers_while_the_checks_stall() -> tuple[int, int]:
        release_the_checks = asyncio.Event()
        every_probe_is_waiting = asyncio.Event()
        probes_waiting = 0
        probes = int(anyio.to_thread.current_default_thread_limiter().total_tokens) + 1

        async def check_that_stalls() -> bool:
            nonlocal probes_waiting
            probes_waiting += 1
            if probes_waiting == probes:
                every_probe_is_waiting.set()
            await release_the_checks.wait()
            return False

        app = create_app(PageBuild.load(build_directory), check_that_stalls)
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://board") as client:
            health = [asyncio.create_task(client.get("/health")) for _ in range(probes)]
            try:
                async with asyncio.timeout(PROBES_WAIT_SECONDS):
                    await every_probe_is_waiting.wait()
                    return (await client.get("/")).status_code, (await client.get("/health/live")).status_code
            finally:
                release_the_checks.set()
                await asyncio.gather(*health)

    assert asyncio.run(the_answers_while_the_checks_stall()) == (200, 200)
