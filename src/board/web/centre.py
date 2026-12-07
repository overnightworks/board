"""The centre as a place an agent account is a member of: its standing, which says where the account stands, the window
the MCP front serves to its seated account, and the book of calls that the standing reads. The book holds each agent's
epoch and its open invitation or the call that last ended without a seat; every read of it first settles it, and a
change of what an account's standing says wakes the account's listen after the transaction that wrote it."""

import logging
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Protocol, override

from agents.calling import expired, forget_told, owner_left, standing
from agents.mcp_server import Caller, MemberResources, PlaceStoreError
from agents.member import (
    STANDING_URI,
    MemberStanding,
    PlaceRef,
    PlaceWindow,
    StandingState,
    place_ref_from_window_uri,
    place_window_uri,
)
from agents.turn import Principal

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Mapping
    from datetime import datetime

    from agents.calling import BookEntry
    from agents.member import MemberResourceRecord, Standing

CENTRE = PlaceRef(kind="centre", id="centre")
# How long the book keeps a call that ended without a seat, and with it the inviter's id, for the inviter's row. It
# exceeds the span the page shows the outcome plus its poll interval, or the row drops the outcome early.
TOLD_FOR = timedelta(seconds=60)

logger = logging.getLogger(__name__)

# The generation of the account's seat, or none when it has none; host supplies it from the store.
type SeatGenerationOf = Callable[[str], Awaitable[str | None]]
# Signals every listen of an agent account on its standing, which the front owes the member after a change.
type WakesStanding = Callable[[Principal], Awaitable[None]]
# The accounts that hold a live session at a time.
type PresentAt = Callable[[datetime], Awaitable[frozenset[str]]]


class CentreBook(Protocol):
    """One transaction on the book, keyed by the agent account's id: `entries` reads the entry of each agent locked
    until the transaction ends (an agent no row holds has epoch 0), `entry_unlocked` reads one with no lock and `save`
    writes the entry of an agent that `entries` locked."""

    def entries(self, agents: Collection[str]) -> Mapping[str, BookEntry]: ...

    def entry_unlocked(self, agent: str) -> BookEntry: ...

    def save(self, agent: str, entry: BookEntry) -> None: ...


class OnTheCentreBook(Protocol):
    """Runs one act on the book in one transaction that commits when the act returns and ends without a trace when it
    raises. A store that fails raises `StoreUnavailableError` or `SessionStoreError`."""

    async def __call__[Result](self, act: Callable[[CentreBook], Result], /) -> Result: ...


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


def settle_locked(
    book: CentreBook, agents: Collection[str], present: Collection[str], now: datetime
) -> tuple[Mapping[str, BookEntry], Mapping[str, BookEntry]]:
    """The entries of the agents as the transaction reads them under their lock, and settled; the settled entries that
    differ are written."""
    before = book.entries(agents)
    after = {agent: settled(entry, present, now) for agent, entry in before.items()}
    save_changes(book, before, after)
    return before, after


async def wake_changed_standings(
    wake: WakesStanding,
    issuer: str,
    *,
    before: Mapping[str, BookEntry],
    after: Mapping[str, BookEntry],
    seated: Collection[str],
    now: datetime,
) -> None:
    """Wakes the agent accounts whose standing at `now` is not what it was before the transaction, once each and after
    it committed. A wake the place store fails is logged, and the change stands: the listen reads today's standing at
    its next read."""
    for agent, entry in after.items():
        held = agent in seated
        if standing_of(before[agent], seated=held, now=now) != standing_of(entry, seated=held, now=now):
            try:
                await wake(Principal(iss=issuer, sub=agent))
            except PlaceStoreError as failure:
                logger.exception("centre_standing.wake_failed", extra={"why": type(failure).__name__})


class CentreResources(MemberResources):
    """The centre's standing for an agent account, which holds the centre when it has a seat and an invitation while it
    holds one open, and its window for a seated account, with no line and no `present`; every other address, and every
    account without a seat for the window, is unknown. The standing settles the account's entry in memory and writes
    it, under the entry's lock, only when the settle changes it."""

    def __init__(
        self,
        seat_generation: SeatGenerationOf,
        now: Callable[[], datetime],
        present: PresentAt,
        on_the_book: OnTheCentreBook,
        wake: WakesStanding,
    ) -> None:
        self._seat_generation = seat_generation
        self._now = now
        self._present = present
        self._on_the_book = on_the_book
        self._wake = wake

    @override
    async def current(self, caller: Caller) -> Collection[str]:
        seated = await self._seat_generation(caller.principal.sub) is not None
        return [
            *([STANDING_URI] if caller.agent_account else []),
            *([place_window_uri(CENTRE)] if seated else []),
        ]

    @override
    async def read(self, caller: Caller, uri: str) -> MemberResourceRecord | None:
        if uri == STANDING_URI and caller.agent_account:
            return await self._standing(caller)
        if place_ref_from_window_uri(uri) != CENTRE:
            return None
        generation = await self._seat_generation(caller.principal.sub)
        return None if generation is None else PlaceWindow(generation=generation, starts_at=1, entries=())

    async def _standing(self, caller: Caller) -> MemberStanding:
        agent = caller.principal.sub
        seated = await self._seat_generation(agent) is not None
        now = self._now()
        present = await self._present(now)
        entry = await self._on_the_book(lambda book: book.entry_unlocked(agent))
        settled_entry = settled(entry, present, now)
        if settled_entry != entry:
            before, after = await self._on_the_book(partial(settle_locked, agents=[agent], present=present, now=now))
            settled_entry = after[agent]
            await wake_changed_standings(
                self._wake,
                caller.principal.iss,
                before=before,
                after=after,
                seated={agent} if seated else (),
                now=now,
            )
        held = standing_of(settled_entry, seated=seated, now=now)
        return MemberStanding(standings=() if held is None else (held,))
