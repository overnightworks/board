"""`board serve` on the Redis its setting names: a seated member's listen opens through it."""

from typing import TYPE_CHECKING

import pytest
from agents.member import place_window_uri

from board.config.settings import REDIS_URL_SETTING
from board.store.redis import redis_place_store
from board.web.centre import CENTRE
from tests.support.calling import everyone_agrees
from tests.support.mcp import (
    AGENT_OWNER,
    AGENT_SUBJECT,
    resource_token,
    resources_honored_to_a_listen,
    seat_the_agent,
)
from tests.support.redis_server import redis_server_url
from tests.support.serve import serve_on_loopback

if TYPE_CHECKING:
    from pathlib import Path

    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def test_a_seated_member_opens_a_listen_on_the_redis_the_setting_names(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(REDIS_URL_SETTING, redis_server_url())
    honored: list[list[str]] = []

    def listen(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        seat_the_agent(migrated_database)
        honored.append(resources_honored_to_a_listen(port, token, place_window_uri(CENTRE)))

    serve_on_loopback(build_directory, issuer, listen, place_store=redis_place_store, **everyone_agrees(AGENT_OWNER))

    assert honored == [[place_window_uri(CENTRE)]]
