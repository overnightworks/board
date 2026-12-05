"""Board's MCP endpoint at `/mcp`, for the agent accounts of the realm: the resource webauth guards, the front that
serves it and the lifespan that keeps the front running. Webauth's bearer gate, which `create_app` builds from this
resource, decides who gets in, before any route; the front answers only those it admitted. It serves the centre's
window (`board.web.centre`) to the account seated there, on the seat reader the store supplies, and declares no tool
yet."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agents.mcp_server import Caller, McpPersonFront
from agents.mcp_wire import MCP_ENDPOINT_PATH, Scope
from agents.turn import Principal
from starlette.requests import HTTPConnection
from starlette.routing import Route
from webauth.config import WebAuthSettingError
from webauth.middleware.bearer_gate import ProtectedResource, resource_person
from webauth.policies import AuthorizedParties
from webauth.ports import AccountKind

from board.host.sign_in import refused_setting
from board.web.centre import CentreResources

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from agents.mcp_server import ResolvePerson
    from fastapi import FastAPI

    from board.config.settings import RealmSettings, SignInSettings
    from board.host.session_sweep import Lifespan


HTTPS_SCHEME_PREFIX = "https://"


@dataclass(frozen=True)
class McpMount:
    """The front, and the resource whose callers the bearer gate admits; the front serves only while the lifespan of
    `serving_while` runs."""

    front: McpPersonFront
    resource: ProtectedResource

    def add_route(self, app: FastAPI) -> None:
        """The exact route of the endpoint; the gate has decided before the app routes."""
        app.router.routes.append(Route(MCP_ENDPOINT_PATH, endpoint=self.front))

    def serving_while(self, lifespan: Lifespan | None) -> Lifespan:
        """`lifespan`, with the front running for as long as it runs."""

        @asynccontextmanager
        async def serving(app: FastAPI) -> AsyncGenerator[None]:
            async with AsyncExitStack() as stack:
                if lifespan is not None:
                    await stack.enter_async_context(lifespan(app))
                await stack.enter_async_context(self.front.running())
                yield

        return serving


def _resolve_caller(issuer: str) -> ResolvePerson:
    def resolve_caller(scope: Scope) -> Caller:
        person = resource_person(HTTPConnection(scope))
        return Caller(Principal(iss=issuer, sub=person.id), agent_account=person.kind is AccountKind.AGENT)

    return resolve_caller


def build_mcp(
    settings: SignInSettings, realm: RealmSettings, seat_generation: Callable[[str], str | None]
) -> McpMount | None:
    """The mount for the realm's names, or none for a public origin over plain http: webauth takes a resource only at
    an https address, and that origin names a local run, which no client of the realm reaches. The front reads a seat
    through `seat_generation` on a worker thread, since the store is synchronous. Raises `StartRefusedError` naming the
    setting webauth refuses."""
    if not settings.public_origin.startswith(HTTPS_SCHEME_PREFIX):
        return None
    try:
        resource = ProtectedResource(
            url=f"{settings.public_origin}{MCP_ENDPOINT_PATH}",
            scope=realm.mcp_scope,
            required_group=realm.mcp_group,
            agent_group=realm.agent_group,
            authorized_parties=AuthorizedParties(frozenset({realm.mcp_client_id})),
        )
    except WebAuthSettingError as refusal:
        raise refused_setting(refusal) from None

    async def seat_generation_on_a_thread(account_id: str) -> str | None:
        return await asyncio.to_thread(seat_generation, account_id)

    front = McpPersonFront(
        [],
        resolve_person=_resolve_caller(settings.oidc_issuer),
        resources=CentreResources(seat_generation_on_a_thread),
    )
    return McpMount(front, resource)
