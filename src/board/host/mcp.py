"""Board's MCP endpoint at `/mcp`, for the agent accounts of the realm: the resource webauth guards, the front that
serves it and the lifespan that keeps the front and the leases of its members running. Webauth's bearer gate, which
`create_app` builds from this resource, decides who gets in, before any route; the front answers only those it
admitted. It serves the centre's standing to every agent account and its window (`board.web.centre`) to the account
seated there, on the book of calls the store supplies, which holds the seats too, and declares the `ask` tool
(`board.web.ask`), which keeps a card through the keeper the store supplies, the `report_waiting` tool
(`board.web.report`), which removes an account's cards that no longer wait and keeps its report, and the tools that
answer an invitation, `accept_invitation` and `decline_invitation` (`board.web.invitation`). An agent account exists
from its admission, also when the endpoint then refuses its request. The store is synchronous, so the front reaches it
on a worker thread. Its listens and wakes live in the place store, which the front's subscription follows from the
start; the start is refused when the store refuses that. Every request the front admits from an agent renews the agent's
lease in the same store, with the owner and the name its token states; a request the front refuses renews none. The
front reads the list of who shares places with agents from a source its lifespan runs, and before that source's first
list every request it would admit is answered with an empty 503."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agents.mcp_server import Caller, MemberLeases, PlaceStoreError
from agents.mcp_server.listen import ResourceChanges
from agents.mcp_server.person import McpPersonFront
from agents.mcp_wire import MCP_ENDPOINT_PATH, Scope
from agents.member import MemberFacts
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
from board.web.centre import CentreActs, CentreResources, FirstList
from board.web.invitation import accept_invitation_tool, decline_invitation_tool
from board.web.report import KeepsReport, report_tool

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable
    from datetime import datetime

    from agents.mcp_server import AdmittedCall, AgentPlaceStore, ResolvePerson
    from fastapi import FastAPI

    from board.config.settings import RealmSettings, SignInSettings
    from board.host.session_sweep import Lifespan
    from board.host.sharing_list import CentreSharingList
    from board.web.centre import OnTheCentreBook, PresentAt


START_REFUSAL_STATE = "start_refusal"
END_LISTENS_STATE = "end_listens"


def start_refusal(app: FastAPI) -> StartRefusedError | None:
    """The refusal the app's lifespan ended its start with, which a server that exits on a failed lifespan hides."""
    return getattr(app.state, START_REFUSAL_STATE, None)


def end_listens(app: FastAPI) -> None:
    """Completes every open listen of the app's front as at its time limit, and every later one at once. Only for an app
    whose lifespan has started, on the front's event loop."""
    getattr(app.state, END_LISTENS_STATE)()


@dataclass(frozen=True)
class McpMount:
    """The front, the changes it follows, the leases of its members, what an act on the book reads and runs, the
    resource whose callers the bearer gate admits and the source of the sharing list; the front serves, the leases lapse
    and the list is fetched only while the lifespan of `serving_while` runs."""

    front: McpPersonFront
    changes: ResourceChanges
    leases: MemberLeases
    acts: CentreActs
    resource: ProtectedResource
    sharing_list: CentreSharingList

    def add_route(self, app: FastAPI) -> None:
        """The exact route of the endpoint; the gate has decided before the app routes."""
        app.router.routes.append(Route(MCP_ENDPOINT_PATH, endpoint=self.front))

    def alive(self) -> bool:
        """Whether the front still hears changes, the leases still lapse and the list is still fetched; a pod where one
        has stopped is restarted, not waited for."""
        return not self.changes.dead and not self.leases.dead and not self.sharing_list.dead

    def serving_while(self, lifespan: Lifespan) -> Lifespan:
        """`lifespan`, with the source of the sharing list, the front and the lapse service of the leases running for as
        long as it runs. The start is refused when the place store refuses the front's subscription or does not confirm
        it in time, and the refusal stays on the app for `start_refusal`."""

        @asynccontextmanager
        async def serving(app: FastAPI) -> AsyncGenerator[None]:
            async with AsyncExitStack() as stack:
                await stack.enter_async_context(lifespan(app))
                await stack.enter_async_context(self.sharing_list.running())
                try:
                    await stack.enter_async_context(self.front.running())
                except PlaceStoreError:
                    refusal = StartRefusedError(
                        f"{REDIS_URL_SETTING} names a Redis that refuses the subscription or does not confirm it"
                    )
                    setattr(app.state, START_REFUSAL_STATE, refusal)
                    raise refusal from None
                await stack.enter_async_context(self.leases.running())
                setattr(app.state, END_LISTENS_STATE, self.changes.end_listens)
                yield

        return serving


