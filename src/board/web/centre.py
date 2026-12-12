"""The centre as a place an agent account is a member of: its standing, which says where the account stands, the window
the MCP front serves to its seated account, and the book of calls that the standing reads. The book holds each agent's
epoch and its open invitation or the call that last ended without a seat, and the seats of the agents that sit; every
act on it locks the entry of the agents it names, settles it, then reads the seats, and a change of what an account's
standing says wakes the account's listen after the transaction that wrote it. The window serves present: the people
with a live session and the seated agents."""

import logging
import secrets
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Protocol, override

from agents.calling import OwnerAt, expired, forget_told, owner_left, standing
from agents.mcp_server import Caller, PlaceStoreError
from agents.mcp_server.resources import MemberResources
from agents.member import (
    STANDING_URI,
    MemberStanding,
    Party,
    PartyKind,
    PlaceRef,
    PlaceWindow,
    StandingState,
    place_ref_from_window_uri,
    place_window_uri,
)
from agents.sharing import shares_with_agents
from agents.turn import Principal

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Mapping
    from datetime import datetime

    from agents.calling import BookEntry
    from agents.member import MemberResourceRecord, Standing
    from agents.sharing import Admission, SharingList

CENTRE = PlaceRef(kind="centre", id="centre")
# How long the book keeps a call that ended without a seat, and with it the inviter's id, for the inviter's row. It
# exceeds the span the page shows the outcome plus its poll interval, or the row drops the outcome early.
TOLD_FOR = timedelta(seconds=60)
# The bytes of randomness behind an invitation's id and a stay's generation.
TOKEN_BYTES = 16

logger = logging.getLogger(__name__)

# Signals every listen of an agent account on its standing, which the front owes the member after a change.
type WakesStanding = Callable[[Principal], Awaitable[None]]
# The accounts that hold a live session at a time.
type PresentAt = Callable[[datetime], Awaitable[frozenset[str]]]


class Seat(Protocol):
    """The stay of an agent account that holds a seat: its generation, the account of its owner and its name."""

    @property
    def generation(self) -> str: ...

    @property
    def owner(self) -> str: ...

    @property
    def name(self) -> str: ...


class CentreBook(Protocol):
    """One transaction on the book, keyed by the agent account's id: `entries` reads the entry of each agent locked
    until the transaction ends (an agent no row holds has epoch 0), `entry_unlocked` reads one with no lock, `seats`
    reads each seat as the transaction sees it, `save` writes the entry of an agent that `entries` locked and `seat`
    and `unseat` seat and unseat such an agent. Every act reads `seats` after `entries`."""

    def entries(self, agents: Collection[str]) -> Mapping[str, BookEntry]: ...

    def entry_unlocked(self, agent: str) -> BookEntry: ...

    def seats(self) -> Mapping[str, Seat]: ...

    def save(self, agent: str, entry: BookEntry) -> None: ...

    def seat(self, agent: str, *, generation: str, owner: str, name: str, keep_days: int | None) -> None: ...

    def unseat(self, agent: str) -> None: ...


class OnTheCentreBook(Protocol):
    """Runs one act on the book in one transaction that commits when the act returns and ends without a trace when it
    raises. A store that fails raises `StoreUnavailableError` or `SessionStoreError`."""

    async def __call__[Result](self, act: Callable[[CentreBook], Result], /) -> Result: ...


@dataclass(frozen=True)
class CentreActs:
    """What an act on the centre's book reads and runs, each of the app's stores or clock: `now`, who is `present`, the
    `sharing_list` of who shares places with agents, `on_the_book` the one transaction on the book, `wake` the wake of
    an agent's listen on its standing and the `issuer` of every principal."""

    now: Callable[[], datetime]
    present: PresentAt
    sharing_list: Callable[[], SharingList | None]
    on_the_book: OnTheCentreBook
    wake: WakesStanding
    issuer: str


@dataclass(frozen=True)
class Change:
    """What an act did to the agents it locked: their entries as it read them and as it left them, the accounts that
    held a seat before it and after it, and the seats it read after its locks."""

    before: Mapping[str, BookEntry]
    after: Mapping[str, BookEntry]
    was_seated: Collection[str]
    is_seated: Collection[str]
    seats: Mapping[str, Seat]


def new_token() -> str:
    """A fresh random token, for an invitation's id and for the generation of a stay."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def admission_of(sharing_list: SharingList | None, issuer: str, present: Collection[str], now: datetime) -> Admission:
    """Whether everyone present is known to share places with agents, on `sharing_list`."""
    return shares_with_agents(sharing_list, [Principal(iss=issuer, sub=sub) for sub in present], now, unidentified=0)


def owner_at(owner: str, present: Collection[str]) -> OwnerAt:
    """Where the agent's owner is: at the centre while the owner holds a live session, else absent from it."""
    return OwnerAt.AT_BINDING if owner in present else OwnerAt.ABSENT


def settled(entry: BookEntry, present: Collection[str], now: datetime) -> BookEntry:
    """The entry as it stands at `now`: an invitation that lapsed ends with no answer at its end, an open one whose
    owner holds no live session ends with owner away, and a call kept for `TOLD_FOR` is forgotten."""
    ended = expired(entry, now=now)
    if ended is None and entry.invitation is not None and entry.invitation.owner not in present:
        ended = owner_left(entry, now=now)
    return forget_told(entry if ended is None else ended.entry, now=now, told_for=TOLD_FOR)


