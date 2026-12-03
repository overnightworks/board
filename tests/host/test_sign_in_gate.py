"""Who Board lets through without a session, and where the others are sent."""

import json
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest

from board.web.health import HEALTH_PATHS
from board.web.pages import load_pages
from tests.support.sign_in import ISSUER_URL, composed_app

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi.testclient import TestClient
    from webauth_testing import FakeIssuer

NAVIGATION = {"Accept": "text/html"}


@pytest.fixture
def signed_out(build_directory: Path, issuer: FakeIssuer, sign_in_settings: dict[str, str]) -> TestClient:
    return composed_app(build_directory, issuer).client()


@pytest.mark.parametrize("address", ["/", "/api/account", "/no-such-page"])
def test_a_navigation_without_a_session_goes_to_the_start_route_naming_the_page(
    signed_out: TestClient, address: str
) -> None:
    response = signed_out.get(address, headers=NAVIGATION)

    location = urlsplit(response.headers["location"])
    assert response.status_code == 302
    assert (location.path, parse_qs(location.query)) == ("/auth/start", {"next": [address]})


@pytest.mark.parametrize("address", ["/", "/api/account"])
def test_an_api_call_without_a_session_gets_401(signed_out: TestClient, address: str) -> None:
    assert signed_out.get(address).status_code == 401


@pytest.mark.parametrize("address", ["/login", "/no-access", *sorted(HEALTH_PATHS)])
def test_the_sign_in_pages_and_the_health_paths_are_answered_without_a_session(
    signed_out: TestClient, address: str
) -> None:
    assert signed_out.get(address, headers=NAVIGATION).status_code == 200


def test_the_start_route_sends_the_browser_to_the_issuers_authorization_endpoint(
    signed_out: TestClient, issuer: FakeIssuer
) -> None:
    authorization_endpoint = json.loads(issuer.fetch_provider_metadata(ISSUER_URL))["authorization_endpoint"]

    response = signed_out.get("/auth/start")

    assert response.status_code == 303
    assert response.headers["location"].startswith(f"{authorization_endpoint}?")


def test_a_page_is_answered_under_a_policy_that_admits_the_shells_styles_without_unsafe_inline(
    signed_out: TestClient, build_directory: Path
) -> None:
    policy = signed_out.get("/login").headers["content-security-policy"]
    style_directive = next(part for part in policy.split(";") if part.strip().startswith("style-src"))

    style_sources = load_pages(build_directory).shell.style_sources
    assert style_sources
    assert all(source in style_directive for source in style_sources)
    assert "'unsafe-inline'" not in policy
