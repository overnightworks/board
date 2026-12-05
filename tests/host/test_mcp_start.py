"""The start composes `/mcp` from the realm's names, or refuses the one that webauth refuses, or serves none over a
public origin that is plain http."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.mcp_wire import MCP_ENDPOINT_PATH
from fastapi.testclient import TestClient

from board.config.secret_files import StartRefusedError
from board.host.mcp import build_mcp
from tests.support.mcp import METADATA_PATH
from tests.support.sign_in import composed_app, no_seat, sign_in_configuration

if TYPE_CHECKING:
    from pathlib import Path

    from webauth_testing import FakeIssuer

LOCAL_ORIGIN = "http://127.0.0.1:8000"

pytestmark = pytest.mark.usefixtures("sign_in_settings")


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        pytest.param("REALM_MCP_SCOPE", "two scopes", id="a-scope-that-is-not-one-token"),
        pytest.param("BOARD_PUBLIC_ORIGIN", "https://board_test", id="a-host-webauth-takes-for-no-resource"),
    ],
)
def test_a_setting_webauth_refuses_for_the_resource_ends_the_start_naming_it(
    issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch, setting: str, value: str
) -> None:
    monkeypatch.setenv(setting, value)
    configuration = sign_in_configuration(issuer)

    with pytest.raises(StartRefusedError, match=rf"^{setting} is refused: "):
        build_mcp(configuration.settings, configuration.realm, no_seat)


def test_a_public_origin_over_plain_http_serves_the_app_without_an_mcp_endpoint(
    build_directory: Path, issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BOARD_PUBLIC_ORIGIN", LOCAL_ORIGIN)
    configuration = sign_in_configuration(issuer)

    assert build_mcp(configuration.settings, configuration.realm, no_seat) is None
    with TestClient(composed_app(build_directory, issuer).app, base_url=LOCAL_ORIGIN) as client:
        assert client.get("/health/live").status_code == HTTPStatus.OK
        metadata = client.get(METADATA_PATH)
        refusal = client.post(MCP_ENDPOINT_PATH)

    assert metadata.status_code != HTTPStatus.OK
    assert "resource_metadata" not in refusal.headers.get("www-authenticate", "")
