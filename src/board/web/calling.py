"""The centre's calling control: which agents a signed-in person may call to the centre now, and the call itself.
Agents decides each agent's row and each call from facts this module reads (`agents.calling`); the answer is the
control's `shown`, `full` and rows, and a refused call answers the control's reason.

A person's rows depend on facts that change under them: their group membership, which is read fresh from the issuer at
each call (one refresh grant of their session), who is present, where an agent's owner is, which agents listen on their
standing, which agents sit, and the book of calls. Every read and every call first settles the book of the listed agents
and writes what changed, under the agents' row locks in one transaction that reads the seats after the locks, then wakes
the agents whose standing changed. The readers of those facts are the app's, installed on it by `install_calling`."""

import logging
from dataclasses import dataclass, replace
from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated, Literal, cast

from agents.calling import (
    CallFacts,
    ControlOutcome,
    ControlRefusal,
    ControlRowState,
    Invited,
    control_refusal,
    control_row,
    control_view,
    invite,
    offer,
    told_outcome,
)
from agents.mcp_server import PlaceStoreError
from agents.turn import Principal
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from webauth.dependencies import current_user
from webauth.oidc_login import AccessTokenRefusal, AccessTokenRefusalReason
from webauth.ports import AuthenticatedUser, StoreUnavailableError
from webauth.postgres import SessionStoreError

