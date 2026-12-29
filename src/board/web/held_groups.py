"""A person's callers groups as the centre's view holds them, so that a view that reads itself again and again costs
the issuer no refresh grant each time.

A set is held in the process's memory for `HELD_FOR` at most, under the person's account, and holds callers groups
alone, which name owners by their ids. It is for what the view shows and never for an act: a press asks `fresh`. Its
removal is scheduled as it is held, so it goes at its end also when nobody reads, and `forget_all` drops every set at
once."""

from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Protocol

from agents.calling import holds_a_callers_group
from webauth.oidc_login import AccessTokenRefusal

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.requests import HTTPConnection

type GroupsOf = Callable[[HTTPConnection], Awaitable[frozenset[str] | AccessTokenRefusal]]

HELD_FOR = timedelta(minutes=5)


class ScheduledEnd(Protocol):
    def cancel(self) -> None: ...


type EndsLater = Callable[[timedelta, Callable[[], None]], ScheduledEnd]


@dataclass(frozen=True)
class _Held:
    """A person's set, the number of the read that brought it and the removal that waits for its end."""

    groups: frozenset[str]
    read: int
    end: ScheduledEnd


class HeldGroups:
    """The callers groups of each person, read by `groups_of`, the issuer's answer for the session of a connection;
    `ends_later` runs a removal after a delay. Reads are numbered as they start: of two that overlap, the set of the one
    that started later is held, so a removed right cannot come back through a slower, older read, and a read that
    started before an erase brings no set back."""

    def __init__(self, groups_of: GroupsOf, ends_later: EndsLater) -> None:
        self._groups_of = groups_of
        self._ends_later = ends_later
        self._held: dict[str, _Held] = {}
        self._reads_started = 0
        self._forgotten_up_to = 0

    async def shown(self, person: str, connection: HTTPConnection) -> frozenset[str] | AccessTokenRefusal:
        """The set held for `person`, else what `fresh` answers. For showing only."""
        held = self._held.get(person)
        return await self.fresh(person, connection) if held is None else held.groups

    async def fresh(self, person: str, connection: HTTPConnection) -> frozenset[str] | AccessTokenRefusal:
        """What the issuer names now for the session of `connection`, whose callers groups are then held for `person`;
        a refusal is answered, holds nothing and replaces nothing."""
        self._reads_started += 1
        read = self._reads_started
        groups = await self._groups_of(connection)
        if not isinstance(groups, AccessTokenRefusal):
            self._hold(person, groups, read)
        return groups

    def forget_all(self) -> None:
        """Drops every person's set, and keeps the reads under way from holding one."""
        self._forgotten_up_to = self._reads_started
        for held in self._held.values():
            held.end.cancel()
        self._held.clear()

    def _hold(self, person: str, groups: frozenset[str], read: int) -> None:
        held = self._held.get(person)
        if read <= self._forgotten_up_to or (held is not None and held.read > read):
            return
        if held is not None:
            held.end.cancel()
        callers = frozenset(group for group in groups if holds_a_callers_group(frozenset({group})))
        self._held[person] = _Held(callers, read, self._ends_later(HELD_FOR, partial(self._drop, person)))

    def _drop(self, person: str) -> None:
        del self._held[person]
