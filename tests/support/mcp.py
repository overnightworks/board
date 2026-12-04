"""The tokens a client brings to Board's MCP endpoint, signed by the issuer that runs in the test."""

import asyncio
import json
import time
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx2
from agents.mcp_client import open_member_session
from agents.mcp_wire import MCP_ENDPOINT_PATH
from pydantic import SecretStr

from tests.support.loopback import LOOPBACK_HOST, ToLoopback
from tests.support.sign_in import AGENT_GROUP, ISSUER_URL, MCP_GROUP, MCP_SCOPE, PUBLIC_ORIGIN

if TYPE_CHECKING:
    from collections.abc import Mapping

    from webauth_testing import FakeIssuer

TOKEN_LIFETIME_SECONDS = 300
DISCOVER = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}})
AGENT_CLIENT_ID = "agent-mozart"
AGENT_SUBJECT = "agent-subject"
METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"


def resource_token(issuer: FakeIssuer, url: str, subject: str, claims: Mapping[str, object] | None = None) -> str:
    """The access token of an agent's own client for the resource at `url`, as the realm signs it; `claims` replace its
    members."""
    now = int(time.time())
    return issuer.sign(
        {
            "iss": ISSUER_URL,
            "aud": url,
            "sub": subject,
            "azp": AGENT_CLIENT_ID,
            "iat": now,
            "exp": now + TOKEN_LIFETIME_SECONDS,
            "jti": f"token-of-{subject}",
            "scope": MCP_SCOPE,
            "groups": [AGENT_GROUP, MCP_GROUP],
            "agent_owner": "owner-account",
            "agent_name": "Mozart",
            **(claims or {}),
        },
        header={"typ": "at+jwt"},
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


def tools_declared_to(port: int, url: str, token: str) -> tuple[object, ...]:
    """The tools the endpoint declares to a member session that discovered it with `token`."""

    async def declared() -> tuple[object, ...]:
        async with open_member_session(url, lambda: SecretStr(token), transport=ToLoopback(port)) as session:
            return await session.declared_tools()

    return asyncio.run(declared())
