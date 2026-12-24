"""The centre's calling control: which agents a signed-in person may call to the centre now or send away from it, and
the call and the send-away themselves. Agents decides each agent's row and each press from facts this module reads
(`agents.calling`); the answer is the control's `shown`, `full` and rows, and a refused press answers the control's
reason. Beside the rows the answer lists every agent that sits, with the days its runner keeps what it remembers, for
whoever is admitted to the stay.

A person's rows depend on facts that change under them: their group membership, who is present, where an agent's owner
is, which agents listen on their standing, which agents sit, and the book of calls. The membership is read fresh from
the issuer at each press (one refresh grant of their session) and judges it; a read of the control shows by the set held
from an earlier read for at most five minutes (`board.web.held_groups`). The control lists the agents that listen and
the agents that sit, each seated one by the name its seat keeps. Every read and every press runs the centre's frame
(`board.web.centre`): under the row locks of the listed and the seated agents it ends the stays that must end, settles
the book and decides the press over the seats that remain, and writes what changed in one transaction that reads the
seats after the locks, then wakes the agents whose standing or window changed; a send-away ends the stay in that
transaction. While an agent sits, a person is present only once admitted to its stay, which her first act on a list that
knows her yes does, and a person who is not known yes is refused every route, press or read, with `not-known-yes`.
Before the first valid list of who shares places with agents a read and a call are refused try-again, and a send-away
takes effect for its agent alone, answered with no row and nobody who sits. The readers of those facts are the app's,
installed on it by `install_calling`."""

import logging
from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated, Literal

