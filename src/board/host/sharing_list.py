"""Where `board serve` gets who shares places with agents: the list platform serves, fetched by agents' reader."""

from typing import TYPE_CHECKING, Protocol

from agents.sharing_fetch import SharingReader

from board.web.centre import FirstList

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractAsyncContextManager
    from datetime import datetime

    from agents.config import SharingSource

    from board.web.centre import ListNow


class CentreSharingList(Protocol):
    """The list the centre judges on: `current` answers it at each act, `running` fetches it for as long as the block
    runs, and `dead` says that nothing is fetched any more."""

    @property
    def dead(self) -> bool: ...

    def current(self) -> ListNow: ...

    def running(self) -> AbstractAsyncContextManager[None]: ...


# Builds the source of the list at an address, for a realm's issuer, on the app's clock.
type SharingListSource = Callable[[SharingSource, str, Callable[[], datetime]], CentreSharingList]


class ServedSharingList:
    """The list `reader` fetches. It is awaited until the reader has held one, and none from the moment the held one is
    no longer valid."""

    def __init__(self, reader: SharingReader) -> None:
        self._reader = reader

    @property
    def dead(self) -> bool:
        return self._reader.dead

    def current(self) -> ListNow:
        return FirstList.AWAITED if self._reader.awaits_first_list else self._reader.current()

    def running(self) -> AbstractAsyncContextManager[None]:
        return self._reader.running()


def served_sharing_list(source: SharingSource, issuer: str, now: Callable[[], datetime]) -> CentreSharingList:
    """The list served at `source` for the realm of `issuer`, whose validity is judged on `now`."""
    return ServedSharingList(SharingReader(source, issuer=issuer, clock=now))
