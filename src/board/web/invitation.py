"""The `accept_invitation` and `decline_invitation` tools: an agent answers the invitation its standing holds at the
centre. Agents decides each answer (`check_accept`, `check_decline`) on facts this module reads; the answer runs in one
act on the centre's book, which locks the agent's entry, settles it, reads the seats and then decides. An accept the
rules take seats the agent, with a fresh generation for its stay, the owner and the name its lease carries and the
days its runner keeps what it remembers, in the same transaction that clears the invitation; every other answer writes
at most the call's end. Whoever the answer changes the standing of is woken after the transaction commits."""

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
    deciding,
    new_token,
    owner_at,
    settle_locked,
    wake_changed_standings,
)

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

    from agents.mcp_server import MemberLeases
    from agents.sharing import Admission
    from agents.turn import JsonObject, Principal

    from board.web.centre import CentreActs, CentreBook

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
    """What an accept reads of the agent's lease: whether it holds one, and the owner and name it carries."""

    holds: bool
    owner: str
    name: str


@dataclass(frozen=True)
class _AcceptReads:
    """What an accept reads before its transaction: the agent's lease, who is present, whether everyone present shares
    places with agents, and the time."""

    lease: _Lease
    present: Collection[str]
    admission: Admission
    now: datetime


@dataclass(frozen=True)
class _Decided[Refusal]:
    """What an act on the book left: the change it made and the refusal it decided, none for an answer it took."""

    change: Change
    refusal: Refusal | None


async def _lease_of(leases: MemberLeases, principal: Principal) -> _Lease:
    facts = (await leases.facts([principal])).get(principal)
    if facts is None:
        # Agents asks the owner of a lease that holds none; the agent's own subject stands in, and without a lease the
        # accept is stale whatever it is.
        return _Lease(holds=False, owner=principal.sub, name="")
    return _Lease(holds=(await leases.state(principal)).holds, owner=facts.owner, name=facts.name)


def _accept_refused(refusal: AcceptInvitationRefusal) -> ToolOutcome:
    return ToolOutcome(AcceptInvitationRefused(refused=refusal).model_dump_json(), is_error=True)


def _decline_refused(refusal: DeclineInvitationRefusal) -> ToolOutcome:
    return ToolOutcome(DeclineInvitationRefused(refused=refusal).model_dump_json(), is_error=True)


def _stale_accept(accepted: AcceptInvitationArguments, now: datetime) -> AcceptInvitationRefusal:
    """Why agents refuses an accept for which Board holds no entry to judge: a caller that is no agent account and a
    place that is not the centre. No transaction opens."""
    facts = AcceptFacts(holds_lease=False, owner="none", owner_at=OwnerAt.ABSENT, agent_seated=False, seat_free=False)
    decided = check_accept(None, accepted, facts, now=now)
    # Agents refuses an accept that finds no entry, as stale.
    return decided.refusal if isinstance(decided, AcceptRefused) else AcceptInvitationRefusal.STALE_INVITATION


def _stale_decline(declined: DeclineInvitationArguments, now: datetime) -> DeclineInvitationRefusal:
    # Agents refuses a decline that finds no entry.
    return cast("DeclineInvitationRefusal", check_decline(None, declined, now=now))


def _accept_act(
    book: CentreBook, agent: str, accepted: AcceptInvitationArguments, reads: _AcceptReads
) -> _Decided[AcceptInvitationRefusal]:
    lease = reads.lease
    change = settle_locked(book, [agent], reads.present, reads.now)
    facts = AcceptFacts(
        holds_lease=lease.holds,
        owner=lease.owner,
        owner_at=owner_at(lease.owner, reads.present),
        agent_seated=agent in change.is_seated,
        # The centre seats every agent that is let in: it has no limit of its own.
        seat_free=True,
        present_admission=reads.admission,
    )
    decided = check_accept(change.after[agent], accepted, facts, now=reads.now)
    if isinstance(decided, Accepted):
        book.seat(agent, generation=new_token(), owner=lease.owner, name=lease.name, keep_days=accepted.keep_days)
        book.save(agent, decided.entry)
        return _Decided(deciding(change, agent, decided.entry, seated=True), None)
    if decided.ended is None:
        return _Decided(change, decided.refusal)
    book.save(agent, decided.ended.entry)
    return _Decided(deciding(change, agent, decided.ended.entry), decided.refusal)


def _decline_act(
    book: CentreBook, agent: str, declined: DeclineInvitationArguments, present: Collection[str], now: datetime
) -> _Decided[DeclineInvitationRefusal]:
    change = settle_locked(book, [agent], present, now)
    decided = check_decline(change.after[agent], declined, now=now)
    if isinstance(decided, DeclineInvitationRefusal):
        return _Decided(change, decided)
    book.save(agent, decided.entry)
    return _Decided(deciding(change, agent, decided.entry), None)


def accept_invitation_tool(acts: CentreActs, leases: MemberLeases) -> PersonTool:
    """The accept as a tool of the front: the arguments are the library's, checked by the front before the handler
    runs, and the agent, its owner and its name are the verified caller's and its lease's, never an argument. The answer
    is the active standing the agent holds at the centre."""

    async def accept(request: PersonRequest, arguments: JsonObject) -> ToolOutcome:
        accepted = member_arguments(AcceptInvitationArguments, arguments)
        now = acts.now()
        if not request.caller.agent_account or accepted.place != CENTRE:
            return _accept_refused(_stale_accept(accepted, now))
        principal = request.caller.principal
        lease = await _lease_of(leases, principal)
        present = await acts.present(now)
        admission = admission_of(acts.sharing_list(), acts.issuer, present, now)
        reads = _AcceptReads(lease, present, admission, now)
        decided = await acts.on_the_book(partial(_accept_act, agent=principal.sub, accepted=accepted, reads=reads))
        await wake_changed_standings(acts.wake, acts.issuer, decided.change, now=now)
        if decided.refusal is not None:
            return _accept_refused(decided.refusal)
        return ToolOutcome(Standing(place=CENTRE, state=StandingState.ACTIVE).model_dump_json(), is_error=False)

    return PersonTool(ACCEPT_DECLARATION, accept)


def decline_invitation_tool(acts: CentreActs) -> PersonTool:
    """The decline as a tool of the front: the arguments are the library's, the agent is the verified caller and no
    lease is read, as a decline seats nobody. The answer is the place that was declined."""

    async def decline(request: PersonRequest, arguments: JsonObject) -> ToolOutcome:
        declined = member_arguments(DeclineInvitationArguments, arguments)
        now = acts.now()
        if not request.caller.agent_account or declined.place != CENTRE:
            return _decline_refused(_stale_decline(declined, now))
        present = await acts.present(now)
        decided = await acts.on_the_book(
            partial(_decline_act, agent=request.caller.principal.sub, declined=declined, present=present, now=now)
        )
        await wake_changed_standings(acts.wake, acts.issuer, decided.change, now=now)
        if decided.refusal is not None:
            return _decline_refused(decided.refusal)
        return ToolOutcome(declined.place.model_dump_json(), is_error=False)

    return PersonTool(DECLINE_DECLARATION, decline)
