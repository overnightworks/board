"""The centre as a place an agent account is a member of: the window the MCP front serves to its seated account."""

from typing import TYPE_CHECKING, override

from agents.mcp_server import MemberResources
from agents.member import PlaceRef, PlaceWindow, place_ref_from_window_uri, place_window_uri

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection

    from agents.member import MemberResourceRecord
    from agents.turn import Principal

CENTRE = PlaceRef(kind="centre", id="centre")

# The generation of the account's seat, or none when it has none; host supplies it from the store.
type SeatGenerationOf = Callable[[str], Awaitable[str | None]]


class CentreResources(MemberResources):
    """The centre's window for a seated account, with no line and no `present`; every other address, and every
    account without a seat, is unknown."""

    def __init__(self, seat_generation: SeatGenerationOf) -> None:
        self._seat_generation = seat_generation

    @override
    async def current(self, principal: Principal) -> Collection[str]:
        return [] if await self._seat_generation(principal.sub) is None else [place_window_uri(CENTRE)]

    @override
    async def read(self, principal: Principal, uri: str) -> MemberResourceRecord | None:
        if place_ref_from_window_uri(uri) != CENTRE:
            return None
        generation = await self._seat_generation(principal.sub)
        return None if generation is None else PlaceWindow(generation=generation, starts_at=1, entries=())
