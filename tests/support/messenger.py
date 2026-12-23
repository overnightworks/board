"""What `board-messenger` meets in a test: a stand-in for the realm's token endpoint, which grants the tokens the
issuer that runs in the test signs, and the environment that points the messenger at it."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import parse_qs

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from board.config.settings import MESSENGER_PREFIX, setting_name
from tests.support.access_token import TOKEN_LIFETIME_SECONDS
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket, serving_on_loopback
from tests.support.mcp import AGENT_SUBJECT, resource_token
from tests.support.sign_in import MCP_SCOPE

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from pathlib import Path

    from fastapi import Request
    from webauth.testing import FakeIssuer

MESSENGER_CLIENT_ID = "agent-babbage"
MESSENGER_NAME = "Babbage"
TOKEN_PATH = "/token"


@dataclass
class TokenEndpoint:
    """The realm's token endpoint as the messenger sees it. It grants the messenger's client, shown its secret, a token
    for `audience`; `status` makes it refuse every grant and `claims` replace the claims of what it grants."""

    issuer: FakeIssuer
    audience: str
    client_secret: str
    url: str = ""
    status: HTTPStatus = HTTPStatus.OK
    claims: Mapping[str, object] = field(default_factory=dict[str, object])
    secrets_received: list[str] = field(default_factory=list[str])
    granted: list[str] = field(default_factory=list[str])

    async def grant(self, request: Request) -> JSONResponse:
        form = {name: values[0] for name, values in parse_qs((await request.body()).decode()).items()}
        self.secrets_received.append(form["client_secret"])
        if self.status is not HTTPStatus.OK:
            return JSONResponse({"error": "refused"}, status_code=self.status)
        asked = (form["grant_type"], form["client_id"], form["client_secret"], form["scope"])
        if asked != ("client_credentials", MESSENGER_CLIENT_ID, self.client_secret, MCP_SCOPE):
            return JSONResponse({"error": "invalid_client"}, status_code=HTTPStatus.UNAUTHORIZED)
        claims = {"azp": MESSENGER_CLIENT_ID, "agent_name": MESSENGER_NAME, **self.claims}
        token = resource_token(self.issuer, self.audience, AGENT_SUBJECT, claims)
        self.granted.append(token)
        return JSONResponse({"access_token": token, "token_type": "Bearer", "expires_in": TOKEN_LIFETIME_SECONDS})


@contextmanager
def token_endpoint(issuer: FakeIssuer, audience: str, client_secret: str) -> Generator[TokenEndpoint]:
    """The stand-in served on loopback, its `url` naming it, while the block runs."""
    endpoint = TokenEndpoint(issuer, audience, client_secret)
    app = FastAPI()
    app.add_route(TOKEN_PATH, endpoint.grant, methods=["POST"])
    with bound_loopback_socket() as listener, serving_on_loopback(app, listener):
        endpoint.url = f"http://{LOOPBACK_HOST}:{listener.getsockname()[1]}{TOKEN_PATH}"
        yield endpoint


def messenger_environment(origin: str, endpoint: TokenEndpoint, directory: Path) -> dict[str, str]:
    """The environment `board-messenger` reads for the Board at `origin`, with the secret the endpoint expects in a
    file of `directory`."""
    secret_file = directory / "centre-client.secret"
    secret_file.write_text(endpoint.client_secret + "\n")
    values = {
        "origin": origin,
        "token_endpoint": endpoint.url,
        "client_id": MESSENGER_CLIENT_ID,
        "scope": MCP_SCOPE,
        "client_secret_file": str(secret_file),
    }
    return {setting_name(name, MESSENGER_PREFIX): value for name, value in values.items()}
