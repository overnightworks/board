"""The `accept_invitation` and `decline_invitation` tools: an agent answers the invitation its standing holds at the
centre. Agents decides each answer (`check_accept`, `check_decline`) on facts this module reads; the answer runs in one
act on the centre's book, in the centre's frame: it locks the agent's entry and every seated agent's, ends the stays
that must end, settles the entries and then decides. An accept the rules take seats the agent, with a fresh generation
for its stay, the owner and the name its lease carries and the days its runner keeps what it remembers, and admits the
people present to the stay, in the same transaction that clears the invitation; every other answer writes at most the
call's end. Whoever the answer changes the standing of, or the window of, is woken after the transaction commits."""

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, cast

from agents.calling import Accepted, AcceptFacts, AcceptRefused, OwnerAt, check_accept, check_decline
from agents.mcp_server import PersonRequest, PersonTool
from agents.member import (
    ACCEPT_INVITATION_TOOL,
    DECLINE_INVITATION_TOOL,
    AcceptInvitationArguments,
    AcceptInvitationRefusal,
    AcceptInvitationRefused,
    DeclineInvitationArguments,
    DeclineInvitationRefusal,
    DeclineInvitationRefused,
    Standing,
    StandingState,
    member_arguments,
)
from agents.tools import ToolDeclaration, ToolEffect, ToolOutcome, tool_parameters

from board.web.centre import (
    CENTRE,
    Change,
    admission_of,
    close,
    new_token,
    owner_at,
    settle_locked,
    wake_changed,
)

if TYPE_CHECKING:
    from datetime import datetime

    from agents.mcp_server import MemberLeases
    from agents.turn import JsonObject, Principal

    from board.web.centre import CentreActs, CentreBook, Snapshot

ACCEPT_DECLARATION = ToolDeclaration(
    name=ACCEPT_INVITATION_TOOL,
    description=(
        "Accept the invitation your standing holds: you take a seat at the centre, where the people who sit there "
        "answer to the person you work for. Pass the standing's place and the invitation's id and epoch. A refusal "
        "says why: the invitation no longer stands, the person you work for is not at the centre, or someone at the "
        "centre does not share places with agents."
    ),
    parameters=tool_parameters(AcceptInvitationArguments),
    effect=ToolEffect.SIDE_EFFECTING,
)
DECLINE_DECLARATION = ToolDeclaration(
    name=DECLINE_INVITATION_TOOL,
    description=(
        "Decline the invitation your standing holds as busy; it ends at once and needs no lease. Refused as stale when "
        "it no longer stands."
    ),
    parameters=tool_parameters(DeclineInvitationArguments),
    effect=ToolEffect.SIDE_EFFECTING,
)


@dataclass(frozen=True)
class _Lease:
    """The lease an agent holds, with the owner and name it carries."""

    owner: str
    name: str


@dataclass(frozen=True)
class _Decided[Why]:
    """What an act on the book left: the change it made and the refusal it decided, none for an answer it took."""

    change: Change
    refusal: Why | None


async def _lease_of(leases: MemberLeases, principal: Principal) -> _Lease | None:
    facts = (await leases.facts([principal])).get(principal)
    if facts is None:
        return None
    return _Lease(owner=facts.owner, name=facts.name)


def _accept_refused(refusal: AcceptInvitationRefusal) -> ToolOutcome:
    return ToolOutcome(AcceptInvitationRefused(refused=refusal).model_dump_json(), is_error=True)


def _decline_refused(refusal: DeclineInvitationRefusal) -> ToolOutcome:
    return ToolOutcome(DeclineInvitationRefused(refused=refusal).model_dump_json(), is_error=True)


def _stale_accept(accepted: AcceptInvitationArguments, now: datetime) -> AcceptInvitationRefusal:
    """Why agents refuses an accept for which Board holds no entry to judge: a caller that is no agent account and a
    place that is not the centre. No transaction opens."""
    facts = AcceptFacts(lease_owner=None, owner_at=OwnerAt.ABSENT, agent_seated=False, seat_free=False)
    # Agents refuses an accept that finds no entry.
    refused: AcceptRefused = cast("AcceptRefused", check_accept(None, accepted, facts, now=now))
    return refused.refusal


