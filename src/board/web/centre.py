"""The centre as a place an agent account is a member of: its standing, which says where the account stands, the window
the MCP front serves to its seated account, and the book of calls that the standing reads. The book holds each agent's
epoch and its open invitation or the call that last ended without a seat, and the seats of the agents that sit.

Every act on the book runs one frame in one transaction. It locks the entries of the agents it names and of every
agent that sits, in one ordered call, settles them, and ends each stay that the end-of-stay check finds: a stay ends as
a send-away does, its seat removed and its epoch raised, when the list is not valid or a person with a live session is
not known yes. The act then decides over the seats that remain, and one closing step saves what changed and reads the
seats back. A change of what an account's standing says wakes the account's listen after the transaction that wrote
it. The resource list, the window and the standing, which the MCP front serves, run the frame only when the check or
the settle would change something. The window serves present: the people with a live session and the seated agents."""

import logging
import secrets
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Protocol, override

from agents.calling import OwnerAt, after_send_away, expired, forget_told, owner_left, standing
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
from agents.sharing import Admission, shares_with_agents
from agents.turn import Principal

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Mapping
    from datetime import datetime

    from agents.calling import BookEntry
    from agents.member import MemberResourceRecord, Standing
    from agents.sharing import SharingList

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
class Snapshot:
    """What one act reads before its transaction, which the end-of-stay check and the decision both judge: the time,
    the accounts that hold a live session and the list of who shares places with agents."""

    now: datetime
    live: frozenset[str]
    sharing_list: SharingList | None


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

    async def snapshot(self) -> Snapshot:
        """The time, the live accounts and the list, read once for one act."""
        now = self.now()
        return Snapshot(now=now, live=await self.present(now), sharing_list=self.sharing_list())


@dataclass(frozen=True)
class Settled:
    """The agents an act locked, as the frame left them for the act to decide on: their entries as read and as settled
    (a stay the check ended carries the entry of a send-away), the seats they held under the lock and the seats they
    hold after the check ended its stays, and who is present."""

    before: Mapping[str, BookEntry]
    after: Mapping[str, BookEntry]
    seats_before: Mapping[str, Seat]
    seats: Mapping[str, Seat]
    present: frozenset[str]


@dataclass(frozen=True)
class Change:
    """What an act did to the agents it locked: their entries as it read them and as it left them, and the seats they
    held under the lock and after the act's last write."""

    before: Mapping[str, BookEntry]
    after: Mapping[str, BookEntry]
    seats_before: Mapping[str, Seat]
    seats_after: Mapping[str, Seat]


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


def stays_ending(seats: Collection[str], snapshot: Snapshot, issuer: str) -> frozenset[str]:
    """The seats whose stay ends: every one while somebody present is not known to share places with agents, and a list
    that is not valid fails that even when nobody is present."""
    if admission_of(snapshot.sharing_list, issuer, snapshot.live, snapshot.now) is Admission.ADMITTED:
        return frozenset()
    return frozenset(seats)


def end_stay(book: CentreBook, agent: str, entry: BookEntry) -> BookEntry:
    """Removes the agent's seat and returns the entry it keeps after its stay: a send-away's, with the epoch raised."""
    book.unseat(agent)
    return after_send_away(entry)


def settle_locked(book: CentreBook, named: Collection[str], snapshot: Snapshot, issuer: str) -> Settled:
    """The first step of every act on the book. It locks, in the book's one ordered call, the entries of the named
    agents and of every agent that holds a seat, reads the seats after the locks, ends the stays that
    `stays_ending` names, and settles each entry over who is present. It writes nothing but the end of a stay."""
    entries = book.entries({*named, *book.seats()})
    seats_before = {agent: seat for agent, seat in book.seats().items() if agent in entries}
    after = {agent: settled(entry, snapshot.live, snapshot.now) for agent, entry in entries.items()}
    ended = stays_ending(seats_before, snapshot, issuer)
    for agent in ended:
        after[agent] = end_stay(book, agent, after[agent])
    seats = {agent: seat for agent, seat in seats_before.items() if agent not in ended}
    return Settled(entries, after, seats_before, seats, snapshot.live)


def close(book: CentreBook, locked: Settled, decided: Mapping[str, BookEntry]) -> Change:
    """The last step of every act: writes the entries that differ between what the act read and what it settled and
    decided, then reads the seats of the locked agents back after the act's last seat write."""
    after = {**locked.after, **decided}
    for agent, entry in after.items():
        if entry != locked.before[agent]:
            book.save(agent, entry)
    seats_after = {agent: seat for agent, seat in book.seats().items() if agent in after}
    return Change(locked.before, after, locked.seats_before, seats_after)


