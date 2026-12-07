"""The centre's calling control: which agents a signed-in person may call to the centre now or send away from it, and
the call and the send-away themselves. Agents decides each agent's row and each press from facts this module reads
(`agents.calling`); the answer is the control's `shown`, `full` and rows, and a refused press answers the control's
reason.

A person's rows depend on facts that change under them: their group membership, which is read fresh from the issuer at
each call (one refresh grant of their session), who is present, where an agent's owner is, which agents listen on their
standing, which agents sit, and the book of calls. The control lists the agents that listen and the agents that sit,
each seated one by the name its seat keeps. Every read and every press first settles the book of the listed agents and
writes what changed, under the agents' row locks in one transaction that reads the seats after the locks, then wakes
the agents whose standing changed; a send-away removes the seat in that transaction. The readers of those facts are the
app's, installed on it by `install_calling`."""

import logging
from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated, Literal, cast

from agents.calling import (
    CallFacts,
    ControlOutcome,
    ControlRefusal,
    ControlRowState,
    Invited,
    InviteRefusal,
    OfferState,
    SeatedFacts,
    after_send_away,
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
    deciding,
    new_token,
    owner_at,
    save_changes,
    sending_away,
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

    from board.web.centre import CentreBook, Change, Seat

CENTRE_AGENTS_PATH = "/api/centre/agents"
CENTRE_AGENT_CALL_PATH = f"{CENTRE_AGENTS_PATH}/{{key}}/call"
CENTRE_AGENT_SEND_AWAY_PATH = f"{CENTRE_AGENTS_PATH}/{{key}}/send-away"
# The group whose members may call an agent to a place; the realm's group of that name, matched exactly.
CALLING_GROUP = "/agent-adders"
READERS_STATE = "calling_readers"

logger = logging.getLogger(__name__)


class OpenAgentRow(BaseModel):
    """An agent the person may call, whom the person's call is waiting on, or that sits where the person may send it
    away: an opaque key that names the row and grants nothing, and the agent's name."""

    key: str
    name: str
    state: Literal[ControlRowState.AVAILABLE, ControlRowState.INVITING, ControlRowState.HERE]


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


class Press(StrEnum):
    """What a person does to the agent of a row: calls it to the centre or sends it away from it."""

    CALL = "call"
    SEND_AWAY = "send-away"


@dataclass(frozen=True)
class _Pressed:
    """A press: what the person does, to the agent whose row key it is."""

    kind: Press
    key: str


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
    """What a press or a read gets before its transaction: the time, who is present, each listening agent by its
    account's id with the owner and name its lease carries, the person asking and whether the issuer holds them in the
    calling group, and whether everyone present shares places with agents."""

    now: datetime
    present: frozenset[str]
    members: Mapping[str, MemberFacts]
    viewer: Principal
    viewer_is_member: bool
    admission: Admission


@dataclass(frozen=True)
class _Pressing:
    """What the one act of a read or a press left: its change (with the seats it read) and the refusal of the press it
    decided."""

    change: Change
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


def _call_facts(reads: _Reads, agent: str, seats: Mapping[str, Seat]) -> CallFacts:
    """What a call to `agent` is judged on: it listens when its standing says so, and its owner is the one its lease
    carries, or its seat's when it sits and does not listen."""
    member = reads.members.get(agent)
    owner = seats[agent].owner if member is None else member.owner
    return CallFacts(
        inviter=reads.viewer.sub,
        inviter_present=reads.viewer.sub in reads.present,
        inviter_is_member=reads.viewer_is_member,
        agent_listens=member is not None,
        agent_seated=agent in seats,
        owner=owner,
        owner_at=owner_at(owner, reads.present),
        bound_to=CENTRE.id,
        seat_free=True,
        present_admission=reads.admission,
    )


def _seated_facts(reads: _Reads, seat: Seat) -> SeatedFacts:
    return SeatedFacts(
        viewer_present=reads.viewer.sub in reads.present,
        viewer_is_member=reads.viewer_is_member,
        viewer_is_owner=seat.owner == reads.viewer.sub,
        place_right=False,
    )


def _seats_after(change: Change) -> Mapping[str, Seat]:
    return {agent: seat for agent, seat in change.seats.items() if agent in change.is_seated}


def _facts(reads: _Reads, seats: Mapping[str, Seat]) -> Mapping[str, CallFacts | SeatedFacts]:
    """What a press is judged on for each listed agent: a seated one by its seat, a listening one by the call."""
    called = {agent: _call_facts(reads, agent, seats) for agent in reads.members if agent not in seats}
    return called | {agent: _seated_facts(reads, seat) for agent, seat in seats.items()}


def _call(reads: _Reads, change: Change, target: str) -> tuple[Change, ControlRefusal | None]:
    """The call to `target`: its invitation opens, or the call refuses as agents says, a seated agent included."""
    facts = _call_facts(reads, target, _seats_after(change))
    decision = invite(change.after[target], facts, invitation_id=new_token(), now=reads.now)
    if isinstance(decision, Invited):
        return deciding(change, target, decision.entry), None
    return change, control_refusal(decision)


def _send_away(
    reads: _Reads, change: Change, target: str, facts: CallFacts | SeatedFacts
) -> tuple[Change, ControlRefusal | None]:
    """The send-away of `target`: its seat goes and its row's epoch rises exactly when agents' offer to the person is
    the here row; any other offer refuses as agents says, and an agent that holds no seat is unavailable."""
    if not isinstance(facts, SeatedFacts):
        return change, ControlRefusal.AGENT_UNAVAILABLE
    answer = offer(change.after[target], facts, now=reads.now).answer
    if answer is not OfferState.HERE:
        refusal = control_refusal(answer) if isinstance(answer, InviteRefusal) else ControlRefusal.AGENT_UNAVAILABLE
        return change, refusal
    return sending_away(change, target, after_send_away(change.after[target])), None


def _agent_of(key: str, agents: Collection[str], row_key: Callable[[str], str]) -> str | None:
    return next((agent for agent in agents if row_key(agent) == key), None)


def _act(book: CentreBook, reads: _Reads, pressed: _Pressed | None, row_key: Callable[[str], str]) -> _Pressing:
    """The one act of a read or a press: settles every listed agent's entry, and the pressed agent's, under its lock
    and reads the seats after the locks, then decides the press and writes what changed. The pressed agent is named
    among the listening and the seated agents, the seats read once to name it and again after the locks; an agent that
    holds a seat then and is not listed is unavailable."""
    target = None if pressed is None else _agent_of(pressed.key, [*reads.members, *book.seats()], row_key)
    change = settle_locked(book, [*reads.members, *([] if target is None else [target])], reads.present, reads.now)
    if pressed is None:
        return _Pressing(change, None)
    facts = _facts(reads, _seats_after(change))
    if target is None or target not in facts:
        return _Pressing(change, ControlRefusal.AGENT_UNAVAILABLE)
    if pressed.kind is Press.CALL:
        decided, refusal = _call(reads, change, target)
    else:
        decided, refusal = _send_away(reads, change, target, facts[target])
    for agent in set(change.is_seated) - set(decided.is_seated):
        book.unseat(agent)
    save_changes(book, change.after, decided.after)
    return _Pressing(decided, refusal)


def _row(key: str, name: str, each: Offer, told: ControlOutcome | None) -> AgentRow | None:
    state = control_row(each, told)
    if state is ControlRowState.ENDED and told is not None:
        return EndedAgentRow(key=key, name=name, state=state, outcome=told)
    if state is ControlRowState.AVAILABLE or state is ControlRowState.INVITING or state is ControlRowState.HERE:
        return OpenAgentRow(key=key, name=name, state=state)
    return None


def _control(readers: CallingReaders, reads: _Reads, change: Change) -> CentreAgentsAnswer:
    """The control for the person as the act left the book: a row for each listening agent and each seated agent."""
    seats = _seats_after(change)
    names = {agent: member.name for agent, member in reads.members.items()} | {
        agent: seat.name for agent, seat in seats.items()
    }
    offers = {
        agent: offer(change.after.get(agent), facts, now=reads.now) for agent, facts in _facts(reads, seats).items()
    }
    rows = [
        row
        for agent, each in offers.items()
        if (
            row := _row(
                readers.row_key(agent),
                names[agent],
                each,
                told_outcome(change.after.get(agent), reads.viewer.sub, now=reads.now, told_for=TOLD_FOR),
            )
        )
        is not None
    ]
    view = control_view(
        offers.values(),
        viewer_present=reads.viewer.sub in reads.present,
        viewer_is_member=reads.viewer_is_member,
        place_right=False,
        seat_free=True,
    )
    return CentreAgentsAnswer(shown=view.shown, full=view.full, rows=sorted(rows, key=lambda row: (row.name, row.key)))


async def _answer(
    readers: CallingReaders, viewer: Principal, *, viewer_is_member: bool, pressed: _Pressed | None
) -> CentreAgentsAnswer | ControlRefusal:
    """The control after settling the book, with the person's press on the agent whose row key it names when there is
    one; the reason a press refuses instead of the control."""
    reads = await _reads(readers, viewer, viewer_is_member=viewer_is_member)
    pressing = await readers.centre.on_the_book(lambda book: _act(book, reads, pressed, readers.row_key))
    await wake_changed_standings(readers.centre.wake, readers.centre.issuer, pressing.change, now=reads.now)
    return _control(readers, reads, pressing.change) if pressing.refusal is None else pressing.refusal


def _refused(refusal: ControlRefusal) -> JSONResponse:
    return JSONResponse(CentreRefusalAnswer(refusal=refusal).model_dump(mode="json"), HTTPStatus.CONFLICT)


def _try_again(*, why: str) -> JSONResponse:
    logger.error("centre_agents.failed", extra={"why": why})
    return _refused(ControlRefusal.TRY_AGAIN)


async def _answered(
    request: Request, user: AuthenticatedUser, readers: CallingReaders, *, pressed: _Pressed | None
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
    lock. A refused call answers 409 with the control's reason: agent-unavailable for a key no listening or seated agent
    has, and every other reason `agents.calling` gives; try-again also for a failed read, as `GET` answers."""
    return await _answered(request, user, readers, pressed=_Pressed(Press.CALL, key))


@router.post(CENTRE_AGENT_SEND_AWAY_PATH, response_model=CentreAgentsAnswer, responses=_REFUSAL_RESPONSES)
async def send_centre_agent_away(
    key: str,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    readers: Annotated[CallingReaders, Depends(calling_readers)],
) -> CentreAgentsAnswer | JSONResponse:
    """The signed-in person's send-away of the agent whose row key is `key`, answered with the control after it. The
    agent's seat is removed and its epoch raised in one transaction under the agent's row lock, and its standing is
    woken, exactly when agents' offer to the person is the here row for it. A refused send-away answers 409 with the
    control's reason: not-allowed for a person who may not send it away, agent-unavailable for a key no listening or
    seated agent has and for an agent that holds no seat, and try-again for a failed read, as `GET` answers."""
    return await _answered(request, user, readers, pressed=_Pressed(Press.SEND_AWAY, key))


def serve_calling(app: FastAPI) -> None:
    """Adds the centre's agents address, its call and its send-away. The session gate answers 401 to a press without a
    session before it runs, and webauth's origin check refuses a cross-origin press."""
    app.include_router(router)
