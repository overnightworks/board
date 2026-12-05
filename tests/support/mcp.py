"""The tokens a client brings to Board's MCP endpoint, signed by the issuer that runs in the test."""

import asyncio
import json
from http import HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx2
from agents.mcp_client import open_member_session
from agents.mcp_wire import MCP_ENDPOINT_PATH, PROTOCOL_VERSION, PROTOCOL_VERSION_HEADER
from mcp.shared.inbound import MCP_METHOD_HEADER
from mcp_types import CLIENT_CAPABILITIES_META_KEY, PROTOCOL_VERSION_META_KEY
from pydantic import SecretStr

from tests.support.access_token import access_token
from tests.support.loopback import LOOPBACK_HOST, ToLoopback
from tests.support.sign_in import AGENT_GROUP, MCP_GROUP, MCP_SCOPE, PUBLIC_ORIGIN

if TYPE_CHECKING:
    from collections.abc import Mapping
    from contextlib import AbstractAsyncContextManager

    from agents.mcp_client import MemberSession
    from agents.mcp_client.results import Relayed
    from agents.member import CallMeta, PlaceRef, PlaceWindow, RelayedCallRefusal
    from agents.tools import ToolDeclaration, ToolOutcome
    from agents.turn import JsonObject
    from webauth_testing import FakeIssuer

DISCOVER = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}})
AGENT_CLIENT_ID = "agent-mozart"
AGENT_SUBJECT = "agent-subject"
METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"


def resource_token(issuer: FakeIssuer, url: str, subject: str, claims: Mapping[str, object] | None = None) -> str:
    """The access token of an agent's own client for the resource at `url`, as the realm signs it; `claims` replace its
    members."""
    return access_token(
        issuer,
        {
            "aud": url,
            "sub": subject,
            "azp": AGENT_CLIENT_ID,
            "scope": MCP_SCOPE,
            "groups": [AGENT_GROUP, MCP_GROUP],
            "agent_owner": "owner-account",
            "agent_name": "Mozart",
            **(claims or {}),
        },
    )


def request_to_loopback(
    method: str, port: int, path: str, token: str | None = None, *, content: str | bytes | None = None, **headers: str
) -> httpx2.Response:
    """A request to Board, which listens on loopback `port` and answers to its public origin's host."""
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return httpx2.request(
        method,
        f"http://{LOOPBACK_HOST}:{port}{path}",
        content=content,
        headers={"Host": urlsplit(PUBLIC_ORIGIN).netloc, **headers},
    )


def post_to_loopback(
    port: int, token: str | None = None, *, body: str | bytes = DISCOVER, **headers: str
) -> httpx2.Response:
    """A POST of `body` to Board's MCP endpoint."""
    return request_to_loopback(
        "POST", port, MCP_ENDPOINT_PATH, token, content=body, **{"Content-Type": "application/json", **headers}
    )


def member_session_on_loopback(port: int, url: str, token: str) -> AbstractAsyncContextManager[MemberSession]:
    """A member session that discovers the endpoint at `url` with `token`, over Board's loopback `port`."""
    return open_member_session(url, lambda: SecretStr(token), transport=ToLoopback(port))


def tools_declared_to(port: int, url: str, token: str) -> tuple[ToolDeclaration, ...]:
    """The tools the endpoint declares to a member session that discovered it with `token`."""

    async def declared() -> tuple[ToolDeclaration, ...]:
        async with member_session_on_loopback(port, url, token) as session:
            return await session.declared_tools()

    return asyncio.run(declared())


def tool_called_by(
    port: int, url: str, token: str, name: str, arguments: JsonObject, meta: CallMeta | None
) -> ToolOutcome | Relayed[ToolOutcome] | RelayedCallRefusal:
    """The answer to the call of tool `name` from a member session that discovered the endpoint with `token`: the
    tool's outcome for a call without a meta, else what the front relayed or refused."""

    async def call() -> ToolOutcome | Relayed[ToolOutcome] | RelayedCallRefusal:
        async with member_session_on_loopback(port, url, token) as session:
            if meta is None:
                return await session.invoke(name, arguments)
            return await session.invoke(name, arguments, meta=meta)

    return asyncio.run(call())


def window_read_by(port: int, url: str, token: str, place: PlaceRef) -> PlaceWindow | None:
    """The window of `place` as a member session that discovered the endpoint with `token` reads it, or none when the
    app shows it to that member no more."""

    async def read() -> PlaceWindow | None:
        async with member_session_on_loopback(port, url, token) as session:
            return await session.read_place(place)

    return asyncio.run(read())


def resources_listed_to(port: int, token: str) -> list[str]:
    """The addresses `resources/list` answers `token`'s bearer with."""
    method = "resources/list"
    meta: dict[str, object] = {PROTOCOL_VERSION_META_KEY: PROTOCOL_VERSION, CLIENT_CAPABILITIES_META_KEY: {}}
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {"_meta": meta}}
    answer = post_to_loopback(
        port, token, body=json.dumps(body), **{PROTOCOL_VERSION_HEADER: PROTOCOL_VERSION, MCP_METHOD_HEADER: method}
    )
    assert answer.status_code == HTTPStatus.OK, answer.text
    return [resource["uri"] for resource in answer.json()["result"]["resources"]]
