"""Board's MCP endpoint at `/mcp`, for the agent accounts of the realm: the resource webauth guards, the front that
serves it and the lifespan that keeps the front running. Webauth's bearer gate, which `create_app` builds from this
resource, decides who gets in, before any route; the front answers only those it admitted. It serves the centre's
window (`board.web.centre`) to the account seated there, on the seat reader the store supplies, and declares the `ask`
tool (`board.web.ask`), which keeps a card through the keeper the store supplies. An agent account exists from its
admission, also when the endpoint then refuses its request. The store is synchronous, so the front reaches it on a
worker thread. Its listens and wakes live in the place store, which the front's subscription follows from the start; the
start is refused when the store refuses that."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agents.mcp_server import Caller, McpPersonFront, PlaceStoreError, ResourceChanges
from agents.mcp_wire import MCP_ENDPOINT_PATH, Scope
from agents.turn import Principal
from starlette.requests import HTTPConnection
from starlette.routing import Route
from webauth.config import WebAuthSettingError
from webauth.middleware.bearer_gate import ProtectedResource, resource_person
from webauth.policies import AuthorizedParties
from webauth.ports import AccountKind

from board.config.secret_files import StartRefusedError
from board.config.settings import REDIS_URL_SETTING
from board.host.sign_in import refused_setting
from board.web.ask import KeepsCard, ask_tool
from board.web.centre import CentreResources

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

    from agents.mcp_server import PlaceStore, ResolvePerson
    from fastapi import FastAPI

    from board.config.settings import RealmSettings, SignInSettings
    from board.host.session_sweep import Lifespan


START_REFUSAL_STATE = "start_refusal"


def start_refusal(app: FastAPI) -> StartRefusedError | None:
    """The refusal the app's lifespan ended its start with, which a server that exits on a failed lifespan hides."""
    return getattr(app.state, START_REFUSAL_STATE, None)


@dataclass(frozen=True)
class McpMount:
    """The front, the changes it follows and the resource whose callers the bearer gate admits; the front serves only
    while the lifespan of `serving_while` runs."""

    front: McpPersonFront
    changes: ResourceChanges
    resource: ProtectedResource

    def add_route(self, app: FastAPI) -> None:
        """The exact route of the endpoint; the gate has decided before the app routes."""
        app.router.routes.append(Route(MCP_ENDPOINT_PATH, endpoint=self.front))

    def alive(self) -> bool:
        """Whether the front still hears changes; a front that does not is restarted, not waited for."""
        return not self.changes.dead

    def serving_while(self, lifespan: Lifespan | None) -> Lifespan:
        """`lifespan`, with the front running for as long as it runs. The start is refused when the place store
        refuses the front's subscription or does not confirm it in time, and the refusal stays on the app for
        `start_refusal`."""

        @asynccontextmanager
        async def serving(app: FastAPI) -> AsyncGenerator[None]:
            async with AsyncExitStack() as stack:
                if lifespan is not None:
                    await stack.enter_async_context(lifespan(app))
                try:
                    await stack.enter_async_context(self.front.running())
                except PlaceStoreError:
                    refusal = StartRefusedError(
                        f"{REDIS_URL_SETTING} names a Redis that refuses the subscription or does not confirm it"
                    )
                    setattr(app.state, START_REFUSAL_STATE, refusal)
                    raise refusal from None
                yield

        return serving


def _resolve_caller(issuer: str) -> ResolvePerson:
    def resolve_caller(scope: Scope) -> Caller:
        person = resource_person(HTTPConnection(scope))
        return Caller(Principal(iss=issuer, sub=person.id), agent_account=person.kind is AccountKind.AGENT)

    return resolve_caller


def _on_a_thread[**Arguments, Result](function: Callable[Arguments, Result]) -> Callable[Arguments, Awaitable[Result]]:
    """`function`, run on a worker thread so the event loop only awaits it."""

    async def on_a_thread(*arguments: Arguments.args, **keywords: Arguments.kwargs) -> Result:
        return await asyncio.to_thread(function, *arguments, **keywords)

    return on_a_thread


def build_mcp(
    settings: SignInSettings,
    realm: RealmSettings,
    seat_generation: Callable[[str], str | None],
    keep_card: KeepsCard[bool],
    place_store: PlaceStore,
) -> McpMount:
    """The mount for the realm's names. The front reads a seat through `seat_generation` and keeps a card through
    `keep_card`, each on a worker thread, and follows the listens and wakes of `place_store`. Raises
    `StartRefusedError` naming the setting webauth refuses."""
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

    changes = ResourceChanges(place_store)
    front = McpPersonFront(
        [ask_tool(_on_a_thread(keep_card))],
        resolve_person=_resolve_caller(settings.oidc_issuer),
        resources=CentreResources(_on_a_thread(seat_generation)),
        changes=changes,
    )
    return McpMount(front, changes, resource)
