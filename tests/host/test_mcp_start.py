"""The start composes `/mcp` from the realm's names, or refuses the one that webauth refuses, or serves none over a
public origin that is plain http."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from board.config.secret_files import StartRefusedError
from board.host.mcp import build_mcp
from tests.support.sign_in import composed_app, sign_in_configuration

if TYPE_CHECKING:
    from pathlib import Path

    from webauth_testing import FakeIssuer

LOCAL_ORIGIN = "http://127.0.0.1:8000"

pytestmark = pytest.mark.usefixtures("sign_in_settings")


def test_a_scope_that_is_not_one_token_ends_the_start_naming_the_scope_setting(
    issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REALM_MCP_SCOPE", "two scopes")
    configuration = sign_in_configuration(issuer)

    with pytest.raises(StartRefusedError, match=r"^REALM_MCP_SCOPE is refused: "):
        build_mcp(configuration.settings, configuration.realm)


def test_a_public_origin_over_plain_http_serves_the_app_without_an_mcp_endpoint(
    build_directory: Path, issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BOARD_PUBLIC_ORIGIN", LOCAL_ORIGIN)
    configuration = sign_in_configuration(issuer)

    assert build_mcp(configuration.settings, configuration.realm) is None
    with TestClient(composed_app(build_directory, issuer).app, base_url=LOCAL_ORIGIN) as client:
        assert client.get("/health/live").status_code == HTTPStatus.OK