async def wake_changed_standings(wake: WakesStanding, issuer: str, change: Change, *, now: datetime) -> None:
    """Wakes the agent accounts whose standing at `now` is not what it was before the transaction, once each and after
    it committed. A wake the place store fails is logged, and the change stands: the listen reads today's standing at
    its next read."""
    for agent, entry in change.after.items():
        was = standing_of(change.before[agent], seated=agent in change.seats_before, now=now)
        if was != standing_of(entry, seated=agent in change.seats_after, now=now):
            try:
                await wake(Principal(iss=issuer, sub=agent))
            except PlaceStoreError as failure:
                logger.exception("centre_standing.wake_failed", extra={"why": type(failure).__name__})


def _parties(issuer: str, kind: PartyKind, accounts: Collection[str]) -> tuple[Party, ...]:
    return tuple(Party(principal=Principal(iss=issuer, sub=account), kind=kind) for account in sorted(accounts))


@dataclass(frozen=True)
class _Read:
    """What a read of the centre answers from: the entries of the agents it named, the seats and the snapshot the
    answer is judged on."""

    entries: Mapping[str, BookEntry]
    seats: Mapping[str, Seat]
    snapshot: Snapshot


def _read_unlocked(book: CentreBook, named: Collection[str]) -> tuple[Mapping[str, BookEntry], Mapping[str, Seat]]:
    return {agent: book.entry_unlocked(agent) for agent in named}, book.seats()


class CentreResources(MemberResources):
    """The centre's standing for an agent account, which holds the centre when it has a seat and an invitation while it
    holds one open, and its window for a seated account, which serves present (the people with a live session and the
    seated agents) and no line; every other address, and every account without a seat for the window, is unknown. Each
    read judges the end of a stay and the standing settles the account's entry, in memory; only when either changes
    something does it run the act's frame, which writes under the entries' locks."""

    def __init__(self, acts: CentreActs) -> None:
        self._acts = acts

    @override
    async def current(self, caller: Caller) -> Collection[str]:
        read = await self._read([])
        return [
            *([STANDING_URI] if caller.agent_account else []),
            *([place_window_uri(CENTRE)] if caller.principal.sub in read.seats else []),
        ]

    @override
    async def read(self, caller: Caller, uri: str) -> MemberResourceRecord | None:
        if uri == STANDING_URI and caller.agent_account:
            return await self._standing(caller)
        if place_ref_from_window_uri(uri) != CENTRE:
            return None
        read = await self._read([])
        seat = read.seats.get(caller.principal.sub)
        if seat is None:
            return None
        issuer = caller.principal.iss
        return PlaceWindow(
            generation=seat.generation,
            starts_at=1,
            entries=(),
            present=(
                *_parties(issuer, PartyKind.PERSON, read.snapshot.live),
                *_parties(issuer, PartyKind.AGENT, read.seats),
            ),
        )

    async def _standing(self, caller: Caller) -> MemberStanding:
        agent = caller.principal.sub
        read = await self._read([agent])
        held = standing_of(read.entries[agent], seated=agent in read.seats, now=read.snapshot.now)
        return MemberStanding(standings=() if held is None else (held,))

    async def _read(self, named: Collection[str]) -> _Read:
        """The read of the book that names `named`, an agent account's own entry for its standing and nobody for the
        resource list and the window, whose callers may be people: no row of the book is written under a person's
        account. A read that ends no stay and settles no named entry takes no lock and writes nothing; else the same
        snapshot runs the frame, so that the decision to run it and its pass judge the same list."""
        acts = self._acts
        snapshot = await acts.snapshot()
        entries, seats = await acts.on_the_book(partial(_read_unlocked, named=named))
        unchanged = not stays_ending(seats, snapshot, acts.issuer) and all(
            settled(entry, snapshot.live, snapshot.now) == entry for entry in entries.values()
        )
        if unchanged:
            return _Read(entries, seats, snapshot)
        change = await acts.on_the_book(lambda book: close(book, settle_locked(book, named, snapshot, acts.issuer), {}))
        await wake_changed_standings(acts.wake, acts.issuer, change, now=snapshot.now)
        return _Read({agent: change.after[agent] for agent in named}, change.seats_after, snapshot)
