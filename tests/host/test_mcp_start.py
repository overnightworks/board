"""The start composes `/mcp` from the realm's names, over https or http on loopback, or refuses the one that webauth
refuses; it follows the place store from the start and refuses a start the store refuses, and the liveness path answers
503 once the front is dead."""

from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.mcp_server import InMemoryPlaceStore, PlaceStoreError
from agents.mcp_wire import MCP_ENDPOINT_PATH
from fastapi.testclient import TestClient

from board.config.secret_files import StartRefusedError
from board.config.settings import REDIS_URL_SETTING
from board.host.mcp import build_mcp
from board.web.health import HEALTH_PATH, LIVE_PATH
from tests.support.mcp import METADATA_PATH
from tests.support.sign_in import composed_app, keeps_no_card, no_seat, sign_in_configuration
from tests.support.waiting import wait_for

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from datetime import timedelta
    from pathlib import Path

    from agents.mcp_server.place_store import ListeningTurn, PlaceSignal
    from webauth_testing import FakeIssuer

LOCAL_ORIGIN = "http://127.0.0.1:8000"

pytestmark = pytest.mark.usefixtures("sign_in_settings")


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        pytest.param("REALM_MCP_SCOPE", "two scopes", id="a-scope-that-is-not-one-token"),
        pytest.param("BOARD_PUBLIC_ORIGIN", "https://board_test", id="a-host-webauth-takes-for-no-resource"),
        pytest.param("BOARD_PUBLIC_ORIGIN", "http://board.example", id="plain-http-off-loopback"),
    ],
)
def test_a_setting_webauth_refuses_for_the_resource_ends_the_start_naming_it(
    issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch, setting: str, value: str
) -> None:
    monkeypatch.setenv(setting, value)
    configuration = sign_in_configuration(issuer)

    with pytest.raises(StartRefusedError, match=rf"^{setting} is refused: "):
        build_mcp(configuration.settings, configuration.realm, no_seat, keeps_no_card, InMemoryPlaceStore())


def test_a_public_origin_over_http_on_loopback_serves_the_mcp_endpoint(
    build_directory: Path, issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BOARD_PUBLIC_ORIGIN", LOCAL_ORIGIN)

    with TestClient(composed_app(build_directory, issuer).app, base_url=LOCAL_ORIGIN) as client:
        metadata = client.get(METADATA_PATH)
        refusal = client.post(MCP_ENDPOINT_PATH)

    assert metadata.status_code == HTTPStatus.OK
    assert refusal.status_code == HTTPStatus.UNAUTHORIZED
    assert "resource_metadata" in refusal.headers["www-authenticate"]


class RefusingPlaceStore(InMemoryPlaceStore):
    """A place store that refuses every subscription at once."""

    @asynccontextmanager
    async def following(
        self,
        *,
        on_resync: Callable[[], None],
        on_signal: Callable[[PlaceSignal | ListeningTurn], None],
        on_failed: Callable[[Exception], None],
        ready_within: timedelta,
    ) -> AsyncGenerator[None]:
        raise PlaceStoreError("refused")
        yield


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


def test_the_live_path_answers_503_once_the_subscription_failed_for_good_and_the_health_path_stays(
    build_directory: Path, issuer: FakeIssuer
) -> None:
    store = InMemoryPlaceStore()

    with TestClient(composed_app(build_directory, issuer, place_store=store).app) as client:
        assert client.get(LIVE_PATH).status_code == HTTPStatus.OK

        assert client.portal is not None
        client.portal.call(store.fail_subscriptions, PlaceStoreError("lost"))
        wait_for(lambda: client.get(LIVE_PATH).status_code == HTTPStatus.SERVICE_UNAVAILABLE)

        assert client.get(HEALTH_PATH).status_code == HTTPStatus.OK
