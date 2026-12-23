"""The start composes `/mcp` from the realm's names, over https or http on loopback, or refuses the one that webauth
refuses; it follows the place store from the start and refuses a start the store refuses, and the liveness path answers
503 once the front or the lease service is dead."""

from datetime import UTC, datetime
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.mcp_server import PlaceStoreError
from agents.mcp_server.memory_place_store import InMemoryPlaceStore
from agents.mcp_wire import MCP_ENDPOINT_PATH
from fastapi.testclient import TestClient

from board.config.secret_files import StartRefusedError
from board.config.settings import MCP_SCOPE_SETTING, PUBLIC_ORIGIN_SETTING, REDIS_URL_SETTING
from board.host.mcp import build_mcp
from board.web.calling import no_sharing_list
from board.web.health import HEALTH_PATH, LIVE_PATH
from tests.support.mcp import METADATA_PATH
from tests.support.sign_in import (
    LOCAL_ORIGIN,
    RefusingPlaceStore,
    StoppingLeaseStore,
    composed_app,
    keeps_no_card,
    keeps_no_report,
    nobody_is_present,
    on_a_book_that_holds_no_call,
    sign_in_configuration,
)
from tests.support.waiting import wait_for

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from webauth.testing import FakeIssuer

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("sign_in_settings")]


def the_time() -> datetime:
    return datetime.now(UTC)


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        pytest.param(MCP_SCOPE_SETTING, "two scopes", id="a-scope-that-is-not-one-token"),
        pytest.param(PUBLIC_ORIGIN_SETTING, "https://board_test", id="a-host-webauth-takes-for-no-resource"),
        pytest.param(PUBLIC_ORIGIN_SETTING, "http://board.example", id="plain-http-off-loopback"),
    ],
)
def test_a_setting_webauth_refuses_for_the_resource_ends_the_start_naming_it(
    issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch, setting: str, value: str
) -> None:
    monkeypatch.setenv(setting, value)
    configuration = sign_in_configuration(issuer)

    with pytest.raises(StartRefusedError, match=rf"^{setting} is refused: "):
        build_mcp(
            configuration.settings,
            configuration.realm,
            keeps_no_card,
            keeps_no_report,
            InMemoryPlaceStore(),
            the_time,
            nobody_is_present,
            no_sharing_list,
            on_a_book_that_holds_no_call,
        )


def test_a_public_origin_over_http_on_loopback_serves_the_mcp_endpoint(
    build_directory: Path, issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(PUBLIC_ORIGIN_SETTING, LOCAL_ORIGIN)

    with TestClient(composed_app(build_directory, issuer).app, base_url=LOCAL_ORIGIN) as client:
        metadata = client.get(METADATA_PATH)
        refusal = client.post(MCP_ENDPOINT_PATH)

    assert metadata.status_code == HTTPStatus.OK
    assert refusal.status_code == HTTPStatus.UNAUTHORIZED
    assert "resource_metadata" in refusal.headers["www-authenticate"]


def test_a_place_store_that_refuses_the_subscription_ends_the_start_naming_the_setting(
    build_directory: Path, issuer: FakeIssuer
) -> None:
    app = composed_app(build_directory, issuer, place_store=RefusingPlaceStore()).app

    with (
        pytest.raises(StartRefusedError, match=rf"^{REDIS_URL_SETTING} names a Redis that refuses") as refusal,
        TestClient(app),
    ):
        pass

    assert len(str(refusal.value).splitlines()) == 1


def the_subscription_fails_for_good(client: TestClient, store: InMemoryPlaceStore) -> None:
    assert client.get(LIVE_PATH).status_code == HTTPStatus.OK
    assert client.portal is not None
    client.portal.call(store.fail_subscriptions, PlaceStoreError("lost"))


def the_lease_service_has_stopped(_client: TestClient, _store: InMemoryPlaceStore) -> None:
    """The store's service of lapses ends as soon as the app starts it."""


@pytest.mark.parametrize(
    ("store", "stopped"),
    [
        pytest.param(InMemoryPlaceStore(), the_subscription_fails_for_good, id="the-subscription-failed-for-good"),
        pytest.param(StoppingLeaseStore(), the_lease_service_has_stopped, id="the-lease-lapse-service-stopped"),
    ],
)
def test_the_live_path_answers_503_once_the_front_or_the_lease_service_is_dead_and_the_health_path_stays(
    build_directory: Path,
    issuer: FakeIssuer,
    store: InMemoryPlaceStore,
    stopped: Callable[[TestClient, InMemoryPlaceStore], None],
) -> None:
    with TestClient(composed_app(build_directory, issuer, place_store=store).app) as client:
        stopped(client, store)
        wait_for(lambda: client.get(LIVE_PATH).status_code == HTTPStatus.SERVICE_UNAVAILABLE)

        assert client.get(HEALTH_PATH).status_code == HTTPStatus.OK