def _stale_decline(declined: DeclineInvitationArguments, now: datetime) -> DeclineInvitationRefusal:
    # Agents refuses a decline that finds no entry.
    return cast("DeclineInvitationRefusal", check_decline(None, declined, now=now))


def _accept_act(
    book: CentreBook,
    agent: str,
    accepted: AcceptInvitationArguments,
    lease: _Lease | None,
    snapshot: Snapshot,
    issuer: str,
) -> _Decided[AcceptInvitationRefusal]:
    locked = settle_locked(book, [agent], snapshot, issuer)
    facts = AcceptFacts(
        lease_owner=None if lease is None else lease.owner,
        owner_at=OwnerAt.ABSENT if lease is None else owner_at(lease.owner, locked.present),
        agent_seated=agent in locked.seats,
        # The centre seats every agent that is let in: it has no limit of its own.
        seat_free=True,
        present_admission=admission_of(snapshot.sharing_list, issuer, locked.present, snapshot.now),
    )
    decided = check_accept(locked.after[agent], accepted, facts, now=snapshot.now)
    if isinstance(decided, Accepted):
        # An accept stands only on the lease that carries the invitation's owner.
        held = cast("_Lease", lease)
        book.seat(agent, generation=new_token(), owner=held.owner, name=held.name, keep_days=accepted.keep_days)
        book.admit(agent, locked.present)
        return _Decided(close(book, locked, {agent: decided.entry}), None)
    ended = {} if decided.ended is None else {agent: decided.ended.entry}
    return _Decided(close(book, locked, ended), decided.refusal)


def _decline_act(
    book: CentreBook, agent: str, declined: DeclineInvitationArguments, snapshot: Snapshot, issuer: str
) -> _Decided[DeclineInvitationRefusal]:
    locked = settle_locked(book, [agent], snapshot, issuer)
    decided = check_decline(locked.after[agent], declined, now=snapshot.now)
    if isinstance(decided, DeclineInvitationRefusal):
        return _Decided(close(book, locked, {}), decided)
    return _Decided(close(book, locked, {agent: decided.entry}), None)


def accept_invitation_tool(acts: CentreActs, leases: MemberLeases) -> PersonTool:
    """The accept as a tool of the front: the arguments are the library's, checked by the front before the handler
    runs, and the agent, its owner and its name are the verified caller's and its lease's, never an argument. The answer
    is the active standing the agent holds at the centre."""

    async def accept(request: PersonRequest, arguments: JsonObject) -> ToolOutcome:
        accepted = member_arguments(AcceptInvitationArguments, arguments)
        if not request.caller.agent_account or accepted.place != CENTRE:
            return _accept_refused(_stale_accept(accepted, acts.now()))
        principal = request.caller.principal
        lease = await _lease_of(leases, principal)
        snapshot = await acts.snapshot()
        decided = await acts.on_the_book(
            partial(
                _accept_act,
                agent=principal.sub,
                accepted=accepted,
                lease=lease,
                snapshot=snapshot,
                issuer=acts.issuer,
            )
        )
        await wake_changed(acts.wake, acts.issuer, decided.change, snapshot)
        if decided.refusal is not None:
            return _accept_refused(decided.refusal)
        return ToolOutcome(Standing(place=CENTRE, state=StandingState.ACTIVE).model_dump_json(), is_error=False)

    return PersonTool(ACCEPT_DECLARATION, accept)


def decline_invitation_tool(acts: CentreActs) -> PersonTool:
    """The decline as a tool of the front: the arguments are the library's, the agent is the verified caller and no
    lease is read, as a decline seats nobody. The answer is the place that was declined."""

    async def decline(request: PersonRequest, arguments: JsonObject) -> ToolOutcome:
        declined = member_arguments(DeclineInvitationArguments, arguments)
        if not request.caller.agent_account or declined.place != CENTRE:
            return _decline_refused(_stale_decline(declined, acts.now()))
        snapshot = await acts.snapshot()
        decided = await acts.on_the_book(
            partial(
                _decline_act,
                agent=request.caller.principal.sub,
                declined=declined,
                snapshot=snapshot,
                issuer=acts.issuer,
            )
        )
        await wake_changed(acts.wake, acts.issuer, decided.change, snapshot)
        if decided.refusal is not None:
            return _decline_refused(decided.refusal)
        return ToolOutcome(declined.place.model_dump_json(), is_error=False)

    return PersonTool(DECLINE_DECLARATION, decline)