from agents.calling import (
    CallFacts,
    ControlOutcome,
    ControlRefusal,
    ControlRowState,
    Invited,
    InviteRefusal,
    OfferState,
    SeatedFacts,
    calls_again,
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

from board.web.api_prefix import API_PREFIX
from board.web.centre import (
    CENTRE,
    NO_PLACE_RIGHT,
    SEAT_ALWAYS_FREE,
    TOLD_FOR,
    CentreActs,
    FirstList,
    admission_of,
    close,
    end_stay,
    new_token,
    owner_at,
    present_of,
    settle_locked,
    wake_changed,
)
from board.web.installed import installed_on_app

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Mapping

    from agents.calling import BookEntry, Offer
    from agents.member import MemberFacts
    from fastapi import FastAPI

    from board.web.centre import CentreBook, Change, Seat, Settled, Snapshot
    from board.web.held_groups import HeldGroups

CENTRE_AGENTS_PATH = f"{API_PREFIX}centre/agents"
CENTRE_AGENT_CALL_PATH = f"{CENTRE_AGENTS_PATH}/{{key}}/call"
CENTRE_AGENT_SEND_AWAY_PATH = f"{CENTRE_AGENTS_PATH}/{{key}}/send-away"
READERS_STATE = "calling_readers"

logger = logging.getLogger(__name__)


class OpenAgentRow(BaseModel):
    """An agent the person may call, whom the person's call is waiting on, or that sits where the person may send it
    away: an opaque key that names the row and grants nothing, and the agent's name."""

    key: str
    name: str
    state: Literal[ControlRowState.AVAILABLE, ControlRowState.INVITING, ControlRowState.HERE]


class EndedAgentRow(BaseModel):
    """An agent whose call the person made and that ended without a seat, with how it ended and whether a press on its
    row would call it again, which the shared control reads as `callsAgain`."""

    key: str
    name: str
    state: Literal[ControlRowState.ENDED]
    outcome: ControlOutcome
    calls_again: bool = Field(serialization_alias="callsAgain")


type AgentRow = Annotated[OpenAgentRow | EndedAgentRow, Field(discriminator="state")]


class SeatedAgent(BaseModel):
    """An agent that sits at the centre, as everyone admitted to its stay sees it: the opaque key of its row, its name
    and how many days its runner keeps what it remembers, or none when the runner named no period."""

    key: str
    name: str
    keep_days: int | None


class CentreAgentsAnswer(BaseModel):
    """What the control shows, whether it shows at all, whether the centre is full and its rows, and who sits; the rows
    and who sits are empty after a send-away before the first list of who shares places with agents."""

    shown: bool
    full: bool
    rows: list[AgentRow]
    seated: list[SeatedAgent]


class CentreRefusalAnswer(BaseModel):
    refusal: ControlRefusal


class SeatRefusal(StrEnum):
    """Why a person is refused a place at the centre while an agent sits: she is not known to share places with agents
    (CALLING-66). The reason is Board's own: it answers the person, not the control."""

    NOT_KNOWN_YES = "not-known-yes"


class SeatRefusalAnswer(BaseModel):
    refusal: SeatRefusal


class Press(StrEnum):
    """What a person does to the agent of a row: calls it to the centre or sends it away from it."""

    CALL = "call"
    SEND_AWAY = "send-away"


@dataclass(frozen=True)
class _Pressed:
    """A press: what the person does, to the agent whose row key it is."""

    kind: Press
    key: str


@dataclass(frozen=True)
class CallingReaders:
    """What the route reads at each call, each of the app's stores: `groups` the callers groups of a person, fresh from
    the issuer or held from an earlier read, `listeners` the principals that listen on their standing, `member_facts`
    the owner and name each holds beside its lease, `centre` what an act on the centre's book reads and runs, and
    `row_key` the opaque key of an agent's account."""

    groups: HeldGroups
    listeners: Callable[[], Awaitable[frozenset[Principal]]]
    member_facts: Callable[[Collection[Principal]], Awaitable[Mapping[Principal, MemberFacts]]]
    centre: CentreActs
    row_key: Callable[[str], str]


def install_calling(app: FastAPI, readers: CallingReaders) -> None:
    """Puts the readers the route reads on `app`."""
    setattr(app.state, READERS_STATE, readers)


def calling_readers(request: Request) -> CallingReaders:
    """The readers installed on the app that serves `request`. Raises `RuntimeError` for an app without them."""
    return installed_on_app(request, READERS_STATE, CallingReaders, "install_calling")


@dataclass(frozen=True)
class _Reads:
    """What a press or a read gets before its transaction: the snapshot of the time, the live accounts and the list,
    each listening agent by its account's id with the owner and name its lease carries, the issuer of every principal,
    the person asking and the groups the read or the press goes by."""

    issuer: str
    snapshot: Snapshot
    members: Mapping[str, MemberFacts]
    viewer: Principal
    viewer_groups: frozenset[str]


@dataclass(frozen=True)
class _Pressing:
    """What the one act of a read or a press left: its change, who was present as the act decided and the refusal of
    the person or of the press it decided."""

    change: Change
    present: frozenset[str]
    refusal: ControlRefusal | SeatRefusal | None


async def _reads(readers: CallingReaders, viewer: Principal, *, viewer_groups: frozenset[str]) -> _Reads:
    centre = readers.centre
    snapshot = await centre.snapshot()
    members = await readers.member_facts(await readers.listeners())
    return _Reads(
        issuer=centre.issuer,
        snapshot=snapshot,
        members={agent.sub: member for agent, member in members.items()},
        viewer=viewer,
        viewer_groups=viewer_groups,
    )


def _owner_of(reads: _Reads, agent: str, seats: Mapping[str, Seat]) -> str:
    """The agent's owner: the one its lease carries while it listens, else the one its seat keeps."""
    member = reads.members.get(agent)
    return seats[agent].owner if member is None else member.owner


def _call_facts(reads: _Reads, present: frozenset[str], agent: str, seats: Mapping[str, Seat]) -> CallFacts:
    """What a call to `agent` is judged on: it listens when its standing says so, and its owner is `_owner_of`."""
    owner = _owner_of(reads, agent, seats)
    snapshot = reads.snapshot
    return CallFacts(
        inviter=reads.viewer.sub,
        inviter_present=reads.viewer.sub in present,
        inviter_groups=reads.viewer_groups,
        agent_listens=agent in reads.members,
        agent_seated=agent in seats,
        owner=owner,
        owner_at=owner_at(owner, present),
        bound_to=CENTRE.id,
        seat_free=SEAT_ALWAYS_FREE,
        present_admission=admission_of(snapshot.sharing_list, reads.issuer, present, snapshot.now),
    )


def _seated_facts(reads: _Reads, agent: str, seats: Mapping[str, Seat]) -> SeatedFacts:
    """What a send-away of the seated `agent` is judged on: the person is present in its own stay, which on a valid list
    is being present in every one, since the frame admitted her to all of them."""
    return SeatedFacts(
        viewer_present=reads.viewer.sub in present_of(reads.snapshot.live, seats[agent]),
        viewer=reads.viewer.sub,
        viewer_groups=reads.viewer_groups,
        owner=_owner_of(reads, agent, seats),
        place_right=NO_PLACE_RIGHT,
    )


def _facts(
    reads: _Reads, present: frozenset[str], seats: Mapping[str, Seat], locked: Collection[str]
) -> Mapping[str, CallFacts | SeatedFacts]:
    """What a press is judged on for each listed agent: a seated one by its seat, a listening one by the call when it
    is among the `locked` agents, which an agent without an account is not."""
    called = {
        agent: _call_facts(reads, present, agent, seats)
        for agent in reads.members
        if agent in locked and agent not in seats
    }
    return called | {agent: _seated_facts(reads, agent, seats) for agent in seats}


def _call(reads: _Reads, settled: Settled, target: str) -> tuple[Mapping[str, BookEntry], ControlRefusal | None]:
    """The call to `target`: its invitation opens, or the call refuses as agents says, a seated agent included."""
    facts = _call_facts(reads, settled.present, target, settled.seats)
    decision = invite(settled.after[target], facts, invitation_id=new_token(), now=reads.snapshot.now)
    if isinstance(decision, Invited):
        return {target: decision.entry}, None
    return {}, control_refusal(decision)


def _send_away(
    book: CentreBook, reads: _Reads, settled: Settled, target: str, facts: CallFacts | SeatedFacts
) -> tuple[Mapping[str, BookEntry], ControlRefusal | None]:
    """The send-away of `target`: its stay ends exactly when agents' offer to the person is the here row; any other
    offer refuses as agents says, and an agent that holds no seat is unavailable."""
    if not isinstance(facts, SeatedFacts):
        return {}, ControlRefusal.AGENT_UNAVAILABLE
    answer = offer(settled.after[target], facts, now=reads.snapshot.now).answer
    if answer is not OfferState.HERE:
        refusal = control_refusal(answer) if isinstance(answer, InviteRefusal) else ControlRefusal.AGENT_UNAVAILABLE
        return {}, refusal
    return {target: end_stay(book, target, settled.after[target])}, None


def _agent_of(key: str, agents: Collection[str], row_key: Callable[[str], str]) -> str | None:
    return next((agent for agent in agents if row_key(agent) == key), None)


def _act(book: CentreBook, reads: _Reads, pressed: _Pressed | None, row_key: Callable[[str], str]) -> _Pressing:
    """The one act of a read or a press, in the centre's frame: settles every listening agent and every seated agent
    under their locks, ending the stays that must end and admitting the person, then decides the press over the seats
    that remain and closes. A person who is not known yes decides nothing. The pressed agent is named among the agents
    the frame locked; an agent that holds a seat then and is not listed is unavailable."""
    locked = settle_locked(book, reads.members, reads.snapshot, reads.issuer, viewer=reads.viewer.sub)
    decided: Mapping[str, BookEntry] = {}
    refusal: ControlRefusal | SeatRefusal | None = None
    if locked.refused:
        refusal = SeatRefusal.NOT_KNOWN_YES
    elif pressed is not None:
        target = _agent_of(pressed.key, locked.before, row_key)
        facts = _facts(reads, locked.present, locked.seats, locked.after)
        if target is None or target not in facts:
            refusal = ControlRefusal.AGENT_UNAVAILABLE
        elif pressed.kind is Press.CALL:
            decided, refusal = _call(reads, locked, target)
        else:
            decided, refusal = _send_away(book, reads, locked, target, facts[target])
    return _Pressing(close(book, locked, decided), locked.present, refusal)


def _row(key: str, name: str, each: Offer, told: ControlOutcome | None) -> AgentRow | None:
    state = control_row(each, told)
    if state is ControlRowState.ENDED and told is not None:
        return EndedAgentRow(key=key, name=name, state=state, outcome=told, calls_again=calls_again(each))
    if state is ControlRowState.AVAILABLE or state is ControlRowState.INVITING or state is ControlRowState.HERE:
        return OpenAgentRow(key=key, name=name, state=state)
    return None


def _in_name_order(listed: OpenAgentRow | EndedAgentRow | SeatedAgent) -> tuple[str, str]:
    return listed.name, listed.key


def _control(readers: CallingReaders, reads: _Reads, pressing: _Pressing) -> CentreAgentsAnswer:
    """The control for the person as the act left the book, a row for each listening agent and each seated agent, and
    who sits."""
    change = pressing.change
    present = pressing.present
    now = reads.snapshot.now
    seats = change.seats_after
    names = {agent: member.name for agent, member in reads.members.items()} | {
        agent: seat.name for agent, seat in seats.items()
    }
    offers = {
        agent: offer(change.after.get(agent), facts, now=now)
        for agent, facts in _facts(reads, present, seats, change.after).items()
    }
    rows = [
        row
        for agent, each in offers.items()
        if (
            row := _row(
                readers.row_key(agent),
                names[agent],
                each,
                told_outcome(change.after.get(agent), reads.viewer.sub, now=now, told_for=TOLD_FOR),
            )
        )
        is not None
    ]
    view = control_view(
        [row.state for row in rows],
        viewer_present=reads.viewer.sub in present,
        viewer_groups=reads.viewer_groups,
        place_right=NO_PLACE_RIGHT,
        seat_free=SEAT_ALWAYS_FREE,
    )
    seated = [
        SeatedAgent(key=readers.row_key(agent), name=seat.name, keep_days=seat.keep_days)
        for agent, seat in seats.items()
    ]
    return CentreAgentsAnswer(
        shown=view.shown,
        full=view.full,
        rows=sorted(rows, key=_in_name_order),
        seated=sorted(seated, key=_in_name_order),
    )


def _control_showing_no_seat(reads: _Reads) -> CentreAgentsAnswer:
    """The control after a send-away that no list has judged the other seats of: no row and nobody who sits. Whoever's
    send-away worked was present."""
    view = control_view(
        [],
        viewer_present=True,
        viewer_groups=reads.viewer_groups,
        place_right=NO_PLACE_RIGHT,
        seat_free=SEAT_ALWAYS_FREE,
    )
    return CentreAgentsAnswer(shown=view.shown, full=view.full, rows=[], seated=[])


async def _answer(
    readers: CallingReaders, viewer: Principal, *, viewer_groups: frozenset[str], pressed: _Pressed | None
) -> CentreAgentsAnswer | ControlRefusal | SeatRefusal:
    """The control after settling the book, with the person's press on the agent whose row key it names when there is
    one; the reason the person or the press is refused instead of the control. While the list is awaited only a
    send-away acts."""
    reads = await _reads(readers, viewer, viewer_groups=viewer_groups)
    awaited = reads.snapshot.sharing_list is FirstList.AWAITED
    if awaited and (pressed is None or pressed.kind is not Press.SEND_AWAY):
        return ControlRefusal.TRY_AGAIN
    pressing = await readers.centre.on_the_book(lambda book: _act(book, reads, pressed, readers.row_key))
    await wake_changed(readers.centre.wake, readers.centre.issuer, pressing.change, reads.snapshot)
    if pressing.refusal is not None:
        return pressing.refusal
    return _control_showing_no_seat(reads) if awaited else _control(readers, reads, pressing)


def _refused(refusal: ControlRefusal | SeatRefusal) -> JSONResponse:
    answer = (
        SeatRefusalAnswer(refusal=refusal) if isinstance(refusal, SeatRefusal) else CentreRefusalAnswer(refusal=refusal)
    )
    return JSONResponse(answer.model_dump(mode="json"), HTTPStatus.CONFLICT)


def _try_again(*, why: str) -> JSONResponse:
    logger.error("centre_agents.failed", extra={"why": why})
    return _refused(ControlRefusal.TRY_AGAIN)


async def _answered(
    request: Request, user: AuthenticatedUser, readers: CallingReaders, *, pressed: _Pressed | None
) -> CentreAgentsAnswer | JSONResponse:
    # A press judges a right, so it never goes by a held set.
    read_groups = readers.groups.shown if pressed is None else readers.groups.fresh
    try:
        groups = await read_groups(user.id, request)
        if isinstance(groups, AccessTokenRefusal):
            if groups.reason is AccessTokenRefusalReason.ISSUER_UNAVAILABLE:
                return _try_again(why=groups.reason.value)
            raise HTTPException(HTTPStatus.UNAUTHORIZED)
        answer = await _answer(
            readers,
            Principal(iss=readers.centre.issuer, sub=user.id),
            viewer_groups=groups,
            pressed=pressed,
        )
    except (PlaceStoreError, StoreUnavailableError, SessionStoreError) as failure:
        return _try_again(why=type(failure).__name__)
    return answer if isinstance(answer, CentreAgentsAnswer) else _refused(answer)


router = APIRouter()

_REFUSAL_RESPONSES: dict[int | str, dict[str, object]] = {
    HTTPStatus.CONFLICT: {"model": CentreRefusalAnswer | SeatRefusalAnswer}
}


@router.get(CENTRE_AGENTS_PATH, response_model=CentreAgentsAnswer, responses=_REFUSAL_RESPONSES)
async def centre_agents(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    readers: Annotated[CallingReaders, Depends(calling_readers)],
) -> CentreAgentsAnswer | JSONResponse:
    """The agents the signed-in person may call to the centre now, and every agent that sits, for whoever is admitted to
    its stay, after the book of calls settles. A group read the issuer cannot serve, a store that fails, and a list of
    who shares places with agents that has not come since the start, answer 409 try-again; a session the issuer no
    longer refreshes, or that ended, answers 401."""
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
    has, and every other reason `agents.calling` gives; try-again also for a failed read and before that first list, as
    `GET` answers."""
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
    seated agent has and for an agent that holds no seat, and try-again for a failed read, as `GET` answers. Before the
    first list of who shares places with agents it takes effect all the same, for this agent alone, and is answered
    with no row and nobody who sits."""
    return await _answered(request, user, readers, pressed=_Pressed(Press.SEND_AWAY, key))


def serve_calling(app: FastAPI) -> None:
    """Adds the centre's agents address, its call and its send-away. The session gate answers 401 to a press without a
    session before it runs, and webauth's origin check refuses a cross-origin press."""
    app.include_router(router)