def standing_of(entry: BookEntry, *, seated: bool, now: datetime) -> Standing | None:
    """The one standing the agent account holds at the centre, or none; Board has no pausing, so a seat is active."""
    return standing(
        entry,
        CENTRE,
        held=StandingState.ACTIVE if seated else None,
        serves_view=False,
        parent=None,
        now=now,
    )


def save_changes(book: CentreBook, before: Mapping[str, BookEntry], after: Mapping[str, BookEntry]) -> None:
    """Writes the entries that differ between what the transaction read and what it settled or decided."""
    for agent, entry in after.items():
        if entry != before[agent]:
            book.save(agent, entry)


def settle_locked(book: CentreBook, agents: Collection[str], present: Collection[str], now: datetime) -> Change:
    """The entries of the agents as the transaction reads them under their lock, and settled, then the seats read after
    the lock; the settled entries that differ are written."""
    before = book.entries(agents)
    after = {agent: settled(entry, present, now) for agent, entry in before.items()}
    save_changes(book, before, after)
    seats = book.seats()
    seated = frozenset(seats)
    return Change(before, after, seated, seated, seats)


def deciding(change: Change, agent: str, entry: BookEntry, *, seated: bool = False) -> Change:
    """The change with the entry the act decided for the agent, which the act wrote, and with the agent seated when the
    act seated it."""
    return Change(
        before=change.before,
        after={**change.after, agent: entry},
        was_seated=change.was_seated,
        is_seated=frozenset([*change.is_seated, *([agent] if seated else [])]),
        seats=change.seats,
    )


def sending_away(change: Change, agent: str, entry: BookEntry) -> Change:
    """The change with the entry the act wrote for the agent it sent away, and with the agent no longer seated."""
    return Change(
        before=change.before,
        after={**change.after, agent: entry},
        was_seated=change.was_seated,
        is_seated=frozenset(change.is_seated) - {agent},
        seats=change.seats,
    )


async def wake_changed_standings(wake: WakesStanding, issuer: str, change: Change, *, now: datetime) -> None:
    """Wakes the agent accounts whose standing at `now` is not what it was before the transaction, once each and after
    it committed. A wake the place store fails is logged, and the change stands: the listen reads today's standing at
    its next read."""
    for agent, entry in change.after.items():
        was = standing_of(change.before[agent], seated=agent in change.was_seated, now=now)
        if was != standing_of(entry, seated=agent in change.is_seated, now=now):
            try:
                await wake(Principal(iss=issuer, sub=agent))
            except PlaceStoreError as failure:
                logger.exception("centre_standing.wake_failed", extra={"why": type(failure).__name__})


def _parties(issuer: str, kind: PartyKind, accounts: Collection[str]) -> tuple[Party, ...]:
    return tuple(Party(principal=Principal(iss=issuer, sub=account), kind=kind) for account in sorted(accounts))


class CentreResources(MemberResources):
    """The centre's standing for an agent account, which holds the centre when it has a seat and an invitation while it
    holds one open, and its window for a seated account, which serves present (the people with a live session and the
    seated agents) and no line; every other address, and every account without a seat for the window, is unknown. The
    standing settles the account's entry in memory and writes it, under the entry's lock, only when the settle changes
    it."""

    def __init__(self, acts: CentreActs) -> None:
        self._acts = acts

    @override
    async def current(self, caller: Caller) -> Collection[str]:
        seats = await self._acts.on_the_book(lambda book: book.seats())
        return [
            *([STANDING_URI] if caller.agent_account else []),
            *([place_window_uri(CENTRE)] if caller.principal.sub in seats else []),
        ]

    @override
    async def read(self, caller: Caller, uri: str) -> MemberResourceRecord | None:
        if uri == STANDING_URI and caller.agent_account:
            return await self._standing(caller)
        if place_ref_from_window_uri(uri) != CENTRE:
            return None
        seats = await self._acts.on_the_book(lambda book: book.seats())
        seat = seats.get(caller.principal.sub)
        if seat is None:
            return None
        people = await self._acts.present(self._acts.now())
        issuer = caller.principal.iss
        return PlaceWindow(
            generation=seat.generation,
            starts_at=1,
            entries=(),
            present=(*_parties(issuer, PartyKind.PERSON, people), *_parties(issuer, PartyKind.AGENT, seats)),
        )

    async def _standing(self, caller: Caller) -> MemberStanding:
        acts = self._acts
        agent = caller.principal.sub
        now = acts.now()
        present = await acts.present(now)
        entry, seats = await acts.on_the_book(lambda book: (book.entry_unlocked(agent), book.seats()))
        settled_entry = settled(entry, present, now)
        seated = agent in seats
        if settled_entry != entry:
            change = await acts.on_the_book(partial(settle_locked, agents=[agent], present=present, now=now))
            await wake_changed_standings(acts.wake, caller.principal.iss, change, now=now)
            settled_entry = change.after[agent]
            seated = agent in change.is_seated
        held = standing_of(settled_entry, seated=seated, now=now)
        return MemberStanding(standings=() if held is None else (held,))