def _resolve_caller(issuer: str) -> ResolvePerson:
    def resolve_caller(scope: Scope) -> Caller:
        person = resource_person(HTTPConnection(scope))
        return Caller(Principal(iss=issuer, sub=person.id), agent_account=person.kind is AccountKind.AGENT)

    return resolve_caller


def on_a_thread[**Arguments, Result](function: Callable[Arguments, Result]) -> Callable[Arguments, Awaitable[Result]]:
    """`function`, run on a worker thread so the event loop only awaits it."""

    async def awaiting(*arguments: Arguments.args, **keywords: Arguments.kwargs) -> Result:
        return await asyncio.to_thread(function, *arguments, **keywords)

    return awaiting


async def _lapse_unseats_nobody(_principal: Principal, _generation: str) -> None:
    """A lapsed lease ends no seat: Board seats an agent only by its own row."""


def _on_admission(leases: MemberLeases, sharing_list: CentreSharingList) -> AdmittedCall:
    """The hook of each request the front admits. It renews an agent's lease with the owner and the name its verified
    token states; a person's token carries neither and renews nothing. While the sharing list is awaited it refuses the
    request before it renews."""

    async def renew(caller: Caller, scope: Scope) -> None:
        if sharing_list.current() is FirstList.AWAITED:
            raise PlaceStoreError("no sharing list yet")
        agent = resource_person(HTTPConnection(scope)).agent
        if agent is not None:
            await leases.renew(caller.principal, MemberFacts(owner=agent.owner, name=agent.name))

    return renew


def build_mcp(
    settings: SignInSettings,
    realm: RealmSettings,
    keep_card: KeepsCard[bool],
    keep_report: KeepsReport[int],
    place_store: AgentPlaceStore,
    now: Callable[[], datetime],
    present: PresentAt,
    sharing_list: CentreSharingList,
    on_the_book: OnTheCentreBook,
) -> McpMount:
    """The mount for the realm's names. The front keeps a card through `keep_card` and a report through `keep_report`,
    each on a worker thread, follows the listens and wakes of `place_store` and keeps its agents' leases there; `now` is
    the app's clock, `present` tells who holds a live session, `sharing_list` is the source of who shares places with
    agents and `on_the_book` runs an act on the book of calls and seats, which the front's standing and the answers to
    an invitation settle and whose changes wake the listens of `place_store`. Raises `StartRefusedError` naming the
    setting webauth refuses."""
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
    leases = MemberLeases(place_store, lease_ended=_lapse_unseats_nobody)
    acts = CentreActs(now, present, sharing_list.current, on_the_book, changes.changed, settings.oidc_issuer)
    front = McpPersonFront(
        [
            ask_tool(on_a_thread(keep_card)),
            report_tool(on_a_thread(keep_report), now),
            accept_invitation_tool(acts, leases),
            decline_invitation_tool(acts),
        ],
        resolve_person=_resolve_caller(settings.oidc_issuer),
        resources=CentreResources(acts),
        changes=changes,
        admitted=_on_admission(leases, sharing_list),
    )
    return McpMount(front, changes, leases, acts, resource, sharing_list)