from board.web.centre import (
    CENTRE,
    TOLD_FOR,
    CentreActs,
    admission_of,
    new_token,
    owner_at,
    save_changes,
    settle_locked,
    wake_changed_standings,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Mapping
    from datetime import datetime

    from agents.calling import Offer
    from agents.member import MemberFacts
    from agents.sharing import Admission
    from fastapi import FastAPI
    from starlette.requests import HTTPConnection

    from board.web.centre import CentreBook, Change

CENTRE_AGENTS_PATH = "/api/centre/agents"
CENTRE_AGENT_CALL_PATH = f"{CENTRE_AGENTS_PATH}/{{key}}/call"
# The group whose members may call an agent to a place; the realm's group of that name, matched exactly.
CALLING_GROUP = "/agent-adders"
READERS_STATE = "calling_readers"

logger = logging.getLogger(__name__)


class OpenAgentRow(BaseModel):
    """An agent the person may call, or whom the person's call is waiting on: an opaque key that names the row and
    grants nothing, and the agent's name."""

    key: str
    name: str
    state: Literal[ControlRowState.AVAILABLE, ControlRowState.INVITING]


class EndedAgentRow(BaseModel):
    """An agent whose call the person made and that ended without a seat, with how it ended."""

    key: str
    name: str
    state: Literal[ControlRowState.ENDED]
    outcome: ControlOutcome


type AgentRow = Annotated[OpenAgentRow | EndedAgentRow, Field(discriminator="state")]


class CentreAgentsAnswer(BaseModel):
    """What the control shows: whether it shows at all, whether the centre is full, and its rows."""

    shown: bool
    full: bool
    rows: list[AgentRow]


class CentreRefusalAnswer(BaseModel):
    refusal: ControlRefusal


def no_sharing_list() -> None:
    """The list source that answers no list: Board reads none yet, so a person's row an offer would otherwise show
    stays available, and a press answers try-again."""


@dataclass(frozen=True)
class CallingReaders:
    """What the route reads at each call, each of the app's stores: `groups_of` the group paths the issuer holds now for
    the session of a connection, `listeners` the principals that listen on their standing, `member_facts` the owner and
    name each holds beside its lease, `centre` what an act on the centre's book reads and runs, and `row_key` the
    opaque key of an agent's account."""

    groups_of: Callable[[HTTPConnection], Awaitable[frozenset[str] | AccessTokenRefusal]]
    listeners: Callable[[], Awaitable[frozenset[Principal]]]
    member_facts: Callable[[Collection[Principal]], Awaitable[Mapping[Principal, MemberFacts]]]
    centre: CentreActs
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


@dataclass(frozen=True)
class _Reads:
    """What a call reads before its transaction: the time, who is present, each listening agent by its account's id with
    the owner and name its lease carries, the person asking and whether the issuer holds them in the calling group, and
    whether everyone present shares places with agents."""

    now: datetime
    present: frozenset[str]
    members: Mapping[str, MemberFacts]
    viewer: Principal
    viewer_is_member: bool
    admission: Admission


@dataclass(frozen=True)
class _Called:
    """What the one act of a read or a press left: its change, what a call to each agent would be judged on (with the
    seats the act read) and the refusal of the call it decided."""

    change: Change
    facts: Mapping[str, CallFacts]
    refusal: ControlRefusal | None


async def _reads(readers: CallingReaders, viewer: Principal, *, viewer_is_member: bool) -> _Reads:
    centre = readers.centre
    now = centre.now()
    present = await centre.present(now)
    members = await readers.member_facts(await readers.listeners())
    return _Reads(
        now=now,
        present=present,
        members={agent.sub: member for agent, member in members.items()},
        viewer=viewer,
        viewer_is_member=viewer_is_member,
        admission=admission_of(centre.sharing_list(), centre.issuer, present, now),
    )


def _call_facts(reads: _Reads, member: MemberFacts, *, seated: bool) -> CallFacts:
    return CallFacts(
        inviter=reads.viewer.sub,
        inviter_present=reads.viewer.sub in reads.present,
        inviter_is_member=reads.viewer_is_member,
        agent_listens=True,
        agent_seated=seated,
        owner=member.owner,
        owner_at=owner_at(member.owner, reads.present),
        bound_to=CENTRE.id,
        seat_free=True,
        present_admission=reads.admission,
    )


def _settle_and_call(book: CentreBook, reads: _Reads, target: str | None) -> _Called:
    """The one act of a read or a press: settles every listed agent's entry under its lock and reads the seats after
    the locks, then lets the call to `target` open an invitation or refuse, and writes what changed."""
    change = settle_locked(book, list(reads.members), reads.present, reads.now)
    facts = {
        agent: _call_facts(reads, member, seated=agent in change.is_seated) for agent, member in reads.members.items()
    }
    after = dict(change.after)
    refusal = None
    if target is not None:
        decision = invite(after[target], facts[target], invitation_id=new_token(), now=reads.now)
        if isinstance(decision, Invited):
            after[target] = decision.entry
        else:
            refusal = control_refusal(decision)
    save_changes(book, change.after, after)
    return _Called(replace(change, after=after), facts, refusal)


def _row(key: str, name: str, each: Offer, told: ControlOutcome | None) -> AgentRow | None:
    state = control_row(each, told)
    if state is ControlRowState.ENDED and told is not None:
        return EndedAgentRow(key=key, name=name, state=state, outcome=told)
    if state is ControlRowState.AVAILABLE or state is ControlRowState.INVITING:
        return OpenAgentRow(key=key, name=name, state=state)
    return None


async def _answer(
    readers: CallingReaders, viewer: Principal, *, viewer_is_member: bool, pressed: str | None
) -> CentreAgentsAnswer | ControlRefusal:
    """The control after settling the book, with the person's call to the agent whose row key is `pressed` when there
    is one; the reason a call refuses instead of the control."""
    reads = await _reads(readers, viewer, viewer_is_member=viewer_is_member)
    target = next((agent for agent in reads.members if readers.row_key(agent) == pressed), None)
    if pressed is not None and target is None:
        return ControlRefusal.AGENT_UNAVAILABLE
    called = await readers.centre.on_the_book(lambda book: _settle_and_call(book, reads, target))
    await wake_changed_standings(readers.centre.wake, readers.centre.issuer, called.change, now=reads.now)
    if called.refusal is not None:
        return called.refusal
    offers = {agent: offer(entry, called.facts[agent], now=reads.now) for agent, entry in called.change.after.items()}
    rows = [
        row
        for agent, each in offers.items()
        if (
            row := _row(
                readers.row_key(agent),
                reads.members[agent].name,
                each,
                told_outcome(called.change.after[agent], viewer.sub, now=reads.now, told_for=TOLD_FOR),
            )
        )
        is not None
    ]
    view = control_view(
        offers.values(),
        viewer_present=viewer.sub in reads.present,
        viewer_is_member=viewer_is_member,
        place_right=False,
        seat_free=True,
    )
    return CentreAgentsAnswer(shown=view.shown, full=view.full, rows=sorted(rows, key=lambda row: (row.name, row.key)))


def _refused(refusal: ControlRefusal) -> JSONResponse:
    return JSONResponse(CentreRefusalAnswer(refusal=refusal).model_dump(mode="json"), HTTPStatus.CONFLICT)


def _try_again(*, why: str) -> JSONResponse:
    logger.error("centre_agents.failed", extra={"why": why})
    return _refused(ControlRefusal.TRY_AGAIN)


async def _answered(
    request: Request, user: AuthenticatedUser, readers: CallingReaders, *, pressed: str | None
) -> CentreAgentsAnswer | JSONResponse:
    try:
        groups = await readers.groups_of(request)
        if isinstance(groups, AccessTokenRefusal):
            if groups.reason is AccessTokenRefusalReason.ISSUER_UNAVAILABLE:
                return _try_again(why=groups.reason.value)
            raise HTTPException(HTTPStatus.UNAUTHORIZED)
        answer = await _answer(
            readers,
            Principal(iss=readers.centre.issuer, sub=user.id),
            viewer_is_member=CALLING_GROUP in groups,
            pressed=pressed,
        )
    except (PlaceStoreError, StoreUnavailableError, SessionStoreError) as failure:
        return _try_again(why=type(failure).__name__)
    return _refused(answer) if isinstance(answer, ControlRefusal) else answer


router = APIRouter()

_REFUSAL_RESPONSES: dict[int | str, dict[str, object]] = {HTTPStatus.CONFLICT: {"model": CentreRefusalAnswer}}


@router.get(CENTRE_AGENTS_PATH, response_model=CentreAgentsAnswer, responses=_REFUSAL_RESPONSES)
async def centre_agents(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    readers: Annotated[CallingReaders, Depends(calling_readers)],
) -> CentreAgentsAnswer | JSONResponse:
    """The agents the signed-in person may call to the centre now, after the book of calls settles. A group read the
    issuer cannot serve, and a store that fails, answer 409 try-again; a session the issuer no longer refreshes, or
    that ended, answers 401."""
    return await _answered(request, user, readers, pressed=None)


@router.post(CENTRE_AGENT_CALL_PATH, response_model=CentreAgentsAnswer, responses=_REFUSAL_RESPONSES)
async def call_centre_agent(
    key: str,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    readers: Annotated[CallingReaders, Depends(calling_readers)],
) -> CentreAgentsAnswer | JSONResponse:
    """The signed-in person's call of the agent whose row key is `key` to the centre, answered with the control after
    it. The agent's invitation opens, or stands when the person's own stands, in one transaction under the agent's row
    lock. A refused call answers 409 with the control's reason: agent-unavailable for a key no listening agent has,
    and every other reason `agents.calling` gives; try-again also for a failed read, as `GET` answers."""
    return await _answered(request, user, readers, pressed=key)


def serve_calling(app: FastAPI) -> None:
    """Adds the centre's agents address and its call. The session gate answers 401 to a call without a session before
    it runs, and webauth's origin check refuses a cross-origin call."""
    app.include_router(router)
