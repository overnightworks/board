import asyncio
import json
from typing import TYPE_CHECKING

import anyio.to_thread
import httpx2
import pytest

from board.web.account import ACCOUNT_PATH
from board.web.calling import CENTRE_AGENTS_PATH
from board.web.decisions import CARDS_PATH
from scripts.wire_document import openapi_document, paths_module
from tests.support.page_build import page_of
from tests.support.sign_in import LOGIN_GROUP, composed_app, member_claims, sign_in

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi.testclient import TestClient
    from webauth.testing import FakeIssuer

pytestmark = pytest.mark.integration


PROBES_WAIT_SECONDS = 10


@pytest.fixture
def client(build_directory: Path, issuer: FakeIssuer, sign_in_settings: dict[str, str]) -> TestClient:
    """A client signed in as a member of the realm's login group."""
    member = composed_app(build_directory, issuer).client()
    sign_in(member, issuer, "anna-subject", member_claims(groups=(LOGIN_GROUP,)))
    return member


LANGUAGE_CASES = [
    pytest.param("en", "en", id="english"),
    pytest.param("de", "de", id="german"),
]
PAGE_ADDRESSES = [
    pytest.param("/", "shell", id="home"),
    pytest.param("/agents", "shell", id="agents"),
    pytest.param("/login", "login", id="login"),
    pytest.param("/no-access", "no-access", id="no-access"),
]


@pytest.mark.parametrize(("accept_language", "language"), LANGUAGE_CASES)
@pytest.mark.parametrize(("address", "page"), PAGE_ADDRESSES)
def test_a_page_speaks_the_browsers_language(
    client: TestClient, address: str, page: str, accept_language: str, language: str
) -> None:
    response = client.get(address, headers={"Accept-Language": accept_language})

    assert response.status_code == 200
    assert response.text == page_of(page, language)
    assert response.headers["content-language"] == language
    assert response.headers["content-type"].startswith("text/html")


def test_the_page_of_a_person_who_chose_dark_carries_no_theme(
    build_directory: Path, issuer: FakeIssuer, sign_in_settings: dict[str, str]
) -> None:
    member = composed_app(build_directory, issuer).client()
    sign_in(member, issuer, "anna-subject", {**member_claims(), "theme": "dark"})

    response = member.get("/", headers={"Accept-Language": "en"})

    assert response.text == page_of("shell", "en")


def test_the_home_page_takes_no_query_parameters(client: TestClient) -> None:
    response = client.get("/?status_code=404")

    assert response.status_code == 200


@pytest.mark.parametrize(("address", "page"), PAGE_ADDRESSES)
def test_a_page_answer_names_what_it_depends_on_and_is_revalidated(client: TestClient, address: str, page: str) -> None:
    response = client.get(address)

    assert response.headers["vary"] == "Accept-Language, Cookie"
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["etag"].startswith('"')


def test_the_assets_the_page_loads_are_served(client: TestClient, build_directory: Path) -> None:
    asset = build_directory / "_app" / "entry.js"

    response = client.get("/_app/entry.js")

    assert response.content == asset.read_bytes()


@pytest.mark.parametrize(
    "path", ["/no-such-page", "/docs", "/openapi.json", "/index.html", "/login-failed", "/en/login", "/login.html"]
)
def test_no_other_address_answers(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 404


def test_a_readiness_check_that_stalls_does_not_hold_up_the_page_or_the_live_path(
    build_directory: Path, issuer: FakeIssuer, sign_in_settings: dict[str, str]
) -> None:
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

        app = composed_app(build_directory, issuer, check_that_stalls).app
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://board") as client:
            health = [asyncio.create_task(client.get("/health")) for _ in range(probes)]
            try:
                async with asyncio.timeout(PROBES_WAIT_SECONDS):
                    await every_probe_is_waiting.wait()
                    return (await client.get("/login")).status_code, (await client.get("/health/live")).status_code
            finally:
                release_the_checks.set()
                await asyncio.gather(*health)

    assert asyncio.run(the_answers_while_the_checks_stall()) == (200, 200)


@pytest.mark.parametrize("address", [ACCOUNT_PATH, CENTRE_AGENTS_PATH, CARDS_PATH])
def test_an_api_answer_is_not_stored(client: TestClient, address: str) -> None:
    response = client.get(address)

    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]


def test_the_composed_app_serves_the_schema_routes_the_wire_document_holds(
    build_directory: Path, issuer: FakeIssuer, sign_in_settings: dict[str, str]
) -> None:
    assert composed_app(build_directory, issuer).app.openapi() == json.loads(openapi_document())


def test_every_path_the_wire_document_writes_is_an_address_of_the_server() -> None:
    written = [
        line.split('"')[1]
        for line in paths_module().splitlines()
        if line.startswith("export const") and "_PATH = " in line
    ]

    assert written
    assert all(path.startswith("/") for path in written)
