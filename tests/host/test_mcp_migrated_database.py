"""Board's `/mcp` composed by `board serve` over a migrated database: an admitted agent has an account of the kind
agent afterwards, and a refused caller leaves the store as it was."""

from typing import TYPE_CHECKING, Any

import pytest

from board.host.main import main
from tests.support.loopback import bound_loopback_socket, serving_on_loopback
from tests.support.mcp import post_to_loopback, resource_token, tools_declared_to
from tests.support.sign_in import AGENT_GROUP, LOGIN_GROUP, MCP_CLIENT_ID, issuer_arguments

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fastapi import FastAPI
    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

AGENT_SUBJECT = "agent-subject"
ACCOUNTS = "SELECT id, role, kind FROM accounts"

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def serve_and_run(build_directory: Path, issuer: FakeIssuer, body: Callable[[int], None]) -> None:
    """`board serve` over the environment, its app on a loopback port while `body` runs with the port."""

    def run_the_app(app: FastAPI, **_options: Any) -> None:
        with bound_loopback_socket() as listener, serving_on_loopback(app, listener):
            body(listener.getsockname()[1])

    main(["serve"], run_server=run_the_app, build_directory=build_directory, **issuer_arguments(issuer))


def test_an_agent_of_the_mcp_group_finds_no_tool_and_has_one_account_of_the_kind_agent_afterwards(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def discover(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        assert [tools_declared_to(port, mcp_url, token) for _ in range(2)] == [(), ()]

    serve_and_run(build_directory, issuer, discover)

    assert migrated_database.rows(ACCOUNTS) == [(AGENT_SUBJECT, "user", "agent")]


@pytest.mark.parametrize(
    ("credential", "status"),
    [
        pytest.param(None, 401, id="no-credential"),
        pytest.param("not-a-token", 401, id="a-wrong-token"),
        pytest.param({"scope": "openid"}, 403, id="no-scope"),
        pytest.param({"azp": MCP_CLIENT_ID, "groups": [LOGIN_GROUP]}, 403, id="outside-the-mcp-group"),
        pytest.param({"groups": [AGENT_GROUP]}, 403, id="an-agent-of-no-mcp-group"),
    ],
)
def test_a_refused_caller_leaves_the_store_untouched(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    credential: str | dict[str, object] | None,
    status: int,
) -> None:
    """The credential is no token, or the claims that replace those of an agent's token."""
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT, credential) if isinstance(credential, dict) else credential
    statuses: list[int] = []

    def refuse(port: int) -> None:
        statuses.append(post_to_loopback(port, token).status_code)

    serve_and_run(build_directory, issuer, refuse)

    assert statuses == [status]
    assert migrated_database.rows(ACCOUNTS) == []
