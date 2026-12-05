"""Board's `/mcp` composed by `board serve` over a migrated database: an admitted agent has an account of the kind
agent afterwards, a seated account reads the centre's window, and a refused caller leaves the store as it was."""

from typing import TYPE_CHECKING

import pytest
from agents.member import PlaceRef, PlaceWindow, place_window_uri
from webauth.ports import AccountKind

from board.web.centre import CENTRE
from tests.support.loopback import bound_loopback_socket, serving_on_loopback
from tests.support.mcp import (
    AGENT_SUBJECT,
    post_to_loopback,
    resource_token,
    resources_listed_to,
    tools_declared_to,
    window_read_by,
)
from tests.support.people import seed_account
from tests.support.serve import serve_and_run
from tests.support.sign_in import AGENT_GROUP, LOGIN_GROUP, MCP_CLIENT_ID

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fastapi import FastAPI
    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

ACCOUNTS = "SELECT id, role, kind FROM accounts"
SEAT_THE_AGENT = "INSERT INTO centre_seats (account_id, generation) VALUES (%s, %s)"
SEAT_GENERATION = "stay-1"

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def serve_on_loopback(build_directory: Path, issuer: FakeIssuer, body: Callable[[int], None]) -> None:
    """`board serve` over the environment, its app on a loopback port while `body` runs with the port."""

    def run_on_loopback(app: FastAPI) -> None:
        with bound_loopback_socket() as listener, serving_on_loopback(app, listener):
            body(listener.getsockname()[1])

    serve_and_run(build_directory, issuer, run_on_loopback)


def test_an_agent_of_the_mcp_group_finds_no_tool_and_has_one_account_of_the_kind_agent_afterwards(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def discover(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        assert [tools_declared_to(port, mcp_url, token) for _ in range(2)] == [(), ()]

    serve_on_loopback(build_directory, issuer, discover)

    assert migrated_database.rows(ACCOUNTS) == [(AGENT_SUBJECT, "user", "agent")]


def seat_the_agent(database: ScratchDatabase) -> None:
    """The agent's account, with the row slice 3 will write when the agent takes its seat."""
    seed_account(database, AGENT_SUBJECT, kind=AccountKind.AGENT)
    with database.connect() as connection:
        connection.execute(SEAT_THE_AGENT, [AGENT_SUBJECT, SEAT_GENERATION])


def test_a_seat_row_makes_its_agent_account_read_the_centres_window_and_list_its_address(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        seat_the_agent(migrated_database)

        assert window_read_by(port, mcp_url, token, CENTRE) == PlaceWindow(
            generation=SEAT_GENERATION, starts_at=1, entries=()
        )
        assert resources_listed_to(port, token) == [place_window_uri(CENTRE)]

    serve_on_loopback(build_directory, issuer, read)


@pytest.mark.parametrize(
    ("seated", "place"),
    [
        pytest.param(False, CENTRE, id="the-centre-without-a-seat"),
        pytest.param(True, PlaceRef(kind=CENTRE.kind, id="elsewhere"), id="another-id-of-the-centres-kind"),
        pytest.param(True, PlaceRef(kind="table", id=CENTRE.id), id="another-kind-of-the-centres-id"),
    ],
)
def test_an_address_the_account_has_no_seat_for_reads_unknown_and_lists_none(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    seated: bool,
    place: PlaceRef,
) -> None:
    def read(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        if seated:
            seat_the_agent(migrated_database)

        assert window_read_by(port, mcp_url, token, place) is None
        assert resources_listed_to(port, token) == ([place_window_uri(CENTRE)] if seated else [])

    serve_on_loopback(build_directory, issuer, read)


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

    serve_on_loopback(build_directory, issuer, refuse)

    assert statuses == [status]
    assert migrated_database.rows(ACCOUNTS) == []
