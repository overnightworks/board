"""Who Board lets through without a session, and where the others are sent."""

from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest

from board.host.sign_in import SIGN_IN_PATHS
from board.web.account import ACCOUNT_PATH
from board.web.commands import STEPS_PATH
from board.web.decisions import CARDS_PATH
from board.web.health import HEALTH_PATHS
from board.web.pages import load_pages
from tests.support.sign_in import composed_app

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi.testclient import TestClient
    from webauth.testing import FakeIssuer

pytestmark = pytest.mark.integration

NAVIGATION = {"Accept": "text/html"}


@pytest.fixture
def signed_out(build_directory: Path, issuer: FakeIssuer, sign_in_settings: dict[str, str]) -> TestClient:
    return composed_app(build_directory, issuer).client()


@pytest.mark.parametrize("address", ["/agents", ACCOUNT_PATH, CARDS_PATH, STEPS_PATH, "/no-such-page"])
def test_a_navigation_without_a_session_goes_to_the_start_route_naming_the_page(
    signed_out: TestClient, address: str
) -> None:
    response = signed_out.get(address, headers=NAVIGATION)

    location = urlsplit(response.headers["location"])
    assert response.status_code == 302
    assert (location.path, parse_qs(location.query)) == (SIGN_IN_PATHS.start, {"next": [address]})


@pytest.mark.parametrize("address", ["/", "/agents", CARDS_PATH, STEPS_PATH])
def test_an_api_call_without_a_session_gets_401(signed_out: TestClient, address: str) -> None:
    assert signed_out.get(address).status_code == 401


@pytest.mark.parametrize("address", ["/no-access", *sorted(path for path in HEALTH_PATHS if path.endswith("/"))])
def test_the_sign_in_pages_and_the_health_paths_are_answered_without_a_session(
    signed_out: TestClient, address: str
) -> None:
    assert signed_out.get(address, headers=NAVIGATION).status_code == 200


def test_a_page_is_answered_under_a_policy_that_admits_the_shells_styles_without_unsafe_inline(
    signed_out: TestClient, build_directory: Path
) -> None:
    policy = signed_out.get("/login").headers["content-security-policy"]
    style_directive = next(part for part in policy.split(";") if part.strip().startswith("style-src"))

    style_sources = load_pages(build_directory).shell.style_sources
    assert style_sources
    assert all(source in style_directive for source in style_sources)
    assert "'unsafe-inline'" not in policy
