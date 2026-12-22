"""Board's `/mcp` over the app on a loopback socket, against the issuer that runs in the test: it admits an agent of
the realm's MCP group and refuses everyone else before any tool runs."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.mcp_server.memory_place_store import InMemoryPlaceStore
from agents.mcp_wire import MCP_ENDPOINT_PATH
from agents.member import MemberFacts

from tests.support.loopback import bound_loopback_socket, serving_on_loopback
from tests.support.mcp import (
    AGENT_SUBJECT,
    DISCOVER,
    METADATA_PATH,
    lease_of,
    post_to_loopback,
    request_to_loopback,
    resource_token,
    resources_listed_to,
)
from tests.support.sign_in import (
    AGENT_GROUP,
    LOGIN_GROUP,
    MCP_CLIENT_ID,
    MCP_GROUP,
    PUBLIC_ORIGIN,
    SignedOutApp,
    composed_app,
    member_claims,
    sign_in,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    import httpx2
    from webauth.testing import FakeIssuer

pytestmark = pytest.mark.integration

MEBIBYTE = 1024 * 1024


@pytest.fixture
def place_store() -> InMemoryPlaceStore:
    """The place store the composed app keeps its listens and its leases in."""
    return InMemoryPlaceStore()


@pytest.fixture
def board(
    build_directory: Path, issuer: FakeIssuer, sign_in_settings: dict[str, str], place_store: InMemoryPlaceStore
) -> SignedOutApp:
    return composed_app(build_directory, issuer, place_store=place_store)


@pytest.fixture(autouse=True)
def board_port(board: SignedOutApp) -> Iterator[int]:
    """The loopback port the composed app serves on, its lifespan running."""
    with bound_loopback_socket() as listener, serving_on_loopback(board.app, listener):
        yield listener.getsockname()[1]


def an_origin_is_sent(port: int, token: str) -> httpx2.Response:
    return post_to_loopback(port, token, Origin="https://elsewhere.example")


def a_get_is_sent(port: int, token: str) -> httpx2.Response:
    return request_to_loopback("GET", port, MCP_ENDPOINT_PATH, token)


def over_a_mebibyte_is_sent(port: int, token: str) -> httpx2.Response:
    return post_to_loopback(port, token, body=b" " * (MEBIBYTE + 1))


def test_a_request_without_a_credential_gets_the_challenge_that_names_the_metadata_and_the_scope(
    board_port: int,
) -> None:
    refusal = post_to_loopback(board_port)

    assert refusal.status_code == HTTPStatus.UNAUTHORIZED
    challenge = refusal.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert f'resource_metadata="{PUBLIC_ORIGIN}{METADATA_PATH}"' in challenge


def test_a_token_that_is_no_token_of_the_issuer_gets_401(board_port: int) -> None:
    assert post_to_loopback(board_port, "not-a-token").status_code == HTTPStatus.UNAUTHORIZED


def test_a_token_without_the_scope_gets_403_insufficient_scope(
    board_port: int, mcp_url: str, issuer: FakeIssuer
) -> None:
    refusal = post_to_loopback(board_port, resource_token(issuer, mcp_url, AGENT_SUBJECT, {"scope": "openid"}))

    assert refusal.status_code == HTTPStatus.FORBIDDEN
    assert "insufficient_scope" in refusal.headers["www-authenticate"]


@pytest.mark.parametrize(
    "claims",
    [
        pytest.param({"azp": MCP_CLIENT_ID, "groups": [LOGIN_GROUP]}, id="a-person-of-the-login-group"),
        pytest.param({"groups": [AGENT_GROUP]}, id="an-agent-of-no-mcp-group"),
    ],
)
def test_an_account_outside_the_mcp_group_gets_a_plain_403(
    board_port: int, mcp_url: str, issuer: FakeIssuer, claims: dict[str, object]
) -> None:
    refusal = post_to_loopback(board_port, resource_token(issuer, mcp_url, AGENT_SUBJECT, claims))

    assert refusal.status_code == HTTPStatus.FORBIDDEN
    assert "www-authenticate" not in refusal.headers


REFUSED_REQUESTS = [
    pytest.param(an_origin_is_sent, HTTPStatus.FORBIDDEN, id="with-an-origin"),
    pytest.param(a_get_is_sent, HTTPStatus.METHOD_NOT_ALLOWED, id="not-a-post"),
    pytest.param(over_a_mebibyte_is_sent, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, id="over-a-mebibyte"),
]


@pytest.mark.parametrize(("request_of", "status"), REFUSED_REQUESTS)
def test_an_admitted_agent_is_refused_a_request_the_endpoint_does_not_take(
    board_port: int,
    mcp_url: str,
    issuer: FakeIssuer,
    request_of: Callable[[int, str], httpx2.Response],
    status: HTTPStatus,
) -> None:
    refusal = request_of(board_port, resource_token(issuer, mcp_url, AGENT_SUBJECT))

    assert refusal.status_code == status


def test_an_admitted_agent_call_keeps_its_lease_with_the_owner_and_name_its_token_states(
    board_port: int, mcp_url: str, issuer: FakeIssuer, place_store: InMemoryPlaceStore
) -> None:
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT, {"agent_owner": "owner-olga", "agent_name": "Beethoven"})

    resources_listed_to(board_port, token)

    assert lease_of(place_store, AGENT_SUBJECT) == MemberFacts(owner="owner-olga", name="Beethoven")


@pytest.mark.parametrize(("request_of", "status"), REFUSED_REQUESTS)
def test_a_request_the_endpoint_refuses_keeps_no_lease(
    board_port: int,
    mcp_url: str,
    issuer: FakeIssuer,
    place_store: InMemoryPlaceStore,
    request_of: Callable[[int, str], httpx2.Response],
    status: HTTPStatus,
) -> None:
    refusal = request_of(board_port, resource_token(issuer, mcp_url, AGENT_SUBJECT))

    assert (refusal.status_code, lease_of(place_store, AGENT_SUBJECT)) == (status, None)


def test_a_persons_call_keeps_no_lease_and_lists_no_resource(
    board: SignedOutApp, board_port: int, mcp_url: str, issuer: FakeIssuer, place_store: InMemoryPlaceStore
) -> None:
    groups = [LOGIN_GROUP, MCP_GROUP]
    sign_in(board.client(), issuer, "person-subject", member_claims(groups=tuple(groups)))
    person = resource_token(issuer, mcp_url, "person-subject", {"azp": MCP_CLIENT_ID, "groups": groups})

    listed = resources_listed_to(board_port, person)

    assert (listed, lease_of(place_store, "person-subject")) == ([], None)


@pytest.mark.parametrize("size", [100 * 1024, MEBIBYTE], ids=["a-hundred-kibibytes", "a-mebibyte"])
def test_an_admitted_agents_post_up_to_a_mebibyte_is_not_refused_as_too_large(
    board_port: int, mcp_url: str, issuer: FakeIssuer, size: int
) -> None:
    body = DISCOVER.encode() + b" " * (size - len(DISCOVER))

    answer = post_to_loopback(board_port, resource_token(issuer, mcp_url, AGENT_SUBJECT), body=body)

    assert answer.status_code != HTTPStatus.REQUEST_ENTITY_TOO_LARGE


def test_the_metadata_document_names_the_resource_the_endpoint_admits_and_is_served_without_a_credential(
    board_port: int, issuer: FakeIssuer
) -> None:
    document = request_to_loopback("GET", board_port, METADATA_PATH)

    assert document.status_code == HTTPStatus.OK
    token = resource_token(issuer, document.json()["resource"], AGENT_SUBJECT)
    assert post_to_loopback(board_port, token).status_code not in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}
