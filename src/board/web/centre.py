"""The centre as a place an agent account is a member of: its standing, which says where the account stands, and the
window the MCP front serves to its seated account."""

from typing import TYPE_CHECKING, override

from agents.calling import standing
from agents.mcp_server import Caller, MemberResources
from agents.member import (
    STANDING_URI,
    MemberStanding,
    PlaceRef,
    PlaceWindow,
    StandingState,
    place_ref_from_window_uri,
    place_window_uri,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection
    from datetime import datetime

    from agents.member import MemberResourceRecord

CENTRE = PlaceRef(kind="centre", id="centre")

# The generation of the account's seat, or none when it has none; host supplies it from the store.
type SeatGenerationOf = Callable[[str], Awaitable[str | None]]


class CentreResources(MemberResources):
    """The centre's standing for an agent account, which holds the centre when it has a seat, and its window for a
    seated account, with no line and no `present`; every other address, and every account without a seat for the
    window, is unknown."""

    def __init__(self, seat_generation: SeatGenerationOf, now: Callable[[], datetime]) -> None:
        self._seat_generation = seat_generation
        self._now = now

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
        """The one standing the account holds at the centre, or none; Board has no pausing, so a seat is active."""
        seated = await self._seat_generation(caller.principal.sub) is not None
        held = standing(
            None,
            CENTRE,
            held=StandingState.ACTIVE if seated else None,
            serves_view=False,
            parent=None,
            now=self._now(),
        )
        return MemberStanding(standings=() if held is None else (held,))
