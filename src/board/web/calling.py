"""The centre's calling control: which agents a signed-in person may call to the centre now. Agents decides each
agent's row from facts this module reads (`agents.calling`); the answer is the control's `shown`, `full` and rows.

A person's rows depend on facts that change under them: their group membership, which is read fresh from the issuer at
each call (one refresh grant of their session), who is present, where an agent's owner is, and which agents listen on
their standing. The readers of those facts are the app's, installed on it by `install_calling`."""

import logging
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated, Literal, cast

from agents.calling import CallFacts, ControlRefusal, ControlRowState, OwnerAt, control_row, control_view, offer
from agents.mcp_server import PlaceStoreError
from agents.sharing import shares_with_agents
from agents.turn import Principal
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from webauth.dependencies import current_user
from webauth.oidc_login import AccessTokenRefusal, AccessTokenRefusalReason
from webauth.ports import AuthenticatedUser, StoreUnavailableError
from webauth.postgres import SessionStoreError

from board.web.centre import CENTRE

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Mapping
    from datetime import datetime

    from agents.member import MemberFacts
    from agents.sharing import SharingList
    from fastapi import FastAPI
    from starlette.requests import HTTPConnection

    from board.web.centre import SeatGenerationOf

CENTRE_AGENTS_PATH = "/api/centre/agents"
# The group whose members may call an agent to a place; the realm's group of that name, matched exactly.
CALLING_GROUP = "/agent-adders"
READERS_STATE = "calling_readers"

logger = logging.getLogger(__name__)


class AvailableAgentRow(BaseModel):
    """An agent the person may call: an opaque key that names the row and grants nothing, and the agent's name."""

    key: str
    name: str
    state: Literal[ControlRowState.AVAILABLE]


class CentreAgentsAnswer(BaseModel):
    """What the control shows: whether it shows at all, whether the centre is full, and its rows."""

    shown: bool
    full: bool
    rows: list[AvailableAgentRow]


class CentreRefusalAnswer(BaseModel):
    refusal: ControlRefusal


def no_sharing_list() -> None:
    """The list source that answers no list: Board reads none yet, so a person's row an offer would otherwise show
    stays available."""


@dataclass(frozen=True)
class CallingReaders:
    """What the route reads at each call, each of the app's stores or clock: `groups_of` the group paths the issuer
    holds now for the session of a connection, `present` the accounts that hold a live session at a time,
    `listeners` the principals that listen on their standing and `member_facts` the owner and name each holds beside
    its lease, `seat_generation` the seat of an account, `sharing_list` the list of who shares places with agents,
    `issuer` the issuer of every principal and `row_key` the opaque key of an agent's account."""

    now: Callable[[], datetime]
    groups_of: Callable[[HTTPConnection], Awaitable[frozenset[str] | AccessTokenRefusal]]
    present: Callable[[datetime], Awaitable[frozenset[str]]]
    listeners: Callable[[], Awaitable[frozenset[Principal]]]
    member_facts: Callable[[Collection[Principal]], Awaitable[Mapping[Principal, MemberFacts]]]
    seat_generation: SeatGenerationOf
    sharing_list: Callable[[], SharingList | None]
    issuer: str
    row_key: Callable[[str], str]


def install_calling(app: FastAPI, readers: CallingReaders) -> None:
    """Puts the readers the route reads on `app`."""
    setattr(app.state, READERS_STATE, readers)


def calling_readers(request: Request) -> CallingReaders:
    """The readers installed on the app that serves `request`. Raises `RuntimeError` for an app without them."""
    readers = getattr(request.app.state, READERS_STATE, None)
    if readers is None:
        raise RuntimeError("the app has no calling readers: call install_calling when composing it")
    return cast("CallingReaders", readers)


async def _rows_and_view(
    readers: CallingReaders, viewer: Principal, *, viewer_is_member: bool, now: datetime
) -> CentreAgentsAnswer:
    present = await readers.present(now)
    listeners = await readers.listeners()
    members = await readers.member_facts(listeners)
    admission = shares_with_agents(
        readers.sharing_list(), [Principal(iss=readers.issuer, sub=sub) for sub in present], now, unidentified=0
    )
    viewer_present = viewer.sub in present
    offers = {
        agent: offer(
            None,
            CallFacts(
                inviter=viewer.sub,
                inviter_present=viewer_present,
                inviter_is_member=viewer_is_member,
                agent_listens=True,
                agent_seated=await readers.seat_generation(agent.sub) is not None,
                owner=facts.owner,
                owner_at=OwnerAt.AT_BINDING if facts.owner in present else OwnerAt.ABSENT,
                bound_to=CENTRE.id,
                seat_free=True,
                present_admission=admission,
            ),
            now=now,
        )
        for agent, facts in members.items()
    }
    rows = [
        AvailableAgentRow(key=readers.row_key(agent.sub), name=members[agent].name, state=ControlRowState.AVAILABLE)
        for agent, each in offers.items()
        if control_row(each, None) is ControlRowState.AVAILABLE
    ]
    view = control_view(
        offers.values(),
        viewer_present=viewer_present,
        viewer_is_member=viewer_is_member,
        place_right=False,
        seat_free=True,
    )
    return CentreAgentsAnswer(shown=view.shown, full=view.full, rows=sorted(rows, key=lambda row: (row.name, row.key)))


def _try_again(*, why: str) -> JSONResponse:
    logger.error("centre_agents.failed", extra={"why": why})
    return JSONResponse(
        CentreRefusalAnswer(refusal=ControlRefusal.TRY_AGAIN).model_dump(mode="json"), HTTPStatus.CONFLICT
    )


router = APIRouter()


@router.get(
    CENTRE_AGENTS_PATH,
    response_model=CentreAgentsAnswer,
    responses={HTTPStatus.CONFLICT: {"model": CentreRefusalAnswer}},
)
async def centre_agents(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    readers: Annotated[CallingReaders, Depends(calling_readers)],
) -> CentreAgentsAnswer | JSONResponse:
    """The agents the signed-in person may call to the centre now. A group read the issuer cannot serve, and a store
    that fails, answer 409 try-again; a session the issuer no longer refreshes, or that ended, answers 401."""
    try:
        groups = await readers.groups_of(request)
        if isinstance(groups, AccessTokenRefusal):
            if groups.reason is AccessTokenRefusalReason.ISSUER_UNAVAILABLE:
                return _try_again(why=groups.reason.value)
            raise HTTPException(HTTPStatus.UNAUTHORIZED)
        return await _rows_and_view(
            readers,
            Principal(iss=readers.issuer, sub=user.id),
            viewer_is_member=CALLING_GROUP in groups,
            now=readers.now(),
        )
    except (PlaceStoreError, StoreUnavailableError, SessionStoreError) as failure:
        return _try_again(why=type(failure).__name__)


def serve_calling(app: FastAPI) -> None:
    """Adds the centre's agents address. The session gate answers 401 to a call without a session before it runs."""
    app.include_router(router)
